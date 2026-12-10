package com.example.rag.retail;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.util.Set;
import java.util.concurrent.TimeUnit;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ReadListener;
import jakarta.servlet.ServletException;
import jakarta.servlet.ServletInputStream;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import jakarta.servlet.http.HttpServletResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.filter.OncePerRequestFilter;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.ObjectMapper;

/** Local-only HTTP boundary. JSON-RPC and tool dispatch are handled by the MCP starter. */
final class RetailMcpBoundary extends OncePerRequestFilter {
    static final String PATH = "/api/retail/mcp";
    static final String CALLBACK_HANDLED = RetailMcpBoundary.class.getName() + ".handled";
    private static final Logger log = LoggerFactory.getLogger(RetailMcpBoundary.class);
    private static final int MAX_BODY_BYTES = 8192;
    private static final Set<String> LOOPBACK_PEERS = Set.of("127.0.0.1", "::1", "0:0:0:0:0:0:0:1");
    private final boolean enabled;
    private final RetailAccess access;
    private final ObjectMapper json;

    RetailMcpBoundary(boolean enabled, RetailAccess access, ObjectMapper json) {
        this.enabled = enabled;
        this.access = access;
        this.json = json;
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        return !PATH.equals(request.getServletPath());
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        if (!enabled) {
            response.setStatus(HttpServletResponse.SC_NOT_FOUND);
            return;
        }
        String host = request.getHeader("Host");
        int port = request.getLocalPort();
        if (!LOOPBACK_PEERS.contains(request.getRemoteAddr()) || request.getHeader("Origin") != null
                || !("127.0.0.1:" + port).equals(host) && !("localhost:" + port).equalsIgnoreCase(host)) {
            response.setStatus(HttpServletResponse.SC_FORBIDDEN);
            return;
        }
        if (!"POST".equals(request.getMethod())) {
            chain.doFilter(request, response);
            return;
        }
        if (request.getContentLengthLong() > MAX_BODY_BYTES) {
            response.setStatus(HttpServletResponse.SC_REQUEST_ENTITY_TOO_LARGE);
            return;
        }
        byte[] body = request.getInputStream().readNBytes(MAX_BODY_BYTES + 1);
        if (body.length > MAX_BODY_BYTES) {
            response.setStatus(HttpServletResponse.SC_REQUEST_ENTITY_TOO_LARGE);
            return;
        }
        long start = System.nanoTime();
        chain.doFilter(new BufferedPost(request, body), response);
        if (request.getAttribute(CALLBACK_HANDLED) == null) {
            auditSdkRejection(response, body, start);
        }
    }

    private void auditSdkRejection(HttpServletResponse response, byte[] body, long start) {
        var auth = SecurityContextHolder.getContext().getAuthentication();
        if (auth == null || !auth.isAuthenticated() || auth instanceof AnonymousAuthenticationToken) {
            return;
        }
        String requestId = response.getHeader("X-Request-ID");
        if (requestId == null) {
            return;
        }
        try {
            var message = json.readTree(body);
            if (message == null || !"tools/call".equals(message.path("method").asText())) {
                return;
            }
            String name = message.path("params").path("name").asText("");
            boolean known = RetailMcpTools.TOOL_NAMES.contains(name);
            var actor = access.authenticated(auth.getName());
            if (actor != null) {
                access.auditMcp(actor, known ? name : "unregistered", "rejected", requestId,
                    TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - start), known ? "SDK_REJECTED" : "UNKNOWN_TOOL");
            }
        } catch (JacksonException ignored) {
            // An unparseable protocol message has no reliable tool identity.
        } catch (RuntimeException error) {
            log.warn("Could not persist MCP dispatch rejection: requestId={}", requestId);
        }
    }

    private static final class BufferedPost extends HttpServletRequestWrapper {
        private final ServletInputStream stream;

        private BufferedPost(HttpServletRequest request, byte[] body) {
            super(request);
            var bytes = new ByteArrayInputStream(body);
            this.stream = new ServletInputStream() {
                @Override public int read() { return bytes.read(); }
                @Override public int read(byte[] target, int offset, int length) {
                    return bytes.read(target, offset, length);
                }
                @Override public boolean isFinished() { return bytes.available() == 0; }
                @Override public boolean isReady() { return true; }
                @Override public void setReadListener(ReadListener listener) {
                    throw new UnsupportedOperationException("MCP transport uses synchronous reads");
                }
            };
        }

        @Override public ServletInputStream getInputStream() { return stream; }
    }
}
