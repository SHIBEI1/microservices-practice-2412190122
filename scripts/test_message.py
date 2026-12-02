"""Exercise persisted outbox -> RabbitMQ -> durable, idempotent notifications."""
import argparse
import base64
from datetime import datetime,time as day_time,timedelta
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote
from urllib.request import Request,urlopen
from uuid import uuid4
from zoneinfo import ZoneInfo
from test_auth import compose_config,gateway_url,login,request

ROOT=Path(__file__).resolve().parent.parent
DOCKER=os.environ.get('DOCKER_BIN','docker')


def compose(*args):
    return subprocess.run([DOCKER,'compose',*args],cwd=ROOT,check=True,text=True,
                          capture_output=True,timeout=150).stdout.strip()


def wait(check,label,timeout=90):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        try:
            value=check()
            if value:
                print('PASS '+label,flush=True)
                return value
        except (RuntimeError,OSError,ValueError,KeyError,subprocess.SubprocessError):
            pass
        time.sleep(1)
    raise RuntimeError(label+'，等待超时')


def verify(with_outage):
    services=compose_config();base=gateway_url(services)
    token=wait(lambda: login(base,'admin'),'网关认证与用户服务就绪')
    env=services['rabbitmq']['environment']
    port=services['rabbitmq']['ports'][0]['published']
    credentials=base64.b64encode((env['RABBITMQ_DEFAULT_USER']+':'+env['RABBITMQ_DEFAULT_PASS']).encode()).decode()
    vhost=quote(env['RABBITMQ_DEFAULT_VHOST'],safe='')
    exchange='pet-hospital.events';queue='pet-hospital.appointment-created.notifications'
    def broker(path,body=None):
        data=json.dumps(body).encode() if body is not None else None
        headers={'Authorization':'Basic '+credentials,'Content-Type':'application/json'}
        with urlopen(Request(f'http://127.0.0.1:{port}/api/'+path,data=data,headers=headers),timeout=10) as response:
            return json.load(response)
    def call(path,body=None,status=200):
        actual,payload=request(base+path,token=token,body=body)
        if actual!=status:raise RuntimeError(f'{path} 预期 HTTP {status}，实际 {actual}')
        return payload
    def notifications(appointment):return call('/api/notifications?appointmentId='+str(appointment))
    def event(appointment):
        items=call('/api/appointment-events?appointmentId='+str(appointment))
        if len(items)!=1:raise RuntimeError('预约应恰有一条 Outbox 事件')
        return items[0]
    def publish(payload):
        result=broker(f'exchanges/{vhost}/{exchange}/publish',{
            'properties':{'content_type':'application/json','delivery_mode':2,'message_id':payload['eventId']},
            'routing_key':'appointment.created.v1','payload':json.dumps(payload),'payload_encoding':'string'})
        if not result.get('routed'):raise RuntimeError('测试消息未路由到队列')
    # Refuse to change lifecycle of a service already stopped by its operator.
    for service in ('rabbitmq','notification-service'):
        if not compose('ps','--status','running','-q',service):raise RuntimeError(service+' 必须先正常启动')
    owner=login(base,'owner')
    for path in ('/api/notifications?appointmentId=1','/api/appointment-events?appointmentId=1'):
        if request(base+path)[0]!=401 or request(base+path,token=owner)[0]!=403:
            raise RuntimeError('消息诊断接口必须限制管理员')
    print('PASS 消息查询接口未登录返回 401，普通用户返回 403',flush=True)
    run=uuid4().hex[:12]
    pet=call('/api/pets',{'name':'mq-'+run,'species':'猫','age':2,'ownerName':'消息测试主人','ownerPhone':'13800000000'},201)['id']
    doctor=call('/api/doctors',{'code':'MQ-'+run,'name':'消息测试医生','department':'内科',
        'dayOfWeek':'MONDAY','startTime':'09:00','endTime':'17:00','accepting':True},201)['id']
    today=datetime.now(ZoneInfo('Asia/Shanghai')).date()
    monday=today+timedelta(days=7-today.weekday())
    def create(slot):
        body={'petId':pet,'doctorId':doctor,'appointmentTime':datetime.combine(monday,day_time(9,30*slot)).isoformat(),
              'reason':'第十一周异步通知验证 '+run}
        appointment=call('/api/appointments',body,201)['id']
        print(f'PASS 创建预约 appointmentId={appointment} HTTP 201',flush=True)
        return appointment
    restore=set()
    try:
        restore.add('notification-service');compose('stop','notification-service')
        appointment=create(0)
        def confirmed():
            value=event(appointment)
            return value if value['published'] else None
        sent=wait(confirmed,'Outbox 收到 Broker 确认后标记 published=true')
        wait(lambda: broker(f'queues/{vhost}/{quote(queue,safe="")}').get('messages_ready',0)>=1,
             '消费者停止时消息保留在业务队列')
        print(f'PASS 待消费 eventId={sent["eventId"]} appointmentId={appointment}',flush=True)
        compose('start','notification-service');restore.remove('notification-service')
        result=wait(lambda: notifications(appointment),'消费者恢复后异步生成站内通知')
        if len(result)!=1 or result[0]['eventId']!=sent['eventId'] or result[0]['status']!='GENERATED':
            raise RuntimeError('异步通知与事件不一致')
        print('通知查询 JSON：'+json.dumps(result,ensure_ascii=False),flush=True)
        publish(sent['event'])
        wait(lambda: any(sent['eventId'] in line and '重复事件已忽略' in line
                         for line in compose('logs','--no-color','--tail','150','notification-service').splitlines()),
             '重复投递被消费者识别并忽略')
        if len(notifications(appointment))!=1:raise RuntimeError('重复消息生成了多条通知')
        dead=quote(queue+'.dead',safe='')
        baseline=broker(f'queues/{vhost}/{dead}').get('messages_ready',0)
        invalid={**sent['event'],'eventId':str(uuid4()),'schemaVersion':999}
        publish(invalid)
        wait(lambda: broker(f'queues/{vhost}/{dead}').get('messages_ready',0)>baseline,
             '无效版本事件重试耗尽后进入死信队列')
        if len(notifications(appointment))!=1:raise RuntimeError('无效消息不应生成通知')
        if with_outage:
            restore.add('rabbitmq');compose('stop','rabbitmq')
            delayed=create(1)
            def pending():
                value=event(delayed)
                return value if not value['published'] and value['attempts']>0 else None
            wait(pending,'Broker 不可用时预约仍创建成功，Outbox 保留失败重试')
            if notifications(delayed):raise RuntimeError('Broker 不可用时不应已有通知')
            compose('start','rabbitmq');restore.remove('rabbitmq')
            wait(lambda: event(delayed)['published'],'Broker 恢复后待发事件自动发送')
            wait(lambda: notifications(delayed),'Broker 恢复后通知自动补齐')
    finally:
        for service in sorted(restore):
            compose('start',service)
    print('PASS RabbitMQ 发送、队列积压、异步消费、幂等和死信验证通过',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--with-broker-outage',action='store_true');args=parser.parse_args()
    signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        with open(Path(tempfile.gettempdir())/'pet-hospital-message-test.lock','w') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            verify(args.with_broker_outage)
    except (RuntimeError,OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
        sys.exit('FAIL '+(str(error) if not isinstance(error,subprocess.SubprocessError) else '容器命令执行失败'))
