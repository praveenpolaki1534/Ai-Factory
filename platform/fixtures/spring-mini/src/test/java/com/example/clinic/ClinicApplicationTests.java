package com.example.clinic;

import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.httpBasic;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.example.clinic.domain.AppUser;
import com.example.clinic.repo.AppUserRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.web.servlet.MockMvc;

@SpringBootTest
@AutoConfigureMockMvc
class ClinicApplicationTests {

    @Autowired
    private MockMvc mvc;

    @Autowired
    private AppUserRepository users;

    @Autowired
    private PasswordEncoder encoder;

    @BeforeEach
    void seed() {
        if (users.findByUsername("nurse").isEmpty()) {
            users.save(new AppUser("nurse", encoder.encode("nurse-pass"), "STAFF"));
        }
    }

    @Test
    void healthIsPublic() throws Exception {
        mvc.perform(get("/api/health")).andExpect(status().isOk())
                .andExpect(content().json("{\"status\":\"ok\"}"));
    }

    @Test
    void patientsNeedASignedInUser() throws Exception {
        mvc.perform(get("/api/patients")).andExpect(status().isUnauthorized());
    }

    @Test
    void aMissingPatientIsAJson404() throws Exception {
        mvc.perform(get("/api/patients/999").with(httpBasic("nurse", "nurse-pass")))
                .andExpect(status().isNotFound())
                .andExpect(content().json("{\"error\":\"Not found\"}"));
    }

    @Test
    void invalidInputIs400AndOnlyAdminsDelete() throws Exception {
        mvc.perform(post("/api/patients").with(httpBasic("nurse", "nurse-pass"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"name\":\"\"}"))
                .andExpect(status().isBadRequest());
        mvc.perform(delete("/api/patients/1").with(httpBasic("nurse", "nurse-pass")))
                .andExpect(status().isForbidden());
    }
}
