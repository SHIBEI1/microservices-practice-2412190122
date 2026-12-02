package com.zjgsu.kl.messaging;

import org.springframework.amqp.core.*;
import org.springframework.context.annotation.*;
import org.springframework.scheduling.annotation.EnableScheduling;

@Configuration
@EnableScheduling
public class MessagingConfiguration {
    public static final String EXCHANGE="pet-hospital.events";
    public static final String QUEUE="pet-hospital.appointment-created.notifications";
    public static final String ROUTING_KEY="appointment.created.v1";
    @Bean
    Declarables appointmentTopology() {
        TopicExchange events=new TopicExchange(EXCHANGE,true,false);
        DirectExchange dead=new DirectExchange("pet-hospital.dead-letter",true,false);
        Queue notifications=QueueBuilder.durable(QUEUE).deadLetterExchange(dead.getName())
            .deadLetterRoutingKey("appointment.created.failed").build();
        Queue failed=QueueBuilder.durable(QUEUE+".dead").build();
        return new Declarables(events,dead,notifications,failed,
            BindingBuilder.bind(notifications).to(events).with(ROUTING_KEY),
            BindingBuilder.bind(failed).to(dead).with("appointment.created.failed"));
    }
}
