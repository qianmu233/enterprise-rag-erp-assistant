package com.example.rag.retail;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.Set;

import com.example.rag.knowledge.KnowledgeBaseService;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

import static com.example.rag.retail.RetailAccess.Role.ADMIN;

@Profile("retail")
@RestController
@RequestMapping("/api/retail/admin")
class RetailAdminController {
    record AccountEdit(String department, RetailAccess.Role role, Integer warehouse, Boolean active, String password) {}
    record DepartmentEdit(String name) {}
    record KnowledgeAccess(Set<RetailAccess.Role> roles) {}

    private final JdbcTemplate db;
    private final RetailAccess access;
    private final PasswordEncoder encoder;
    private final KnowledgeBaseService bases;

    RetailAdminController(@Qualifier("erpJdbcTemplate") JdbcTemplate db, RetailAccess access,
                          PasswordEncoder encoder, KnowledgeBaseService bases) {
        this.db = db;
        this.access = access;
        this.encoder = encoder;
        this.bases = bases;
    }

    @GetMapping("/accounts")
    List<Map<String, Object>> accounts(@RequestParam(defaultValue = "") String after) {
        var admin = access.require(ADMIN);
        return db.queryForList("""
            SELECT username, user_id, department, role, warehouse_id, active
            FROM retail_account WHERE ent_code=? AND username>? ORDER BY username LIMIT 100
            """, admin.entCode(), after);
    }

    @PutMapping("/accounts/{username}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @Transactional("erpTransactionManager")
    void account(@PathVariable String username, @RequestBody AccountEdit edit) {
        var admin = access.require(ADMIN);
        if (!username.matches("[a-z][a-z0-9_-]{2,48}") || edit.department() == null || edit.role() == null
                || edit.active() == null || ("WAREHOUSE".equals(edit.role().name())
                    ? edit.warehouse() == null || edit.warehouse() < 1 || edit.warehouse() > 3
                    : edit.warehouse() != null)) {
            throw bad("Invalid account, role or warehouse");
        }
        if (admin.username().equals(username) && (edit.role() != ADMIN || !edit.active())) {
            throw bad("Current administrator must remain active");
        }
        var departments = db.queryForObject("SELECT COUNT(*) FROM retail_department WHERE ent_code=? AND code=?",
            Integer.class, admin.entCode(), edit.department());
        if (departments == null || departments != 1) {
            throw bad("Unknown department");
        }
        String hash = null;
        if (edit.password() != null) {
            if (edit.password().length() < 12 || edit.password().getBytes(StandardCharsets.UTF_8).length > 72) {
                throw bad("Password length must be at least 12 characters and at most 72 UTF-8 bytes");
            }
            hash = encoder.encode(edit.password());
        }
        int changed = db.update("""
            UPDATE retail_account SET department=?, role=?, warehouse_id=?, active=?,
                password_hash=COALESCE(?,password_hash) WHERE ent_code=? AND username=?
            """, edit.department(), edit.role().name(), edit.warehouse(), edit.active(), hash, admin.entCode(), username);
        if (changed == 0) {
            if (hash == null) {
                throw bad("New accounts require a password");
            }
            try {
                db.update("""
                    INSERT INTO retail_account (username, password_hash, ent_code, user_id, department, role,
                        warehouse_id, active) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, username, hash, admin.entCode(), "acct-" + java.util.UUID.randomUUID().toString().substring(0, 24),
                    edit.department(), edit.role().name(), edit.warehouse(), edit.active());
            } catch (org.springframework.dao.DuplicateKeyException ex) {
                throw new ResponseStatusException(HttpStatus.CONFLICT, "Account name already in use");
            }
        }
        access.audit(admin, "upsert_account", "committed", username);
    }

    @GetMapping("/departments")
    List<Map<String, Object>> departments() {
        var admin = access.require(ADMIN);
        return db.queryForList("SELECT code, name FROM retail_department WHERE ent_code=? ORDER BY code LIMIT 100",
            admin.entCode());
    }

    @PutMapping("/departments/{code}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @Transactional("erpTransactionManager")
    void department(@PathVariable String code, @RequestBody DepartmentEdit edit) {
        var admin = access.require(ADMIN);
        if (!code.matches("[A-Z][A-Z0-9_-]{1,29}") || edit.name() == null || edit.name().isBlank()
                || edit.name().length() > 100) {
            throw bad("Invalid department code or name");
        }
        db.update("""
            INSERT INTO retail_department (ent_code, code, name) VALUES (?, ?, ?)
            ON DUPLICATE KEY UPDATE name=?
            """, admin.entCode(), code, edit.name().strip(), edit.name().strip());
        access.audit(admin, "upsert_department", "committed", code);
    }

    @PutMapping("/knowledge/{baseId}/roles")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @Transactional("erpTransactionManager")
    void knowledgeScope(@PathVariable String baseId, @RequestBody KnowledgeAccess edit) {
        var admin = access.require(ADMIN);
        bases.requireKnowledgeBaseForUpdate(baseId);
        if (edit.roles() == null || edit.roles().stream().anyMatch(java.util.Objects::isNull)) {
            throw bad("Roles are required");
        }
        db.update("DELETE FROM retail_knowledge_acl WHERE ent_code=? AND knowledge_base_id=?", admin.entCode(), baseId);
        db.update("INSERT INTO retail_knowledge_acl VALUES (?, ?, 'ADMIN')", admin.entCode(), baseId);
        for (var role : edit.roles()) {
            if (role != ADMIN) {
                db.update("INSERT INTO retail_knowledge_acl VALUES (?, ?, ?)", admin.entCode(), baseId, role.name());
            }
        }
        access.audit(admin, "knowledge_scope", "committed", baseId);
    }

    @GetMapping("/audit")
    List<Map<String, Object>> audit(@RequestParam(defaultValue = "0") long after) {
        var admin = access.require(ADMIN);
        return db.queryForList("""
            SELECT id, actor, action, outcome, resource, occurred_at
            FROM retail_audit WHERE ent_code=? AND id>? ORDER BY id LIMIT 100
            """, admin.entCode(), after);
    }

    private static ResponseStatusException bad(String message) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, message);
    }
}
