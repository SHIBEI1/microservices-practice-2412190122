package com.zjgsu.kl;

import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class NotificationStore {
    private final JdbcTemplate jdbc;
    public NotificationStore(JdbcTemplate jdbc) { this.jdbc=jdbc; }
    @Transactional
    public boolean create(AppointmentCreated event) {
        if (event==null || event.eventId()==null || !"AppointmentCreated".equals(event.eventType())
            || event.schemaVersion()!=1 || event.occurredAt()==null || event.appointmentTime()==null
            || event.appointmentId()==null || event.appointmentId()<=0
            || event.petId()==null || event.petId()<=0 || event.doctorId()==null || event.doctorId()<=0) {
            throw new IllegalArgumentException("预约事件字段无效");
        }
        UUID.fromString(event.eventId());
        try {
            jdbc.update("insert into notifications(event_id,appointment_id,pet_id,doctor_id,content,created_at) values(?,?,?,?,?,?)",
                event.eventId(),event.appointmentId(),event.petId(),event.doctorId(),
                "预约 "+event.appointmentId()+" 已创建，就诊时间："+event.appointmentTime(),Instant.now().toString());
            return true;
        } catch (DuplicateKeyException duplicate) {
            Long appointment=jdbc.queryForObject("select appointment_id from notifications where event_id=?",Long.class,event.eventId());
            if (!event.appointmentId().equals(appointment)) throw new IllegalArgumentException("事件编号与已处理预约不一致");
            return false;
        }
    }
    public List<Notification> list(Long appointmentId) {
        return jdbc.query("select * from notifications where appointment_id=? order by created_at,event_id",
            (row,index)-> new Notification(row.getString("event_id"),row.getLong("appointment_id"),
                "IN_APP","GENERATED",row.getString("content"),row.getString("created_at")),appointmentId);
    }
    public record Notification(String eventId,Long appointmentId,String channel,String status,String content,String createdAt) {}
}
