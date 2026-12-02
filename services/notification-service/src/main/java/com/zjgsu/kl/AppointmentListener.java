package com.zjgsu.kl;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.stereotype.Component;
import tools.jackson.databind.json.JsonMapper;

@Component
public class AppointmentListener {
    private static final Logger log=LoggerFactory.getLogger(AppointmentListener.class);
    private final NotificationStore notifications;
    private final JsonMapper json=JsonMapper.builder().build();
    public AppointmentListener(NotificationStore notifications) { this.notifications=notifications; }
    @RabbitListener(queues=MessagingConfiguration.QUEUE)
    public void consume(Message message) {
        try {
            var event=json.readValue(message.getBody(),AppointmentCreated.class);
            boolean created=notifications.create(event);
            log.info("事件消费成功 eventId={} appointmentId={} result={}",event.eventId(),event.appointmentId(),
                created ? "站内通知已生成" : "重复事件已忽略");
        } catch (RuntimeException failure) {
            log.warn("预约事件消费失败 messageId={} cause={}",message.getMessageProperties().getMessageId(),failure.getClass().getSimpleName());
            throw failure;
        }
    }
}
