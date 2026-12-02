# 第 11 周作业记录

## 选题与实现范围

本周继续开发宠物医院管理系统，为「预约创建后生成站内通知」接入 RabbitMQ。预约服务完成宠物、医生和时段校验后保存预约，通知服务随后消费预约创建事件并保存通知。客户端可以先收到预约创建结果，通知生成进度可单独查询。

生产者位于 `services/appointment-service/`，消费者位于 `services/notification-service/`。消息结构、队列拓扑及可靠性机制见[消息设计](../../messaging.md)，本地配置与启动方式见[项目 README](../../../README.md#二十一第十一周-rabbitmq-异步通知)。以下命令均在仓库根目录执行。

## 设计领域事件

### 实现思路

预约服务在同一个数据库事务中保存预约与 `appointment_outbox` 记录。后台任务读取已提交的事件，通知服务收到事件后生成站内通知。预约创建无需等待通知服务处理。

| 项目 | 实现 |
| --- | --- |
| 事件名称和版本 | `AppointmentCreated`，`schemaVersion=1` |
| 生产者 | `appointment-service` |
| 消费者 | `notification-service` |
| Exchange | `pet-hospital.events` |
| Queue | `pet-hospital.appointment-created.notifications` |
| Routing Key | `appointment.created.v1` |

事件携带预约、宠物、医生编号和预约时间。`eventId` 同时用于日志关联和消费去重。消息 JSON 示例与完整死信拓扑见[事件与消息拓扑](../../messaging.md#事件与消息拓扑)。

### 运行命令与验证结果

```bash
bash scripts/message-test.sh
```

脚本通过网关创建预约，然后读取对应的 Outbox 记录并核对发布状态。截图验证中，预约 `47` 产生了一条 `AppointmentCreated` 事件，事件编号为 `9b4dfb52-5563-4de0-a60c-b167705ae92f`。后续发送日志、消费日志与通知结果使用同一个事件编号。

![预约创建事件拓扑及预约 47 的实际消息 JSON](screenshots/1-预约创建事件设计.png)

## 集成 RabbitMQ

### 实现思路

根目录 `compose.yaml` 使用 `rabbitmq:4.3.6-management`，默认 VHost 为 `pet-hospital`。管理页面绑定本机地址 `http://127.0.0.1:15673`，AMQP 连接使用容器网络。Exchange、队列和消息都配置持久化，RabbitMQ 数据和通知记录分别保存在命名卷中。

生产者检查 Broker 的发布确认和未路由退回，只有确认成功且消息已路由才标记 `published=true`。发送失败时，Outbox 保留事件和尝试次数，供后台任务重试。

![RabbitMQ Compose 配置、Outbox 事务写入和事件发送确认](screenshots/2-RabbitMQ编排与事件发送.png)

消费者把 `eventId` 作为通知记录主键。重复投递时保留原有通知，数据库事务成功后再确认消费。消费失败会记录日志，最多重试两次，仍失败则进入 `pet-hospital.appointment-created.notifications.dead`。

![通知服务消费事件、失败重试与死信队列配置](screenshots/3-通知服务消费与失败处理.png)

### 运行命令与验证结果

完成本地凭据配置并在 Nacos 发布当前环境配置后，启动服务并运行消息验证。

```bash
docker compose up -d --build --wait --wait-timeout 240
docker compose ps
bash scripts/message-test.sh --with-broker-outage
```

2026 年 12 月 2 日的完整验证中，消费者停止时，预约 `36` 的事件得到 Broker 确认并留在业务队列。消费者恢复后生成通知。重复投递同一事件后仍只有一条通知。无效版本事件在重试耗尽后进入死信队列。Broker 暂时不可用时，预约 `37` 仍返回 `201`，事件在 Broker 恢复后自动发送并生成通知。

## 可观察证据

### 验证方法

在 RabbitMQ 管理界面的 `Queues and Streams` 查看业务队列与死信队列，用服务日志中的 `eventId` 关联发送和消费。通过网关携带管理员 JWT，可查询以下接口。

| 接口 | 用途 |
| --- | --- |
| `GET /api/appointment-events?appointmentId={id}` | 查询事件 JSON、发布状态和发送尝试次数 |
| `GET /api/notifications?appointmentId={id}` | 查询异步生成的站内通知 |

```bash
docker compose logs --no-color appointment-service notification-service
```

### 验证结果

本轮截图使用后续创建的预约 `47`，与完整测试中的预约 `36`、`37` 是不同记录。预约创建返回 `201` 后，消费者处于停止状态，业务队列显示 `Ready=1`、`Unacked=0`。同一画面中的死信来自先前完整测试的无效版本事件。

![RabbitMQ 管理界面显示业务队列待消费消息与死信队列](screenshots/4-RabbitMQ管理界面队列状态.png)

预约 `47` 的发送日志和消费日志分别记录于北京时间 `14:49:43.459` 和 `14:50:24.439`，使用相同的 `eventId`。通知服务恢复后，业务队列的 `Ready` 从 `1` 降为 `0`，通知查询返回一条 `IN_APP` 记录，状态为 `GENERATED`。

![预约 47 的发送与消费日志，以及先前完整测试的失败日志](screenshots/5-事件发送与消费日志.png)

![预约与通知接口响应及消费前后的队列状态](screenshots/6-预约创建与异步通知结果.png)

## 测试

### 运行命令

```bash
bash scripts/message-test.sh
bash scripts/message-test.sh --with-broker-outage
./monolith/mvnw -B -ntp -f services/appointment-service/pom.xml test
./monolith/mvnw -B -ntp -f services/notification-service/pom.xml test
```

前两条命令是同一脚本的两种运行方式，带参数时会额外测试 Broker 故障恢复。脚本通过真实业务 API 创建测试数据，验证 Outbox 确认、队列积压、异步通知、重复投递和死信处理。试验期间会暂时停止对应服务，运行会新增测试记录及一条用于验证的死信。

### 验证结果

| 检查项 | 实际结果 |
| --- | --- |
| 消息查询权限 | 未登录返回 `401`，普通用户返回 `403` |
| 消费者暂停与恢复 | 消息留在队列，恢复后收到一条通知 |
| 重复投递与无效消息 | 重复事件只生成一条通知，无效版本事件进入死信队列 |
| Broker 故障与恢复 | 预约创建仍返回 `201`，Outbox 重试并在恢复后补齐通知 |
| 预约服务 Maven 测试 | 22 项通过，0 失败，0 错误 |
| 通知服务 Maven 测试 | 4 项通过，0 失败，0 错误 |

带故障选项的完整脚本退出 `0`，原有鉴权、冒烟和端到端脚本也均通过。截图中的测试输出对应预约 `36`、`37`，可观察证据中的预约 `47` 来自随后独立运行。

![消息测试、Broker 自动补发及预约和通知服务 Maven 测试结果](screenshots/7-消息测试与故障恢复.png)
