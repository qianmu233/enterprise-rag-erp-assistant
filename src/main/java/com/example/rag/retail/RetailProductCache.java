package com.example.rag.retail;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.atomic.LongAdder;
import java.util.function.Function;
import java.util.function.Supplier;

import com.alibaba.fastjson2.JSON;
import io.lettuce.core.RedisClient;
import io.lettuce.core.RedisException;
import io.lettuce.core.RedisURI;
import io.lettuce.core.ScriptOutputType;
import io.lettuce.core.api.StatefulRedisConnection;
import jakarta.annotation.PreDestroy;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

@Component
@Profile("retail")
class RetailProductCache {
    record Stats(long hits, long misses, long failures) {}

    private static final String EMPTY = "-";
    private static final String FILL = """
        if (redis.call('GET', KEYS[2]) or '0') == ARGV[1] then
          redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
        end
        return 1
        """;
    private static final String INVALIDATE = """
        redis.call('INCR', KEYS[3])
        redis.call('DEL', KEYS[1], KEYS[2])
        return 1
        """;

    private final Object[] locks = new Object[128];
    private final LongAdder hits = new LongAdder();
    private final LongAdder misses = new LongAdder();
    private final LongAdder failures = new LongAdder();
    private final RedisClient client;
    private final RetailTelemetry telemetry;
    private final String prefix;
    private final boolean optimized;
    private final boolean productEnabled;
    private final boolean skuSalesEnabled;
    private volatile StatefulRedisConnection<String, String> connection;
    private volatile long retryAfter;

    RetailProductCache(@Value("${app.retail.redis-uri}") String uri,
                       @Value("${app.retail.cache-enabled}") boolean enabled,
                       @Value("${app.retail.cache-mode}") String mode,
                       @Value("${app.retail.cache-product}") boolean productEnabled,
                       @Value("${app.retail.cache-sku-sales}") boolean skuSalesEnabled,
                       @Value("${app.retail.cache-namespace}") String namespace,
                       RetailTelemetry telemetry) {
        if (!List.of("off", "original", "optimized").contains(mode) || !namespace.matches("[a-z0-9-]{1,40}")) {
            throw new IllegalArgumentException("Invalid retail cache mode or namespace");
        }
        this.telemetry = telemetry;
        this.optimized = "optimized".equals(mode);
        this.productEnabled = productEnabled;
        this.skuSalesEnabled = skuSalesEnabled;
        this.prefix = "erp:retail:" + namespace + ":";
        RedisURI redisUri = RedisURI.create(uri);
        redisUri.setTimeout(Duration.ofMillis(250));
        client = enabled && !"off".equals(mode) ? RedisClient.create(redisUri) : null;
        java.util.Arrays.setAll(locks, index -> new Object());
    }

    Optional<RetailRepository.Product> get(String dataset, String sku,
                                         Supplier<Optional<RetailRepository.Product>> loader) {
        if (!productEnabled) {
            return loader.get();
        }
        return read("product:" + dataset + ":" + sku,
            optimized ? RetailProductCache::packProduct : JSON::toJSONString,
            optimized ? payload -> unpackProduct(sku, payload)
                : payload -> JSON.parseObject(payload, RetailRepository.Product.class), loader, 120);
    }

    <T> T analysis(String scope, boolean singleSku, Class<T> type, Supplier<T> loader) {
        if (singleSku && !skuSalesEnabled) {
            return loader.get();
        }
        return read("analytics:" + scope, JSON::toJSONString, value -> JSON.parseObject(value, type),
            () -> Optional.of(loader.get()), 150).orElseThrow();
    }

    private <T> Optional<T> read(String identity, Function<T, String> encode, Function<String, T> decode,
                                 Supplier<Optional<T>> loader, int ttl) {
        if (!available()) {
            return loader.get();
        }
        String scope = prefix + "{" + identity + "}";
        String key = scope + (optimized ? ":v2" : ":v1");
        String epoch = scope + ":epoch";
        try {
            var redis = connect().sync();
            String cached = telemetry.measure("redis.get", () -> redis.get(key));
            if (cached != null) {
                return hit(cached, decode);
            }
            synchronized (locks[Math.floorMod(scope.hashCode(), locks.length)]) {
                String generation;
                if (optimized) {
                    var values = telemetry.measure("redis.mget", () -> redis.mget(key, epoch));
                    cached = values.get(0).getValueOrElse(null);
                    generation = values.get(1).getValueOrElse("0");
                } else {
                    cached = telemetry.measure("redis.get", () -> redis.get(key));
                    generation = cached == null ? telemetry.measure("redis.get", () -> redis.get(epoch)) : null;
                }
                if (cached != null) {
                    return hit(cached, decode);
                }
                misses.increment();
                var value = loader.get();
                try {
                    String expires = Integer.toString(value.isPresent()
                        ? ttl + ThreadLocalRandom.current().nextInt(31) : 20);
                    String payload = telemetry.measure("redis.encode", () -> value.map(encode).orElse(EMPTY));
                    telemetry.payload(payload.getBytes(StandardCharsets.UTF_8).length);
                    telemetry.measure("redis.fill", () -> redis.eval(FILL, ScriptOutputType.INTEGER,
                        new String[]{key, epoch}, generation == null ? "0" : generation, payload, expires));
                } catch (RedisException ex) {
                    unavailable();
                }
                return value;
            }
        } catch (RedisException | com.alibaba.fastjson2.JSONException | IllegalArgumentException ex) {
            unavailable();
            return loader.get();
        }
    }

    void invalidate(String dataset, String sku) {
        if (client == null) {
            return;
        }
        String scope = prefix + "{product:" + dataset + ":" + sku + "}";
        try {
            telemetry.measure("redis.invalidate", () -> connect().sync().eval(INVALIDATE, ScriptOutputType.INTEGER,
                new String[]{scope + ":v1", scope + ":v2", scope + ":epoch"}));
        } catch (RedisException ex) {
            unavailable();
        }
    }

    Stats stats() {
        return new Stats(hits.sum(), misses.sum(), failures.sum());
    }

    private <T> Optional<T> hit(String cached, Function<String, T> decode) {
        telemetry.payload(cached.getBytes(StandardCharsets.UTF_8).length);
        var value = telemetry.measure("redis.decode",
            () -> EMPTY.equals(cached) ? Optional.<T>empty() : Optional.of(decode.apply(cached)));
        hits.increment();
        return value;
    }

    static String packProduct(RetailRepository.Product product) {
        return product.version() + "\n" + product.name();
    }

    static RetailRepository.Product unpackProduct(String sku, String payload) {
        int newline = payload.indexOf('\n');
        if (newline < 1) {
            throw new IllegalArgumentException("Invalid product cache entry");
        }
        return new RetailRepository.Product(sku, payload.substring(newline + 1),
            Integer.parseInt(payload.substring(0, newline)));
    }

    private boolean available() {
        return client != null && (retryAfter == 0 || System.nanoTime() - retryAfter >= 0);
    }

    private void unavailable() {
        failures.increment();
        retryAfter = System.nanoTime() + Duration.ofSeconds(2).toNanos();
    }

    private StatefulRedisConnection<String, String> connect() {
        var current = connection;
        if (current != null) {
            return current;
        }
        synchronized (this) {
            if (connection == null) {
                connection = telemetry.measure("redis.connect", client::connect);
            }
            return connection;
        }
    }

    @PreDestroy
    void close() {
        if (connection != null) {
            connection.close();
        }
        if (client != null) {
            client.shutdown();
        }
    }
}
