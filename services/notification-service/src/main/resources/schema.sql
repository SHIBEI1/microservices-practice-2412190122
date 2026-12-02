create table if not exists notifications (
    event_id varchar(36) primary key,
    appointment_id bigint not null,
    pet_id bigint not null,
    doctor_id bigint not null,
    content varchar(500) not null,
    created_at varchar(40) not null
);
create index if not exists ix_notification_appointment on notifications(appointment_id);
