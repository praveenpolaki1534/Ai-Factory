package com.example.clinic.web;

import com.example.clinic.domain.Appointment;
import com.example.clinic.domain.Doctor;
import com.example.clinic.domain.Patient;
import com.example.clinic.repo.AppointmentRepository;
import com.example.clinic.repo.DoctorRepository;
import com.example.clinic.repo.PatientRepository;
import com.example.clinic.web.dto.BookAppointment;
import jakarta.validation.Valid;
import java.net.URI;
import java.util.Map;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/appointments")
public class AppointmentController {

    private final AppointmentRepository appointments;
    private final PatientRepository patients;
    private final DoctorRepository doctors;

    public AppointmentController(AppointmentRepository appointments, PatientRepository patients,
                                 DoctorRepository doctors) {
        this.appointments = appointments;
        this.patients = patients;
        this.doctors = doctors;
    }

    @GetMapping
    public Page<Appointment> list(Pageable pageable) {
        return appointments.findAll(pageable);
    }

    @PostMapping
    public ResponseEntity<?> book(@Valid @RequestBody BookAppointment body) {
        Patient patient = patients.findById(body.getPatientId())
                .orElseThrow(() -> new NotFoundException("Patient"));
        Doctor doctor = doctors.findById(body.getDoctorId())
                .orElseThrow(() -> new NotFoundException("Doctor"));
        if (appointments.existsByDoctorIdAndStartsAt(doctor.getId(), body.getStartsAt())) {
            return ResponseEntity.status(HttpStatus.CONFLICT).body(Map.of("error", "Slot taken"));
        }
        Appointment saved = appointments.save(
                new Appointment(patient, doctor, body.getStartsAt(), body.getFee()));
        return ResponseEntity.created(URI.create("/api/appointments/" + saved.getId())).body(saved);
    }

    @PostMapping("/{id}/cancel")
    public ResponseEntity<Void> cancel(@PathVariable("id") Long appointmentId) {
        return appointments.findById(appointmentId)
                .map(appointment -> {
                    appointment.cancel();
                    appointments.save(appointment);
                    return ResponseEntity.noContent().<Void>build();
                })
                .orElse(ResponseEntity.notFound().build());
    }
}
