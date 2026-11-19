package com.example.clinic.repo;

import com.example.clinic.domain.Appointment;
import java.time.LocalDateTime;
import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;

public interface AppointmentRepository extends JpaRepository<Appointment, Long> {
    boolean existsByDoctorIdAndStartsAt(Long doctorId, LocalDateTime startsAt);

    List<Appointment> findByDoctorIdOrderByStartsAt(Long doctorId);

    List<Appointment> findByStartsAtBetween(LocalDateTime from, LocalDateTime to);
}
