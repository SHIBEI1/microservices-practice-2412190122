"""Validate pet-service scaling, discovery and shared data through the gateway."""

import argparse
from datetime import datetime, timezone
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from uuid import uuid4

from test_auth import compose_config, gateway_url, login, request

ROOT = Path(__file__).resolve().parent.parent
DOCKER = os.environ.get("DOCKER_BIN", "docker")
PRIMARY = "pet-service"
REPLICA = "pet-service-replica"
PORT = 8080
NACOS_SPEC = importlib.util.spec_from_file_location("nacos_admin", ROOT / "scripts/nacos-admin.py")
nacos = importlib.util.module_from_spec(NACOS_SPEC)
NACOS_SPEC.loader.exec_module(nacos)


def docker(*args, timeout=20):
    result = subprocess.run([DOCKER, *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"Docker 命令失败（退出 {result.returncode}），请检查对应服务状态")
    return result.stdout.strip()


def compose(*args, timeout=20):
    return docker("compose", *args, timeout=timeout)


def lifecycle(*args):
    print("$ docker compose " + " ".join(args))
    compose(*args, timeout=120)


def current_container(service):
    ids = compose("ps", "--all", "--quiet", service).split()
    if len(ids) > 1:
        raise RuntimeError(f"{service} 存在多个 Compose 容器，需使用项目已有的主实例与副本")
    return ids[0] if ids else None


def container_state(container_id):
    state, networks = docker(
        "inspect", "--format", "{{json .State}}\n{{json .NetworkSettings.Networks}}", container_id
    ).splitlines()
    return json.loads(state), json.loads(networks)


def stamp():
    return datetime.now(timezone.utc).isoformat()


def dump(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def wait(label, probe, timeout):
    deadline = time.monotonic() + timeout
    start = time.monotonic()
    attempts = 0
    last_report = start - 10
    while time.monotonic() < deadline:
        attempts += 1
        try:
            value, reason = probe()
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            value, reason = None, str(error) if isinstance(error, RuntimeError) else type(error).__name__
        if value is not None:
            print(f"PASS {label}（{attempts} 次，{time.monotonic() - start:.1f} 秒）")
            return value
        now = time.monotonic()
        if now - last_report >= 5:
            print(f"WAIT {label}，第 {attempts} 次：{reason}")
            last_report = now
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    raise RuntimeError(f"{label} 超过 {timeout} 秒（最后状态：{reason}）")


class ScalingExperiment:
    def __init__(self, timeout):
        self.timeout = timeout
        self.services = compose_config()
        self.base = gateway_url(self.services)
        self.nacos_config = nacos.settings()
        self.nacos_token = None
        self.token = None
        self.run_id = uuid4().hex[:10]

    def describe_plan(self):
        primary = self.services[PRIMARY]
        replica = self.services[REPLICA]
        database_url = primary["environment"]["DB_URL"]
        if replica["environment"]["DB_URL"] != database_url:
            raise RuntimeError("主实例和副本未配置相同数据库")
        for service in (primary, replica):
            if service.get("ports") or service.get("container_name"):
                raise RuntimeError("宠物服务实例不应固定宿主机端口或容器名称")
        database = urlsplit(database_url.removeprefix("jdbc:"))
        print(f"实验编号={self.run_id} 网关={self.base} 共享数据库={database.hostname}{database.path}")
        print(f"Nacos namespace={self.nacos_config['namespace'] or 'public'} "
              f"group={self.nacos_config['group']} service={PRIMARY}")

    def wait_topology(self, expected, stopped=()):
        """Check container health and match the exact set of healthy Nacos endpoints."""
        def check():
            addresses = {}
            for service, container_id in expected.items():
                state, networks = container_state(container_id)
                health = state.get("Health", {}).get("Status")
                if state["Status"] != "running" or health != "healthy":
                    return None, f"{service} 容器状态={state['Status']} 健康={health}"
                network = networks.get("pet-hospital_default")
                if network is None:
                    # Also support overriding the Compose project name with COMPOSE_PROJECT_NAME.
                    active = [item for item in networks.values() if item.get("IPAddress")]
                    if len(active) != 1:
                        return None, f"{service} 无法确定容器地址"
                    network = active[0]
                if not network.get("IPAddress"):
                    return None, f"{service} 地址尚未分配"
                addresses[service] = (network["IPAddress"], PORT)
            for container_id in stopped:
                state, _ = container_state(container_id)
                if state["Status"] not in ("exited", "created"):
                    return None, f"容器 {container_id[:12]} 尚未停止"
            if self.nacos_token is None:
                self.nacos_token = nacos.login(self.nacos_config)
            try:
                hosts = nacos.instances(self.nacos_config, self.nacos_token, PRIMARY, healthy_only=True)
            except RuntimeError:
                self.nacos_token = None
                raise
            registered = {(host["ip"], int(host["port"])) for host in hosts
                          if host.get("healthy") and host.get("enabled")}
            if registered != set(addresses.values()):
                return None, f"Nacos 当前健康实例={sorted(registered)}，期望={sorted(addresses.values())}"
            return addresses, ""

        addresses = wait(f"{len(expected)} 个 Compose 健康容器与 Nacos 实例一致", check, self.timeout)
        for service, container_id in expected.items():
            host, port = addresses[service]
            print(f"  {service} 容器ID={container_id} Nacos={host}:{port} healthy=true enabled=true")

    def authenticate(self):
        def sign_in():
            return login(self.base, "admin"), ""
        self.token = wait("网关登录可用", sign_in, self.timeout)

    def create(self, suffix, sole_service):
        body = {
            "name": f"scaling-{self.run_id}-{suffix}",
            "species": "猫",
            "age": 2 if suffix == "baseline" else 3,
            "ownerName": "扩容测试主人",
            "ownerPhone": "13800000000",
            "healthNotes": f"week-12/{self.run_id}/{suffix}",
        }
        # Do not automatically repeat a POST whose response may have been lost.
        status, payload = request(self.base + "/api/pets", body=body, token=self.token)
        if status != 201 or not payload.get("id") or any(payload.get(k) != v for k, v in body.items()):
            raise RuntimeError(f"POST /api/pets 返回 HTTP {status} 或关键字段不一致（记录标识={body['name']}）")
        record = {"id": payload["id"], **body}
        print(f"POST /api/pets HTTP {status} 唯一在册实例={sole_service} {dump(record)}")
        return record

    def logs_for(self, container_id, pet_id, since):
        logs = docker("logs", "--since", since, container_id)
        pattern = re.compile(rf"宠物档案查询 petId={pet_id}\b")
        return [line for line in logs.splitlines() if pattern.search(line)]

    def verify_reads(self, record, expected, minimum):
        pet_id = record["id"]
        path = f"/api/pets/{pet_id}"
        since = stamp()
        successful = 0
        samples = {}

        def check():
            nonlocal successful
            status, body = request(self.base + path, token=self.token)
            if status not in (200, 502, 503, 504):
                raise AssertionError(f"GET {path} 返回 HTTP {status}，记录应存在且当前账号已授权")
            if status != 200:
                return None, f"GET {path} 返回 HTTP {status}，等待网关发现刷新"
            if any(body.get(key) != value for key, value in record.items()):
                raise AssertionError(f"GET {path} 的记录 ID 或关键字段不一致")
            successful += 1
            if successful == 1:
                print(f"GET {path} HTTP 200 {dump({key: body[key] for key in record})}")
            if successful < minimum:
                return None, f"已核对 {successful}/{minimum} 次网关响应"
            for service, container_id in expected.items():
                matches = self.logs_for(container_id, pet_id, since)
                if matches:
                    samples[service] = matches[-1]
            missing = sorted(expected.keys() - samples.keys())
            if missing:
                return None, f"尚未在 {', '.join(missing)} 观察到该记录的查询日志"
            return samples, ""

        wait(f"同一记录 {pet_id} 字段一致且命中指定实例", check, self.timeout)
        print(f"  网关成功查询 {successful} 次")
        for service, line in samples.items():
            print(f"  {service} [{expected[service][:12]}] {line}")

    def run(self):
        self.describe_plan()
        primary = current_container(PRIMARY)
        if primary is None or container_state(primary)[0]["Status"] != "running":
            raise RuntimeError("请先启动项目，保持原 pet-service 容器运行后再进行扩容实验")
        replica = current_container(REPLICA)
        replica_running = bool(replica and container_state(replica)[0]["Status"] == "running")
        original = {PRIMARY: primary}
        try:
            print("\n[1/4] 单实例基线")
            if replica_running:
                lifecycle("stop", REPLICA)
            self.wait_topology(original, (replica,) if replica else ())
            self.authenticate()
            baseline = self.create("baseline", PRIMARY)
            self.verify_reads(baseline, original, minimum=1)

            print("\n[2/4] 扩容为双实例")
            lifecycle("up", "-d", "--no-build", "--no-deps", "--no-recreate", REPLICA)
            replica = current_container(REPLICA)
            if not replica or replica == primary:
                raise RuntimeError("副本没有独立容器 ID")
            dual = {**original, REPLICA: replica}
            self.wait_topology(dual)
            self.verify_reads(baseline, dual, minimum=4)

            print("\n[3/4] 停止扩容前的原容器")
            lifecycle("stop", PRIMARY)
            remaining = {REPLICA: replica}
            self.wait_topology(remaining, (primary,))
            self.verify_reads(baseline, remaining, minimum=1)
            during = self.create("survivor", REPLICA)
            self.verify_reads(during, remaining, minimum=1)

            print("\n[4/4] 恢复原容器并缩容")
            lifecycle("start", PRIMARY)
            if current_container(PRIMARY) != primary:
                raise RuntimeError("恢复后原实例容器 ID 发生变化")
            self.wait_topology(dual)
            lifecycle("stop", REPLICA)
            self.wait_topology(original, (replica,))
            self.verify_reads(baseline, original, minimum=1)
            self.verify_reads(during, original, minimum=1)
        except BaseException:
            print("实验未完成，尝试恢复起始服务状态", file=sys.stderr)
            try:
                lifecycle("start", PRIMARY)
                if replica_running:
                    lifecycle("start", REPLICA)
                else:
                    self.wait_primary_healthy(primary)
                    if current_container(REPLICA):
                        lifecycle("stop", REPLICA)
            except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                print(f"恢复起始服务状态失败：{error}", file=sys.stderr)
            raise
        print(f"PASS 扩容验证通过，原记录={baseline['id']}，副本写入记录={during['id']}，最终运行原实例 {primary}")

    def wait_primary_healthy(self, primary):
        def check():
            state, _ = container_state(primary)
            return (True if state.get("Health", {}).get("Status") == "healthy" else None, state["Status"])
        wait("原实例恢复健康", check, self.timeout)


def main():
    parser = argparse.ArgumentParser(description="验证 pet-service 1→2、停止原实例及恢复缩容。成功后保留原实例和两条测试记录。")
    parser.add_argument("--timeout", type=int, default=120, help="每阶段就绪或读请求等待上限（秒）")
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("--timeout 必须大于 0")
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    lock_name = "pet-hospital-scaling-test.lock"
    try:
        with (Path(tempfile.gettempdir()) / lock_name).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            ScalingExperiment(args.timeout).run()
    except BlockingIOError:
        sys.exit("FAIL 已有扩容验证正在运行")
    except KeyboardInterrupt:
        sys.exit("FAIL 扩容验证已中断")
    except (AssertionError, KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"FAIL {error}")


if __name__ == "__main__":
    main()
