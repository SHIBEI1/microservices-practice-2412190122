# 预约创建事件与异步通知

## 业务场景与服务边界

预约创建需要同步校验宠物、医生和预约时段，通知生成可以在预约保存后异步完成。本周选择 `AppointmentCreated` 领域事件，由 `appointment-service` 生产，新增 `notification-service` 消费，生成可查询的站内通知记录。当前不对外发送短信或邮件，通知状态 `GENERATED` 表示站内记录已生成。

预约和待发送事件在预约数据库同一个事务中写入。后台任务只读取已提交的 Outbox 行，发送到 RabbitMQ；通知服务不参与预约创建请求，也不直接读取预约数据库。

## 事件与消息拓扑

| 项目 | 名称 |
| --- | --- |
| 事件名称 | `AppointmentCreated` |
| 事件版本 | `schemaVersion=1` |
| 生产者 | `services/appointment-service/` |
| 消费者 | `services/notification-service/` |
| Exchange | `pet-hospital.events`，持久化 Topic Exchange |
| Routing Key | `appointment.created.v1` |
| Queue | `pet-hospital.appointment-created.notifications`，持久化 |
| 死信 Exchange | `pet-hospital.dead-letter`，持久化 Direct Exchange |
| 死信 Routing Key | `appointment.created.failed` |
| 死信 Queue | `pet-hospital.appointment-created.notifications.dead`，持久化 |
| RabbitMQ VHost | 默认 `pet-hospital`，通过 `RABBITMQ_VHOST` 配置 |

生产者和消费者均声明相同拓扑，因此消费者停止时也可提前建立队列并接收消息。消息使用 `application/json`，投递模式为持久化，AMQP `messageId` 与业务 `eventId` 一致。

消息 JSON 结构示例（编号和时间仅作示意）：

```json
{
  "eventId": "b2cc8b48-4043-42de-b7cb-25d452dbbaaf",
  "eventType": "AppointmentCreated",
  "schemaVersion": 1,
  "occurredAt": "2026-12-02T06:30:00Z",
  "appointmentId": 36,
  "petId": 8,
  "doctorId": 12,
  "appointmentTime": "2026-12-07T09:00:00"
}
```

`eventId` 用于追踪及去重；`occurredAt` 是 UTC 时间，`appointmentTime` 沿用预约业务的本地就诊时间。消息只包含参与方编号和预约时间，不包含主人姓名、手机号、凭据或就诊原因。消费者校验事件类型、版本、UUID、正数编号和必要时间字段，不依赖消息中的 Java 类名进行反序列化。

## 可靠性处理

### 生产者与事务

`AppointmentService.create` 完成原有校验后，在同一事务中保存预约及 `appointment_outbox` 行。校验失败不生成事件，事务回滚时预约和事件一起回滚。Outbox 的预约编号有唯一约束，一次预约创建只保存一个事件。

`OutboxPublisher` 每轮最多读取 10 条待发事件，使用 Publisher Confirm 和 mandatory Return 检查 Broker 确认及消息路由，成功后才标记 `published=true`。发送失败、确认超时或无法路由时保留事件，记录尝试次数和不含消息正文的错误日志，至少等待 5 秒再次尝试。此时已提交的预约保持有效，不向客户端谎报预约创建失败。

Broker 确认到达但 Outbox 标记尚未提交时进程可能中断，随后会重复发送，因此消费者必须幂等处理。`published=true` 只说明 Broker 已确认且未返回未路由消息，不等于通知已经生成；最终消费结果以通知 API 为准。

### 消费者与持久化

通知服务将通知写入独立 H2 文件数据库，数据存放在 `notification_data` 命名卷，不与其他服务共享数据库表。当前采用单个通知服务实例，便于课程演示和跨进程重启保存通知记录。

通知表以 `event_id` 为主键。消费者第一次处理后插入站内通知，重复事件直接忽略；同一事件编号关联不同预约时拒绝处理。监听方法在通知数据库事务成功提交后正常返回，由容器确认消息。记录已提交但确认前断连时，重复投递不会生成第二条通知。

消费失败会记录 `messageId` 和异常类型，配置最多 3 次处理尝试，间隔从 1 秒递增。耗尽后拒绝重新入队，由队列死信配置保留失败消息，避免无效消息无限循环。死信需要检查后再决定修正与重放，当前未提供自动重放死信的业务接口。

RabbitMQ 数据挂载到 `rabbitmq_data`，队列和 Exchange 持久化；教学环境使用单 Broker，未部署高可用集群。

## 启动与凭据

根目录 `compose.yaml` 使用 `rabbitmq:4.3.6-management`。AMQP 仅在容器网络内访问，管理页面默认绑定 `http://127.0.0.1:15673`。通知服务不发布宿主机端口，通过 Nacos 注册并由网关访问。

本地 `.env` 需设置 `RABBITMQ_USERNAME`、`RABBITMQ_PASSWORD`、`NOTIFICATION_DB_PASSWORD`，可使用 `openssl rand -hex 24` 分别生成密码。VHost 和管理端口分别由 `RABBITMQ_VHOST`、`RABBITMQ_MANAGEMENT_PORT` 调整。变量模板见 [.env.example](../.env.example)，真实密码不提交到 Git。已初始化的 RabbitMQ 卷和通知数据库密码须保持与已有数据一致，修改环境变量不等于修改持久化账号。

先按[配置中心说明](configuration.md)初始化 Nacos 配置，再从仓库根目录启动。

```bash
docker compose up -d --build --wait --wait-timeout 240
bash scripts/message-test.sh
```

## 可观察接口与日志

以下接口均要求通过网关携带管理员 JWT，普通用户返回 `403`，未登录返回 `401`。

| 请求 | 结果 |
| --- | --- |
| `GET /api/appointment-events?appointmentId={id}` | 事件编号、发布状态、尝试次数与消息 JSON |
| `GET /api/notifications?appointmentId={id}` | 异步生成的站内通知记录，未消费时为空数组 |

通知响应包含 `eventId`、`appointmentId`、`channel=IN_APP`、`status=GENERATED`、内容和生成时间。两个服务日志均包含同一 `eventId` 和 `appointmentId`，分别输出“事件发送成功”和“事件消费成功”。

```bash
docker compose logs --tail=100 appointment-service notification-service
```

管理页面可检查业务队列的 ready、unacknowledged、消费者数量和死信队列。不要把 Broker 确认、队列积压和通知生成三种状态混为一谈。

## 验证脚本

```bash
bash scripts/message-test.sh
# 额外模拟 Broker 不可用与恢复
bash scripts/message-test.sh --with-broker-outage
```

脚本创建带唯一编码的宠物、医生和预约；暂停通知服务，验证消息成功发送且在队列保留；恢复通知服务，轮询 API 确认异步通知生成。随后重放同一事件并核对只有一条通知，再发送无效版本事件，验证失败重试后进入死信队列。可选 Broker 故障模式还会验证预约仍可创建、Outbox 保留失败记录，以及 Broker 恢复后的自动补发。

脚本仅暂停本项目的服务，并在异常退出时尝试恢复自己暂停的服务。成功输出 `PASS`、退出 `0`，失败输出 `FAIL`、退出非零。运行会新增测试业务数据及一条用于验证的无效事件死信，不清空现有队列，不输出 Broker 密码或业务 JWT。

消息相关独立测试可分别执行：

```bash
./monolith/mvnw -B -ntp -f services/appointment-service/pom.xml test
./monolith/mvnw -B -ntp -f services/notification-service/pom.xml test
```

## 本周验证记录

2026 年 12 月 2 日，带 Broker 故障选项的验证脚本退出 `0`。预约 `36` 验证了消费者恢复后生成通知、重复事件去重和无效版本消息进入死信队列。预约 `37` 验证了 Broker 不可用期间仍可创建预约，恢复后待发事件自动补齐通知。

后续截图验证中，预约 `47` 的事件在消费者停止时进入业务队列，管理界面显示一条待消费消息。消费者恢复后，该事件被确认，通知接口返回同一 `eventId` 对应的站内通知。运行命令、队列界面、服务日志、接口响应和测试结果见[第 11 周作业记录](homework/week-11/index.md)。
