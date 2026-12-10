package com.example.rag.retail;

import java.util.Arrays;
import java.util.List;

import com.example.rag.config.TenantContext;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

@Service
@Profile("retail")
public class RetailAccess {
    public enum Role { ADMIN, EMPLOYEE, WAREHOUSE, FINANCE }

    public record Actor(String username, String entCode, String userId, String department, Role role,
                        Integer warehouse, boolean active) {}

    record Credentials(Actor actor, String hash) {}

    private final JdbcTemplate db;
    private final String tenant;
    private final RetailTelemetry telemetry;
    private final org.springframework.transaction.support.TransactionTemplate deniedAudit;

    RetailAccess(@Qualifier("erpJdbcTemplate") JdbcTemplate db, @Value("${app.retail.tenant}") String tenant,
                 @Qualifier("erpTransactionManager") org.springframework.transaction.PlatformTransactionManager manager,
                 RetailTelemetry telemetry) {
        this.db = db;
        this.tenant = tenant;
        this.telemetry = telemetry;
        this.deniedAudit = new org.springframework.transaction.support.TransactionTemplate(manager);
        this.deniedAudit.setPropagationBehavior(org.springframework.transaction.TransactionDefinition.PROPAGATION_REQUIRES_NEW);
    }

    public Actor authenticated(String username) {
        Credentials identity = credentials(username);
        return identity == null || !identity.actor().active() ? null : identity.actor();
    }

    Credentials credentials(String username) {
        return find("username = ? AND ent_code = ?", username, tenant);
    }

    Actor require(Role... allowed) {
        String user = TenantContext.getUserId();
        Credentials credentials = find("ent_code = ? AND user_id = ?", tenant, user);
        if (!tenant.equals(TenantContext.getEntCode()) || credentials == null || !credentials.actor().active()) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "无业务数据权限");
        }
        var actor = credentials.actor();
        if (allowed.length != 0 && !Arrays.asList(allowed).contains(actor.role())) {
            denied(actor, "permission", Arrays.toString(allowed));
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "当前角色无访问权限");
        }
        return actor;
    }

    private Credentials find(String predicate, Object... args) {
        return telemetry.measure("jdbc.identity", () -> db.query("""
            SELECT username, ent_code, user_id, department, role, warehouse_id, active, password_hash
            FROM retail_account WHERE
            """ + predicate, (rs, row) -> new Credentials(new Actor(rs.getString("username"),
                rs.getString("ent_code"), rs.getString("user_id"), rs.getString("department"),
                Role.valueOf(rs.getString("role")), rs.getObject("warehouse_id", Integer.class),
                rs.getBoolean("active")), rs.getString("password_hash")), args).stream().findFirst().orElse(null));
    }

    void audit(Actor actor, String action, String outcome, String resource) {
        db.update("INSERT INTO retail_audit (ent_code, actor, action, outcome, resource) VALUES (?, ?, ?, ?, ?)",
            actor.entCode(), actor.userId(), action, outcome, resource);
    }

    void auditMcp(Actor actor, String tool, String outcome, String requestId, long duration, String reason) {
        audit(actor, "mcp." + tool, outcome, "requestId=" + requestId + ",durationMs=" + duration + ",reason=" + reason);
    }

    void denied(Actor actor, String action, String resource) {
        deniedAudit.executeWithoutResult(status -> audit(actor, action, "denied", resource));
    }

    public boolean canReadKnowledge(String id, boolean defaultBase) {
        var actor = require();
        if (actor.role() == Role.ADMIN) {
            return true;
        }
        List<String> scope = db.queryForList(
            "SELECT role FROM retail_knowledge_acl WHERE ent_code=? AND knowledge_base_id=?",
            String.class, actor.entCode(), id);
        return scope.isEmpty() ? defaultBase : scope.contains(actor.role().name());
    }
}
