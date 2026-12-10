package com.example.rag.retail;

import java.io.IOException;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import org.springframework.core.env.Environment;
import org.springframework.core.io.ClassPathResource;
import org.springframework.boot.ApplicationRunner;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.init.ResourceDatabasePopulator;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configuration.EnableWebSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.userdetails.User;
import org.springframework.security.core.userdetails.UserDetailsService;
import org.springframework.security.core.userdetails.UsernameNotFoundException;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.www.BasicAuthenticationFilter;
import org.springframework.web.filter.OncePerRequestFilter;
import tools.jackson.databind.ObjectMapper;

@Configuration
@Profile("retail")
@EnableWebSecurity
class RetailSecurity {
    @Bean
    org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor retailSseExecutor() {
        var executor = new org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor();
        executor.setCorePoolSize(4);
        executor.setMaxPoolSize(16);
        executor.setQueueCapacity(32);
        executor.setThreadNamePrefix("retail-sse-");
        return executor;
    }

    @Bean
    org.springframework.web.servlet.config.annotation.WebMvcConfigurer retailHome(
            @Qualifier("retailSseExecutor") org.springframework.core.task.AsyncTaskExecutor executor) {
        return new org.springframework.web.servlet.config.annotation.WebMvcConfigurer() {
            @Override
            public void addViewControllers(org.springframework.web.servlet.config.annotation.ViewControllerRegistry registry) {
                registry.addRedirectViewController("/", "/retail.html");
            }

            @Override
            public void configureAsyncSupport(org.springframework.web.servlet.config.annotation.AsyncSupportConfigurer config) {
                config.setTaskExecutor(executor);
            }
        };
    }

    @Bean
    PasswordEncoder retailPasswordEncoder(RetailTelemetry telemetry) {
        BCryptPasswordEncoder bcrypt = new BCryptPasswordEncoder();
        return new PasswordEncoder() {
            @Override
            public String encode(CharSequence password) {
                return bcrypt.encode(password);
            }

            @Override
            public boolean matches(CharSequence password, String hash) {
                return telemetry.measure("auth.bcrypt", () -> bcrypt.matches(password, hash));
            }

            @Override
            public boolean upgradeEncoding(String hash) {
                return bcrypt.upgradeEncoding(hash);
            }
        };
    }

    @Bean
    UserDetailsService retailUsers(RetailAccess access) {
        return username -> {
            var credentials = access.credentials(username);
            if (credentials == null) {
                throw new UsernameNotFoundException("Unknown account");
            }
            var actor = credentials.actor();
            return User.withUsername(username).password(credentials.hash()).roles(actor.role().name())
                .disabled(!actor.active()).build();
        };
    }

    @Bean
    org.springframework.boot.web.servlet.DelegatingFilterProxyRegistrationBean retailFilterRegistration() {
        var registration = new org.springframework.boot.web.servlet.DelegatingFilterProxyRegistrationBean(
            "springSecurityFilterChain");
        registration.setOrder(-100);
        return registration;
    }

    @Bean
    SecurityFilterChain retailSecurityChain(HttpSecurity http, RetailAccess access, ObjectMapper json,
            @Value("${app.retail.mcp-enabled:false}") boolean mcpEnabled) throws Exception {
        return http
            .csrf(csrf -> csrf.disable())
            .addFilterBefore(new RetailMcpBoundary(mcpEnabled, access, json), BasicAuthenticationFilter.class)
            .addFilterBefore(new ApiRequestHeaderFilter(), BasicAuthenticationFilter.class)
            .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
            .requestCache(cache -> cache.disable())
            .authorizeHttpRequests(auth -> auth
                .requestMatchers("/mcp", "/api/admin/tools/**", "/api/admin/tenants/**").denyAll()
                .requestMatchers("/api/retail/admin/**", "/api/admin/**", "/api/load", "/api/upload", "/api/billing/recharge").hasRole("ADMIN")
                .requestMatchers(org.springframework.http.HttpMethod.POST, "/api/knowledge-bases/**").hasRole("ADMIN")
                .requestMatchers(org.springframework.http.HttpMethod.PUT, "/api/knowledge-bases/**").hasRole("ADMIN")
                .requestMatchers(org.springframework.http.HttpMethod.DELETE, "/api/knowledge-bases/**").hasRole("ADMIN")
                .requestMatchers("/api/billing/**").hasAnyRole("ADMIN", "FINANCE")
                .requestMatchers("/api/**").authenticated()
                .anyRequest().permitAll())
            .httpBasic(Customizer.withDefaults())
            .build();
    }

    @Bean
    ApplicationRunner bootstrapRetailAccounts(@Qualifier("erpJdbcTemplate") JdbcTemplate db,
                                               PasswordEncoder encoder, Environment environment) {
        return args -> {
            new ResourceDatabasePopulator(new ClassPathResource("db/retail/schema.sql"))
                .execute(java.util.Objects.requireNonNull(db.getDataSource()));
            String tenant = environment.getRequiredProperty("app.retail.tenant");
            for (RetailAccess.Role role : RetailAccess.Role.values()) {
                String password = environment.getProperty("RETAIL_" + role.name() + "_PASSWORD");
                if (password == null || password.isBlank()) {
                    continue;
                }
                if (password.length() < 12 || password.getBytes(java.nio.charset.StandardCharsets.UTF_8).length > 72) {
                    throw new IllegalArgumentException("Retail bootstrap password must have at least 12 characters and at most 72 UTF-8 bytes");
                }
                String username = role.name().toLowerCase(java.util.Locale.ROOT);
                Integer warehouse = role == RetailAccess.Role.WAREHOUSE ? 1 : null;
                db.update("""
                    INSERT INTO retail_department (ent_code, code, name) VALUES (?, ?, ?)
                    ON DUPLICATE KEY UPDATE name=retail_department.name
                    """, tenant, role.name(), role.name());
                db.update("""
                    INSERT INTO retail_account (username, password_hash, ent_code, user_id, department, role, warehouse_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?) ON DUPLICATE KEY UPDATE username=retail_account.username
                    """, username, encoder.encode(password), tenant, "retail-" + username, role.name(), role.name(), warehouse);
            }
        };
    }

    private static final class ApiRequestHeaderFilter extends OncePerRequestFilter {
        @Override
        protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
                throws ServletException, IOException {
            // Explicit same-origin client header prevents a browser from submitting ambient Basic credentials.
            String path = request.getServletPath();
            if (path.startsWith("/api/") && !RetailMcpBoundary.PATH.equals(path)
                    && !"1".equals(request.getHeader("X-ERP-Request"))) {
                response.sendError(403);
                return;
            }
            chain.doFilter(request, response);
        }
    }
}
