package com.example.clinic.web;

import com.example.clinic.domain.Patient;
import com.example.clinic.repo.PatientRepository;
import com.example.clinic.web.dto.CreatePatient;
import jakarta.validation.Valid;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/patients")
public class PatientController {

    private final PatientRepository patients;

    public PatientController(PatientRepository patients) {
        this.patients = patients;
    }

    @GetMapping
    public List<Patient> list() {
        return patients.findAll();
    }

    @GetMapping("/{id}")
    public Patient show(@PathVariable Long id) {
        return patients.findById(id).orElseThrow(() -> new NotFoundException("Patient"));
    }

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    public Patient create(@Valid @RequestBody CreatePatient body) {
        return patients.save(new Patient(body.name(), body.email(), body.birthDate()));
    }

    @PutMapping("/{id}")
    public Patient update(@PathVariable Long id, @Valid @RequestBody CreatePatient body) {
        Patient patient = patients.findById(id).orElseThrow(() -> new NotFoundException("Patient"));
        patient.update(body.name(), body.email(), body.birthDate());
        return patients.save(patient);
    }

    @DeleteMapping("/{id}")
    @PreAuthorize("hasRole('ADMIN')")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(@PathVariable Long id) {
        if (!patients.existsById(id)) {
            throw new NotFoundException("Patient");
        }
        patients.deleteById(id);
    }
}
