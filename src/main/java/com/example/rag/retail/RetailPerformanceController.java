package com.example.rag.retail;

import java.util.Map;

import org.springframework.context.annotation.Profile;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@Profile("retail")
class RetailPerformanceController {
    private final RetailAccess access;
    private final RetailTelemetry telemetry;

    RetailPerformanceController(RetailAccess access, RetailTelemetry telemetry) {
        this.access = access;
        this.telemetry = telemetry;
    }

    @GetMapping("/api/retail/admin/performance")
    Map<String, Object> performance() {
        access.require(RetailAccess.Role.ADMIN);
        return telemetry.snapshot();
    }
}
