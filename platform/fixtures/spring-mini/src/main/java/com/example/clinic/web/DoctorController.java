package com.example.clinic.web;

import com.example.clinic.domain.Appointment;
import com.example.clinic.domain.Doctor;
import com.example.clinic.repo.AppointmentRepository;
import com.example.clinic.repo.DoctorRepository;
import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/doctors")
public class DoctorController {

    private final DoctorRepository doctors;
    private final AppointmentRepository appointments;

    public DoctorController(DoctorRepository doctors, AppointmentRepository appointments) {
        this.doctors = doctors;
        this.appointments = appointments;
    }

    @GetMapping
    public List<Doctor> list() {
        return doctors.findAll();
    }

    @GetMapping("/{id}/appointments")
    public List<Appointment> schedule(@PathVariable Long id) {
        if (!doctors.existsById(id)) {
            throw new NotFoundException("Doctor");
        }
        return appointments.findByDoctorIdOrderByStartsAt(id);
    }
}
