package com.example.clinic.web;

import com.example.clinic.repo.AppUserRepository;
import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/admin")
public class AdminController {

    private final AppUserRepository users;

    public AdminController(AppUserRepository users) {
        this.users = users;
    }

    @GetMapping("/users")
    public List<Map<String, Object>> listUsers() {
        return users.findAll().stream()
                .map(u -> Map.<String, Object>of("id", u.getId(), "username", u.getUsername(),
                                                 "role", u.getRole()))
                .toList();
    }
}
