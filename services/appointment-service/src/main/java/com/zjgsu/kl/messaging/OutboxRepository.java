package com.zjgsu.kl.messaging;

import java.time.Instant;
import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;

public interface OutboxRepository extends JpaRepository<OutboxEvent,String> {
    List<OutboxEvent> findTop10ByPublishedFalseAndNextAttemptAtLessThanEqualOrderByOccurredAtAsc(Instant now);
    List<OutboxEvent> findByAppointmentId(Long appointmentId);
}
