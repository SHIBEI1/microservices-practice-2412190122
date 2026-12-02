package com.zjgsu.kl;
import java.util.List;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.http.HttpStatus;

@RestController
class NotificationController {
    private final NotificationStore store;
    NotificationController(NotificationStore store) { this.store=store; }
    @GetMapping("/api/notifications")
    List<NotificationStore.Notification> list(@RequestParam Long appointmentId) {
        if (appointmentId<=0) throw new ResponseStatusException(HttpStatus.BAD_REQUEST,"预约编号必须为正数");
        return store.list(appointmentId);
    }
}
