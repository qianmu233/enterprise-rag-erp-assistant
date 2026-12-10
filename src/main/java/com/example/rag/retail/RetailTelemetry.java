package com.example.rag.retail;

import java.lang.management.ManagementFactory;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Supplier;

import com.zaxxer.hikari.HikariDataSource;
import com.zaxxer.hikari.metrics.micrometer.MicrometerMetricsTrackerFactory;
import io.micrometer.core.instrument.DistributionSummary;
import io.micrometer.core.instrument.Timer;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import jakarta.annotation.PreDestroy;
import jakarta.servlet.AsyncEvent;
import jakarta.servlet.AsyncListener;
import jakarta.servlet.Filter;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

@Component
@Profile("retail")
public class RetailTelemetry {
    private final SimpleMeterRegistry registry = new SimpleMeterRegistry();
    private final Map<String, Timer> timers = new ConcurrentHashMap<>();
    private final DistributionSummary payload = DistributionSummary.builder("retail.redis.payload.bytes")
        .baseUnit("bytes").register(registry);
    private final HikariDataSource pool;

    RetailTelemetry(@Qualifier("erpDataSource") HikariDataSource pool) {
        this.pool = pool;
        pool.setMetricsTrackerFactory(new MicrometerMetricsTrackerFactory(registry));
    }

    public <T> T measure(String stage, Supplier<T> action) {
        long started = System.nanoTime();
        try {
            return action.get();
        } finally {
            elapsed(stage, started);
        }
    }

    public void elapsed(String stage, long started) {
        timer(stage).record(System.nanoTime() - started, TimeUnit.NANOSECONDS);
    }

    public void toolDuration(boolean success, long milliseconds) {
        timer(success ? "tool.success" : "tool.failure").record(milliseconds, TimeUnit.MILLISECONDS);
    }

    public void modelTurn(long milliseconds, int[] tokens) {
        timer("model.turn").record(milliseconds, TimeUnit.MILLISECONDS);
        registry.counter("retail.model.input.tokens").increment(tokens[0]);
        registry.counter("retail.model.output.tokens").increment(tokens[1]);
    }

    private Timer timer(String stage) {
        return timers.computeIfAbsent(stage, key -> Timer.builder("retail." + key)
            .publishPercentiles(.5, .95, .99).register(registry));
    }

    void payload(int bytes) {
        payload.record(bytes);
    }

    Map<String, Object> snapshot() {
        var os = (com.sun.management.OperatingSystemMXBean) ManagementFactory.getOperatingSystemMXBean();
        var stages = new LinkedHashMap<String, Object>();
        registry.getMeters().stream().filter(Timer.class::isInstance).map(Timer.class::cast)
            .sorted(java.util.Comparator.comparing(timer -> timer.getId().getName()))
            .forEach(timer -> stages.put(timer.getId().getName(), timerValues(timer)));
        var hikari = pool.getHikariPoolMXBean();
        return Map.of("pid", ProcessHandle.current().pid(), "cpuNanos", os.getProcessCpuTime(),
            "heapBytes", ManagementFactory.getMemoryMXBean().getHeapMemoryUsage().getUsed(),
            "pool", Map.of("active", hikari.getActiveConnections(), "pending", hikari.getThreadsAwaitingConnection(),
                "total", hikari.getTotalConnections()),
            "payload", Map.of("count", payload.count(), "bytes", payload.totalAmount(), "max", payload.max()),
            "tokens", Map.of("input", registry.counter("retail.model.input.tokens").count(),
                "output", registry.counter("retail.model.output.tokens").count()), "timers", stages);
    }

    private static Map<String, Object> timerValues(Timer timer) {
        var snapshot = timer.takeSnapshot();
        var result = new LinkedHashMap<String, Object>();
        result.put("count", snapshot.count());
        result.put("totalMs", snapshot.total(TimeUnit.MILLISECONDS));
        result.put("maxMs", snapshot.max(TimeUnit.MILLISECONDS));
        for (var percentile : snapshot.percentileValues()) {
            result.put("p" + (int) (100 * percentile.percentile()) + "Ms", percentile.value(TimeUnit.MILLISECONDS));
        }
        return result;
    }

    @Bean
    FilterRegistrationBean<Filter> retailRequestTiming() {
        FilterRegistrationBean<Filter> bean = new FilterRegistrationBean<>((request, response, chain) -> {
            var incoming = (HttpServletRequest) request;
            var outgoing = (HttpServletResponse) response;
            String path = incoming.getRequestURI();
            String route = path.startsWith("/api/retail/products/") ? "product"
                : path.startsWith("/api/retail/sales") ? "sales"
                : path.startsWith("/api/ask") ? "ask" : "other";
            long started = System.nanoTime();
            outgoing.setHeader("X-Request-ID", UUID.randomUUID().toString());
            chain.doFilter(request, response);
            var recorded = new AtomicBoolean();
            Runnable finish = () -> {
                if (recorded.compareAndSet(false, true)) {
                    elapsed("http." + route, started);
                }
            };
            if (incoming.isAsyncStarted()) {
                try {
                    incoming.getAsyncContext().addListener(new AsyncListener() {
                        public void onComplete(AsyncEvent event) { finish.run(); }
                        public void onTimeout(AsyncEvent event) { finish.run(); }
                        public void onError(AsyncEvent event) { finish.run(); }
                        public void onStartAsync(AsyncEvent event) { event.getAsyncContext().addListener(this); }
                    });
                } catch (IllegalStateException alreadyCompleted) {
                    finish.run();
                }
            } else {
                finish.run();
            }
        });
        bean.setOrder(-101);
        bean.addUrlPatterns("/api/*");
        return bean;
    }

    @PreDestroy
    void close() {
        registry.close();
    }
}
