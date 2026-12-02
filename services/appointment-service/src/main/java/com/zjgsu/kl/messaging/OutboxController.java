package com.zjgsu.kl.messaging;

import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.http.HttpStatus;

@RestController
class OutboxController {
    private final OutboxRepository outbox;
    OutboxController(OutboxRepository outbox) { this.outbox=outbox; }
    @GetMapping("/api/appointment-events")
    List<Map<String,Object>> events(@RequestParam Long appointmentId) {
        if (appointmentId<=0) throw new ResponseStatusException(HttpStatus.BAD_REQUEST,"预约编号必须为正数");
        return outbox.findByAppointmentId(appointmentId).stream().map(event -> Map.<String,Object>of(
            "eventId",event.getEventId(),"appointmentId",event.getAppointmentId(),
            "published",event.isPublished(),"attempts",event.getAttempts(),"event",event.event())).toList();
    }
}
