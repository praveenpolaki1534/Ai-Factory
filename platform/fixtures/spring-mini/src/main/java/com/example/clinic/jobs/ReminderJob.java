package com.example.clinic.jobs;

import com.example.clinic.domain.Appointment;
import com.example.clinic.repo.AppointmentRepository;
import java.time.LocalDate;
import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class ReminderJob {

    private static final Logger log = LoggerFactory.getLogger(ReminderJob.class);

    private final AppointmentRepository appointments;

    public ReminderJob(AppointmentRepository appointments) {
        this.appointments = appointments;
    }

    // Every morning: the appointments of the day (sending is out of scope; they are logged).
    @Scheduled(cron = "${clinic.reminder-cron}")
    public void remindToday() {
        LocalDate today = LocalDate.now();
        List<Appointment> due = appointments.findByStartsAtBetween(today.atStartOfDay(),
                                                                   today.plusDays(1).atStartOfDay());
        due.forEach(a -> log.info("reminder: appointment {} at {}", a.getId(), a.getStartsAt()));
    }
}
