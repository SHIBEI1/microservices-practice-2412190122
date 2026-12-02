package com.zjgsu.kl;
import java.time.*;
import java.util.UUID;
import org.junit.jupiter.api.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessageProperties;
import tools.jackson.databind.json.JsonMapper;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest
@AutoConfigureMockMvc
class NotificationTests {
    @Autowired NotificationStore store;
    @Autowired AppointmentListener listener;
    @Autowired JdbcTemplate jdbc;
    @Autowired MockMvc mvc;
    @BeforeEach void clear() { jdbc.update("delete from notifications"); }
    AppointmentCreated event() { return new AppointmentCreated(UUID.randomUUID().toString(),"AppointmentCreated",1,
        Instant.now(),11L,21L,31L,LocalDateTime.of(2030,1,7,9,0)); }
    @Test void eventJsonIsConsumedAndCanBeQueried() throws Exception {
        var event=event();
        listener.consume(new Message(JsonMapper.builder().build().writeValueAsBytes(event),new MessageProperties()));
        mvc.perform(get("/api/notifications").param("appointmentId","11")).andExpect(status().isOk())
            .andExpect(jsonPath("$[0].eventId").value(event.eventId())).andExpect(jsonPath("$[0].status").value("GENERATED"));
    }
    @Test void replayDoesNotGenerateSecondNotification() {
        var event=event(); assertTrue(store.create(event)); assertFalse(store.create(event));
        assertEquals(1,store.list(11L).size());
    }
    @Test void invalidEventDoesNotWriteNotification() {
        var good=event();var bad=new AppointmentCreated(good.eventId(),"Unknown",1,good.occurredAt(),11L,21L,31L,good.appointmentTime());
        assertThrows(IllegalArgumentException.class,()->store.create(bad));assertEquals(0,store.list(11L).size());
    }
    @Test void invalidJsonFailsForBrokerRetry() {
        assertThrows(RuntimeException.class,()->listener.consume(new Message("invalid json".getBytes(),new MessageProperties())));
        assertEquals(0,jdbc.queryForObject("select count(*) from notifications",Integer.class));
    }
}
