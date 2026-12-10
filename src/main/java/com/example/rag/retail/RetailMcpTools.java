package com.example.rag.retail;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import java.util.function.Function;

import io.modelcontextprotocol.server.McpStatelessServerFeatures.SyncToolSpecification;
import io.modelcontextprotocol.spec.McpSchema;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import org.springframework.web.server.ResponseStatusException;
import tools.jackson.databind.ObjectMapper;

@Configuration(proxyBeanMethods = false)
@Profile("retail")
@ConditionalOnProperty(name = "app.retail.mcp-enabled", havingValue = "true")
class RetailMcpTools {
    static final Set<String> TOOL_NAMES = Set.of("query_sales", "query_inventory", "query_sales_rank", "query_orders");
    private static final Logger log = LoggerFactory.getLogger(RetailMcpTools.class);
    private static final String DATE = "^[0-9]{4}-[0-9]{2}-[0-9]{2}$";
    private static final String SKU = "^[A-Za-z0-9][A-Za-z0-9._/-]{0,31}$";
    private static final Map<String, Object> FROM = text("Inclusive start date YYYY-MM-DD.", DATE);
    private static final Map<String, Object> UNTIL = text("Exclusive end date YYYY-MM-DD.", DATE);
    private static final List<String> DATES = List.of("from", "until");
    private final RetailAccess access;
    private final RetailService service;
    private final ObjectMapper json;

    RetailMcpTools(RetailAccess access, RetailService service, ObjectMapper json) {
        this.access = access;
        this.service = service;
        this.json = json;
    }

    @Bean
    List<SyncToolSpecification> retailMcpSpecifications() {
        return List.of(
            spec("query_sales", "Net GBP revenue, signed units and distinct invoices from historical UK retail transactions. "
                    + "Finance or admin; at most 750 days.",
                Map.of("from", FROM, "until", UNTIL), DATES, this::sales),
            spec("query_inventory", "Read simulated on-hand stock, reorder point and version for an exact SKU. "
                    + "Warehouse staff are limited to their assigned warehouse; admins may read all.",
                Map.of("warehouse", integer("Warehouse number.", 1, 3), "sku", text("Exact product SKU.", SKU)),
                List.of("warehouse", "sku"), this::inventory),
            spec("query_sales_rank", "Rank products by net GBP revenue for a historical range of at most 31 days. "
                    + "Finance or admin; returns up to ten products.",
                Map.of("from", FROM, "until", UNTIL, "limit", integer("Top N; defaults to 10.", 1, 10)),
                DATES, this::rank),
            spec("query_orders", "List historical invoices newest first. Finance or admin; at most 31 days per query. "
                    + "Use both fields from next as the cursor for the following page.",
                Map.of("from", FROM, "until", UNTIL, "limit", integer("Page size; defaults to 10.", 1, 25),
                       "cursorDate", Map.of("type", "string", "maxLength", 29,
                           "description", "Local timestamp returned as next.date (no time zone)."),
                       "cursorId", integer("ID returned as next.id.", 1, Integer.MAX_VALUE)),
                DATES, this::orders));
    }

    private SyncToolSpecification spec(String name, String description, Map<String, Object> properties,
                                       List<String> required, Function<Map<String, Object>, Object> handler) {
        var tool = McpSchema.Tool.builder().name(name).description(description)
            .inputSchema(new McpSchema.JsonSchema("object", properties, required, false, null, null))
            .annotations(McpSchema.ToolAnnotations.builder().readOnlyHint(true).destructiveHint(false)
                .openWorldHint(false).build()).build();
        return new SyncToolSpecification(tool, (context, request) ->
            call(name, properties, required, handler, request.arguments()));
    }

    private McpSchema.CallToolResult call(String tool, Map<String, Object> properties, List<String> required,
                                          Function<Map<String, Object>, Object> handler, Map<String, Object> input) {
        long start = System.nanoTime();
        String requestId = requestId();
        RetailAccess.Actor actor = null;
        Map<String, Object> response;
        String reason = "OK";
        String status = "success";
        try {
            actor = access.require();
            Map<String, Object> args = input == null ? Map.of() : input;
            if (!properties.keySet().containsAll(args.keySet()) || !args.keySet().containsAll(required)
                    || args.values().stream().anyMatch(value -> value == null)) {
                throw bad("Missing, null or unsupported argument.");
            }
            response = Map.of("requestId", requestId, "data", handler.apply(args));
        } catch (IllegalArgumentException | DateTimeParseException error) {
            status = "invalid";
            reason = "INVALID_ARGUMENT";
            response = failure(requestId, reason, "Check required fields, formats and bounds in the tool schema.");
        } catch (ResponseStatusException error) {
            switch (error.getStatusCode().value()) {
                case 400 -> { status = "invalid"; reason = "INVALID_ARGUMENT"; }
                case 403 -> {
                    status = "denied";
                    reason = actor != null && actor.role() == RetailAccess.Role.WAREHOUSE && tool.equals("query_inventory")
                        ? "WAREHOUSE_OUT_OF_SCOPE" : "FORBIDDEN";
                }
                default -> { status = "error"; reason = "UNAVAILABLE"; }
            }
            response = failure(requestId, reason, "The request is invalid, outside the permitted scope, or unavailable.");
        } catch (RuntimeException error) {
            status = "error";
            reason = "UNAVAILABLE";
            response = failure(requestId, reason, "ERP query is unavailable.");
        }
        long duration = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - start);
        try {
            if (actor != null) {
                access.auditMcp(actor, tool, status, requestId, duration, reason);
            }
        } catch (RuntimeException error) {
            log.warn("MCP audit unavailable: requestId={} tool={} durationMs={}", requestId, tool, duration);
            status = "error";
            response = failure(requestId, "AUDIT_UNAVAILABLE", "ERP query is unavailable.");
        }
        if (actor == null) {
            log.warn("MCP call without active actor: requestId={} tool={} status={} durationMs={} reason={}",
                requestId, tool, status, duration, reason);
        }
        return McpSchema.CallToolResult.builder().isError(!"success".equals(status))
            .structuredContent(response).addTextContent(json.writeValueAsString(response)).build();
    }

    private Object sales(Map<String, Object> args) {
        var range = range(args, 750);
        var sales = service.sales(range.from(), range.until());
        return Map.of("from", range.from(), "until", range.until(), "currency", sales.currency(),
            "netSales", sales.netSales(), "netUnits", sales.netUnits(), "invoices", sales.invoices());
    }

    private Object inventory(Map<String, Object> args) {
        int warehouse = number(args.get("warehouse"), 1, 3);
        String sku = RetailService.sku(string(args, "sku"));
        return Map.of("source", "simulation", "warehouse", warehouse, "sku", sku,
            "rows", service.inventory(warehouse, sku, false, 1));
    }

    private Object rank(Map<String, Object> args) {
        var range = range(args, 31);
        int limit = number(args.getOrDefault("limit", 10), 1, 10);
        var result = service.productSales(range.from(), range.until(), null);
        return Map.of("from", range.from(), "until", range.until(), "currency", result.currency(),
            "rows", result.rows().stream().limit(limit).toList());
    }

    private Object orders(Map<String, Object> args) {
        var range = range(args, 31);
        int limit = number(args.getOrDefault("limit", 10), 1, 25);
        if (args.containsKey("cursorDate") != args.containsKey("cursorId")) {
            throw bad("Both cursor values are required.");
        }
        LocalDateTime date = null;
        Integer id = null;
        if (args.containsKey("cursorDate")) {
            String value = string(args, "cursorDate");
            if (value.length() > 29) {
                throw bad("Cursor date is too long.");
            }
            date = LocalDateTime.parse(value);
            id = number(args.get("cursorId"), 1, Integer.MAX_VALUE);
            if (date.toLocalDate().isBefore(range.from()) || !date.toLocalDate().isBefore(range.until())) {
                throw bad("Cursor date is outside the selected range.");
            }
        }
        return service.orders(range.from(), range.until(), null, date, id, limit);
    }

    private static Range range(Map<String, Object> args, int days) {
        String from = string(args, "from");
        String until = string(args, "until");
        if (!from.matches(DATE) || !until.matches(DATE)) {
            throw bad("Expected local dates in YYYY-MM-DD format.");
        }
        var first = LocalDate.parse(from);
        var end = LocalDate.parse(until);
        if (first.getYear() < 1900 || end.getYear() > 2200 || !first.isBefore(end)
                || ChronoUnit.DAYS.between(first, end) > days) {
            throw bad("Date range is invalid.");
        }
        return new Range(first, end);
    }

    private record Range(LocalDate from, LocalDate until) {}

    private static String string(Map<String, Object> args, String field) {
        if (args.get(field) instanceof String value) {
            return value;
        }
        throw bad("Expected a string argument.");
    }

    private static int number(Object value, int min, int max) {
        if ((value instanceof Integer || value instanceof Long) && ((Number) value).longValue() >= min
                && ((Number) value).longValue() <= max) {
            return ((Number) value).intValue();
        }
        throw bad("Expected a bounded integer argument.");
    }

    private static IllegalArgumentException bad(String message) {
        return new IllegalArgumentException(message);
    }

    private static Map<String, Object> failure(String requestId, String code, String message) {
        return Map.of("requestId", requestId, "error", Map.of("code", code, "message", message));
    }

    private static Map<String, Object> text(String description, String pattern) {
        return Map.of("type", "string", "description", description, "pattern", pattern);
    }

    private static Map<String, Object> integer(String description, int min, int max) {
        return Map.of("type", "integer", "description", description, "minimum", min, "maximum", max);
    }

    private static String requestId() {
        if (RequestContextHolder.getRequestAttributes() instanceof ServletRequestAttributes servlet) {
            servlet.getRequest().setAttribute(RetailMcpBoundary.CALLBACK_HANDLED, true);
            if (servlet.getResponse() != null && servlet.getResponse().getHeader("X-Request-ID") != null) {
                return servlet.getResponse().getHeader("X-Request-ID");
            }
        }
        return UUID.randomUUID().toString();
    }
}
