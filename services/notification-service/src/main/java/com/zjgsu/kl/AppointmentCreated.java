package com.zjgsu.kl;

import java.time.Instant;
import java.time.LocalDateTime;

public record AppointmentCreated(String eventId, String eventType, int schemaVersion, Instant occurredAt,
                                Long appointmentId, Long petId, Long doctorId, LocalDateTime appointmentTime) {}
