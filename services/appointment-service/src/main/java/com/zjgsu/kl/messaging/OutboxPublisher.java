package com.zjgsu.kl.messaging;

import java.time.Instant;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.TimeUnit;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.amqp.core.*;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.json.JsonMapper;

@Component
@ConditionalOnProperty(name="hospital.messaging.publisher-enabled", havingValue="true", matchIfMissing=true)
public class OutboxPublisher {
    private static final Logger log=LoggerFactory.getLogger(OutboxPublisher.class);
    private final OutboxRepository outbox;
    private final RabbitTemplate rabbit;
    private final TransactionTemplate transaction;
    private final JsonMapper json=JsonMapper.builder().build();
    public OutboxPublisher(OutboxRepository outbox,RabbitTemplate rabbit,TransactionTemplate transaction) {
        this.outbox=outbox; this.rabbit=rabbit; this.transaction=transaction;
    }
    @Scheduled(fixedDelayString="${hospital.messaging.publish-delay:1000}")
    public void dispatch() {
        for (var pending:outbox.findTop10ByPublishedFalseAndNextAttemptAtLessThanEqualOrderByOccurredAtAsc(Instant.now())) {
            transaction.executeWithoutResult(status -> {
                var event=outbox.findById(pending.getEventId()).orElseThrow();
                if (event.isPublished()) return;
                try {
                    var correlation=new CorrelationData(event.getEventId());
                    var message=MessageBuilder.withBody(json.writeValueAsString(event.event()).getBytes(StandardCharsets.UTF_8))
                        .setContentType(MessageProperties.CONTENT_TYPE_JSON).setMessageId(event.getEventId())
                        .setDeliveryMode(MessageDeliveryMode.PERSISTENT).build();
                    rabbit.send(MessagingConfiguration.EXCHANGE,MessagingConfiguration.ROUTING_KEY,message,correlation);
                    if (!correlation.getFuture().get(3,TimeUnit.SECONDS).ack() || correlation.getReturned()!=null) {
                        throw new IllegalStateException("消息未确认或未路由");
                    }
                    event.succeeded();
                    log.info("事件发送成功 eventId={} appointmentId={}",event.getEventId(),event.getAppointmentId());
                } catch (Exception failure) {
                    if (failure instanceof InterruptedException) Thread.currentThread().interrupt();
                    event.failed(Instant.now());
                    log.warn("事件发送失败，保留重试 eventId={} appointmentId={} attempts={} cause={}",
                        event.getEventId(),event.getAppointmentId(),event.getAttempts(),failure.getClass().getSimpleName());
                }
                outbox.save(event);
            });
        }
    }
}
