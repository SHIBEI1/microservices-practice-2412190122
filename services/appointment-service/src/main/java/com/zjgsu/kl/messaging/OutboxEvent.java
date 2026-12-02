package com.zjgsu.kl.messaging;

import jakarta.persistence.*;
import java.time.Instant;
import java.util.UUID;
import com.zjgsu.kl.model.Appointment;

@Entity
@Table(name = "appointment_outbox", indexes = @Index(name="ix_outbox_pending", columnList="published,next_attempt_at"))
public class OutboxEvent {
    @Id @Column(length=36) private String eventId;
    @Column(nullable=false, unique=true) private Long appointmentId;
    @Column(nullable=false) private Long petId;
    @Column(nullable=false) private Long doctorId;
    @Column(nullable=false) private java.time.LocalDateTime appointmentTime;
    @Column(nullable=false) private Instant occurredAt;
    @Column(nullable=false) private boolean published;
    @Column(nullable=false) private int attempts;
    @Column(name="next_attempt_at", nullable=false) private Instant nextAttemptAt;
    protected OutboxEvent() {}
    public OutboxEvent(Appointment appointment, Instant now) {
        eventId=UUID.randomUUID().toString(); appointmentId=appointment.getId();
        petId=appointment.getPetId(); doctorId=appointment.getDoctorId();
        appointmentTime=appointment.getAppointmentTime(); occurredAt=now; nextAttemptAt=now;
    }
    public AppointmentCreated event() { return new AppointmentCreated(eventId, "AppointmentCreated", 1,
        occurredAt, appointmentId, petId, doctorId, appointmentTime); }
    public void succeeded() { attempts++; published=true; }
    public void failed(Instant now) { attempts++; nextAttemptAt=now.plusSeconds(5); }
    public String getEventId() { return eventId; }
    public Long getAppointmentId() { return appointmentId; }
    public boolean isPublished() { return published; }
    public int getAttempts() { return attempts; }
    public Instant getNextAttemptAt() { return nextAttemptAt; }
}
