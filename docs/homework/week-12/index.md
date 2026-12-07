# 第 12 周作业记录

## 选题与实现范围

本周继续开发宠物医院管理系统，选择已有的宠物档案服务 `pet-service` 验证应用实例扩缩容。通过已有 Gateway 完成档案创建和查询，依次核对单实例、双实例、原实例停止和恢复缩容四个阶段。两个应用实例访问同一份 MySQL 业务数据。

本周编排位于根目录，以下命令均在仓库根目录执行。 [Compose 配置](../../../compose.yaml) · [扩容验证脚本](../../../scripts/scaling-test.sh)

## 扩容方案

| 项目 | 实现 |
| --- | --- |
| 服务职责 | `pet-service` 负责宠物档案的创建、查询和持久化，代码位于 [services/pet-service](../../../services/pet-service/) |
| 写入接口 | 经 Gateway 调用 `POST /api/pets`，成功返回 `201` 和含记录 ID 的 JSON |
| 读取接口 | 经同一 Gateway 调用 `GET /api/pets/{id}`，成功返回 `200` 和指定档案 JSON |
| 请求入口 | 默认 `http://127.0.0.1:18081`，脚本通过现有登录接口获取管理员 JWT，之后使用同一入口读写档案 |
| 注册与路由 | Gateway 使用 `lb://pet-service`，从 Nacos 发现可用实例。本次为 `public` 命名空间和 `PET_HOSPITAL_GROUP` 分组 |
| 持久化 | 两个实例通过 Compose 网络访问 `pet-db:3306`，读写 `pet_hospital_pet.pets`，MySQL 数据保存在 `pet_data` 命名卷 |

| 部署阶段 | 提供档案服务的实例 | 操作 |
| --- | --- | --- |
| 单实例基线 | `pet-service`（1 个） | 保持原容器运行。副本若已运行，先停止副本 |
| 扩容 | `pet-service`、`pet-service-replica`（2 个） | 启动副本，等待两个实例健康注册 |
| 停止原实例 | `pet-service-replica`（1 个） | 停止原容器，等待发现刷新后继续读写 |
| 恢复并缩容 | 先恢复为 2 个，最后保留 `pet-service`（1 个） | 启动原容器，等待两个实例健康，再停副本 |

每次请求可能由不同实例处理，因此两个实例需要读取同一张 `pets` 表，才能用同一个 ID 读回已提交的档案。每个应用实例各有自己的数据库连接池，扩容后数据库的总连接数和并发访问压力都可能增加，实际增量取决于连接池设置和请求负载。

![扩容方案、网关路由和共享数据库](screenshots/1-扩容方案与共享数据库.png)

## 多实例配置

### 实现思路

在 `compose.yaml` 中，`pet-service-replica` 通过 YAML 锚点复用 `pet-service` 的镜像、数据源、健康检查和 Nacos 配置。两个 Compose 服务直接依赖健康的 `nacos` 和 `pet-db`，副本可独立于原实例运行。Compose 为两个容器分配各自的容器名、ID 和网络地址，业务容器只在各自容器网络内监听 `8080`，无需绑定宿主机端口。

两个容器的 Spring 应用名都是 `pet-service`，Gateway 继续使用注册发现路由。两个 IP 是本次运行时分配的地址，供日志与 Nacos 核对。业务代码沿用原有读写接口和查询日志。 [网关路由](../../../services/gateway-service/src/main/resources/application.yml)

### 运行命令与验证结果

以下命令用于查看双实例配置和注册状态。完整实验由下一节的脚本按顺序执行。

```bash
docker compose up -d --no-build --no-deps --no-recreate pet-service-replica
docker compose ps gateway-service nacos pet-db pet-service pet-service-replica
python3 scripts/nacos-admin.py list
```

| Compose 服务 | 容器 ID 前缀 | Nacos 注册地址 | 状态 |
| --- | --- | --- | --- |
| `pet-service` | `92f830632bb9` | `172.18.0.6:8080` | 健康 |
| `pet-service-replica` | `462d5bf06095` | `172.18.0.9:8080` | 健康 |

Compose 输出显示两个宠物服务容器均健康。Nacos 控制台的 `pet-service` 详情在 `DEFAULT` 集群显示上述两个不同 IP，健康状态均为「健康」。

![Compose 中原实例与副本的运行状态](screenshots/2-Compose双实例运行状态.png)

![Nacos 中 pet-service 的两条健康实例记录](screenshots/3-Nacos双实例健康注册.png)

## 扩容验证

### 运行命令

首次启动时，按 README 设置本地环境变量、初始化 Nacos 并发布当前环境配置。随后启动项目。已启动的项目可直接运行脚本，原 `pet-service` 容器需处于运行状态。脚本从本地环境变量或 `.env.auth-test` 读取 `AUTH_ADMIN_PASSWORD`。 [项目启动说明](../../../README.md#配置发布与验证)

```bash
docker compose up -d --build --wait --wait-timeout 240
./scripts/scaling-test.sh
```

脚本执行的扩缩容命令如下。停启之间会轮询容器健康状态、Nacos 注册和网关业务响应。

| 阶段 | 操作 |
| --- | --- |
| 建立基线 | 副本已运行时执行 `docker compose stop pet-service-replica` |
| 扩容 | `docker compose up -d --no-build --no-deps --no-recreate pet-service-replica` |
| 停止原实例 | `docker compose stop pet-service` |
| 恢复并缩容 | 执行 `docker compose start pet-service`，等待双实例就绪，再执行 `docker compose stop pet-service-replica` |

### 验证结果

2026 年 12 月 7 日进行了两轮完整验证，首轮实验 `34917b5250` 使用档案 `12` 和 `13`，第二轮实验 `24a81c5aca` 使用档案 `14` 和 `15`。以下四个阶段使用第二轮记录。扩容前原容器 ID 为 `92f830632bb9d4fdbca48e0e0a6b39eab9f266362cf6e1c66c09d7d8edeb8bbe`，恢复后核对为同一个容器。

| 记录 | ID | 名称 | 种类 | 年龄 | 健康备注 |
| --- | --- | --- | --- | --- | --- |
| 单实例创建 | `14` | `scaling-24a81c5aca-baseline` | 猫 | 2 | `week-12/24a81c5aca/baseline` |
| 停止原实例后由副本创建 | `15` | `scaling-24a81c5aca-survivor` | 猫 | 3 | `week-12/24a81c5aca/survivor` |

**单实例基线。** 通过网关创建档案 `14`，返回 `201`。随后查询 `GET /api/pets/14`，返回 `200`，核对 ID 和关键字段，原实例日志记录 `宠物档案查询 petId=14`。

![单实例创建并读回档案 14](screenshots/4-单实例基线与创建宠物档案.png)

**双实例运行。** 两个容器健康且与 Nacos 注册地址一致后，脚本经网关查询同一个 `GET /api/pets/14`。4 次查询都返回 `200` 且字段一致。原容器日志在 `20:02:45.367`、副本日志在 `20:02:46.457` 分别记录 `petId=14`，两个日志分别由对应容器 ID 的 `docker logs --since` 读取。

![同一档案的网关查询命中两个容器](screenshots/5-双实例实际分流与共享数据.png)

**停止原实例。** 确认原容器已停止且 Nacos 只剩副本健康注册后，副本经网关读回档案 `14`（`200`），创建档案 `15`（`201`），再读回档案 `15`（`200`）。副本日志记录了对应的两个档案 ID。

![停止原实例后，副本读回旧档案并写入新档案](screenshots/6-停止原实例后副本读写.png)

**恢复并缩容。** 启动原容器，等待两个实例均健康注册，再停止副本。原实例经网关读回档案 `14` 和 `15`，两次均返回 `200`，ID 和字段与写入结果一致。原容器的日志分别记录了两次查询。

![缩容后原实例按原 ID 读回两条档案](screenshots/7-恢复原实例并缩容验证.png)

### 脚本重复运行

入口脚本调用 Python 验证逻辑。每轮生成唯一实验编号，使用全新的两条档案核对创建响应、后续查询和实例日志。脚本保留全部业务数据。单个就绪检查或读回检查的轮询等待默认上限为 120 秒，可用 `--timeout` 调整。全部通过输出 `PASS` 并退出 `0`，关键检查失败时输出 `FAIL` 并退出非零。 [验证逻辑](../../../scripts/test_scaling.py)

两轮脚本均通过。宠物服务现有的 4 项 Maven 测试也全部通过。

```bash
./monolith/mvnw -B -ntp -f services/pet-service/pom.xml test
```

![两轮脚本使用不同实验编号与档案 ID，均通过](screenshots/8-扩容脚本两轮运行结果.png)

## 复盘说明

- **共享数据。** 档案 `14` 在副本启动前由原实例创建。扩容后副本的查询日志出现同一 ID，且网关返回的字段与写入一致，说明副本读到了扩容前的数据。档案 `15` 由仅存副本创建，缩容后原实例也能按原 ID 读回。
- **服务恢复条件。** 剩余实例需要完成应用启动和健康注册，能够连接共享 MySQL。Gateway 需要刷新发现结果，后续请求才能转到可用实例。本轮在副本启动时观察到 `health=starting`，期间一次检查超时，轮询 31 次后在 55.3 秒时确认双实例就绪。恢复原实例时又等待了 8.2 秒。
- **适用范围。** 本次验证覆盖实例就绪后的业务读写与数据一致性，未测量切换期间的中断时长与吞吐量。共享 MySQL 仍是两个实例的共同依赖，数据库饱和或不可用会同时影响两端。应用扩容会增加潜在连接需求，部署时需要结合实例数、连接池配置和数据库容量核算。
