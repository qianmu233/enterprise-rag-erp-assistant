package com.example.rag.retail;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

import io.modelcontextprotocol.common.McpTransportContext;
import io.modelcontextprotocol.server.McpStatelessServerFeatures.SyncToolSpecification;
import io.modelcontextprotocol.spec.McpSchema;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.web.server.ResponseStatusException;
import tools.jackson.databind.json.JsonMapper;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class RetailMcpTest {
    private final RetailAccess access = mock(RetailAccess.class);
    private final RetailService service = mock(RetailService.class);
    private final RetailAccess.Actor finance = new RetailAccess.Actor("finance", "TENANT", "finance-id",
        "FINANCE", RetailAccess.Role.FINANCE, null, true);
    private final Map<String, SyncToolSpecification> tools = new RetailMcpTools(access, service,
        JsonMapper.builder().build()).retailMcpSpecifications().stream()
        .collect(Collectors.toMap(spec -> spec.tool().name(), spec -> spec));
    private final Map<String, Object> dates = Map.of("from", "2011-10-01", "until", "2011-10-04");

    @Test
    void publishesOnlyExplicitReadOnlyToolsWithStrictInputSchemas() {
        assertThat(tools.keySet()).isEqualTo(Set.of("query_sales", "query_inventory", "query_sales_rank", "query_orders"));
        assertThat(tools.keySet()).isEqualTo(RetailMcpTools.TOOL_NAMES);
        tools.values().forEach(spec -> {
            assertThat(spec.tool().annotations().readOnlyHint()).isTrue();
            assertThat(spec.tool().inputSchema()).containsEntry("additionalProperties", false);
            Map<?, ?> properties = (Map<?, ?>) spec.tool().inputSchema().get("properties");
            assertThat(Set.of("tenantId", "role", "userId").stream().noneMatch(properties::containsKey)).isTrue();
        });
    }

    @Test
    void salesCallsExistingServiceAndAuditsStructuredResult() {
        when(access.require()).thenReturn(finance);
        LocalDate from = LocalDate.parse("2011-10-01");
        LocalDate until = LocalDate.parse("2011-10-04");
        when(service.sales(from, until)).thenReturn(new RetailService.SalesReport(
            "GBP", new BigDecimal("123.45"), 8, 2, List.of()));

        var result = call("query_sales", dates);
        assertThat(result.isError()).isFalse();
        assertThat(data(result).get("netSales")).isEqualTo(new BigDecimal("123.45"));
        assertThat(data(result).get("invoices")).isEqualTo(2L);
        verify(service).sales(from, until);
        verify(access).auditMcp(eq(finance), eq("query_sales"), eq("success"),
            matches("[a-f0-9-]+"), longThat(value -> value >= 0), eq("OK"));
    }

    @Test
    void rejectsIdentityArgumentWithoutCallingService() {
        when(access.require()).thenReturn(finance);
        var result = call("query_sales", Map.of("from", "2011-10-01", "until", "2011-10-04", "tenantId", "other"));
        assertThat(result.isError()).isTrue();
        verifyNoInteractions(service);
        verify(access).auditMcp(eq(finance), eq("query_sales"), eq("invalid"), anyString(), anyLong(), eq("INVALID_ARGUMENT"));
    }

    @Test
    void rejectsOutOfBoundsAndUnpairedCursorBeforeQuerying() {
        when(access.require()).thenReturn(finance);
        assertThat(call("query_sales_rank", Map.of("from", "2011-10-01", "until", "2011-11-02")).isError()).isTrue();
        assertThat(call("query_orders", Map.of("from", "2011-10-01", "until", "2011-10-04", "cursorId", 2))
            .isError()).isTrue();
        assertThat(call("query_inventory", Map.of("warehouse", 1.0, "sku", "85123A")).isError()).isTrue();
        verifyNoInteractions(service);
    }

    @Test
    void refusalDoesNotSerializeBusinessDataAndAuditsWarehouseScope() {
        var warehouse = new RetailAccess.Actor("warehouse", "TENANT", "warehouse-id", "WAREHOUSE",
            RetailAccess.Role.WAREHOUSE, 1, true);
        when(access.require()).thenReturn(warehouse);
        when(service.inventory(2, "85123A", false, 1)).thenThrow(new ResponseStatusException(HttpStatus.FORBIDDEN));
        var result = call("query_inventory", Map.of("warehouse", 2, "sku", "85123A"));
        assertThat(result.isError()).isTrue();
        assertThat(((Map<?, ?>) result.structuredContent()).containsKey("data")).isFalse();
        verify(access).auditMcp(eq(warehouse), eq("query_inventory"), eq("denied"),
            anyString(), anyLong(), eq("WAREHOUSE_OUT_OF_SCOPE"));
    }

    @Test
    void failsClosedWhenRequiredAuditCannotBeWritten() {
        when(access.require()).thenReturn(finance);
        when(service.inventory(1, "85123A", false, 1)).thenReturn(List.of());
        doThrow(new IllegalStateException("internal")).when(access)
            .auditMcp(eq(finance), anyString(), anyString(), anyString(), anyLong(), anyString());
        var result = call("query_inventory", Map.of("warehouse", 1, "sku", "85123A"));
        assertThat(result.isError()).isTrue();
        assertThat(result.structuredContent().toString()).contains("AUDIT_UNAVAILABLE").doesNotContain("internal");
    }

    @Test
    void httpBoundaryHandlesDisabledOriginHostPeerAndBodyLimits() throws Exception {
        assertThat(status(false, "localhost:28088", "127.0.0.1", null, 256)).isEqualTo(404);
        assertThat(status(true, "localhost:28088", "127.0.0.1", "https://invalid.example", 256)).isEqualTo(403);
        assertThat(status(true, "example.com:28088", "127.0.0.1", null, 256)).isEqualTo(403);
        assertThat(status(true, "localhost:28088", "192.0.2.8", null, 256)).isEqualTo(403);
        assertThat(status(true, "localhost:28088", "127.0.0.1", null, 8193)).isEqualTo(413);
        assertThat(status(true, "localhost:28088", "127.0.0.1", null, 8192)).isEqualTo(200);
    }

    private McpSchema.CallToolResult call(String name, Map<String, Object> args) {
        return tools.get(name).callHandler().apply(McpTransportContext.EMPTY, new McpSchema.CallToolRequest(name, args));
    }

    private static Map<?, ?> data(McpSchema.CallToolResult result) {
        return (Map<?, ?>) ((Map<?, ?>) result.structuredContent()).get("data");
    }

    private static int status(boolean enabled, String host, String peer, String origin, int bytes) throws Exception {
        var request = new MockHttpServletRequest("POST", RetailMcpBoundary.PATH);
        request.setServletPath(RetailMcpBoundary.PATH);
        request.setLocalPort(28088);
        request.setRemoteAddr(peer);
        request.addHeader("Host", host);
        if (origin != null) {
            request.addHeader("Origin", origin);
        }
        byte[] body = new byte[bytes];
        request.setContent(body);
        var response = new MockHttpServletResponse();
        var chain = new MockFilterChain();
        new RetailMcpBoundary(enabled, mock(RetailAccess.class), JsonMapper.builder().build()).doFilter(request, response, chain);
        if (response.getStatus() == 200) {
            assertThat(chain.getRequest().getInputStream().readAllBytes()).isEqualTo(body);
        }
        return response.getStatus();
    }
}
