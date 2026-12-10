package com.example.rag.retail;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.temporal.ChronoUnit;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.web.server.ResponseStatusException;

import static com.example.rag.retail.RetailAccess.Role.ADMIN;
import static com.example.rag.retail.RetailAccess.Role.FINANCE;
import static com.example.rag.retail.RetailAccess.Role.WAREHOUSE;

@Service
@Profile("retail")
class RetailService {
    record Cursor(LocalDateTime date, int id) {}
    record OrderPage(List<RetailRepository.Order> orders, Cursor next) {}
    record SalesReport(String currency, BigDecimal netSales, long netUnits, long invoices,
                       List<RetailRepository.SalesDay> days) {}

    record ProductSalesReport(String currency, List<RetailRepository.ProductSales> rows) {}
    private final RetailAccess access;
    private final RetailRepository repo;
    private final RetailProductCache cache;
    private final RetailTelemetry telemetry;

    RetailService(RetailAccess access, RetailRepository repo, RetailProductCache cache, RetailTelemetry telemetry) {
        this.access = access;
        this.repo = repo;
        this.cache = cache;
        this.telemetry = telemetry;
    }

    Map<String, Object> summary() {
        var actor = access.require();
        var summary = new LinkedHashMap<>(dataset());
        summary.put("source", "UCI Online Retail II (CC BY 4.0)");
        summary.put("inventoryAndProcurement", "simulation");
        if (actor.role() == ADMIN) {
            summary.put("activeDocuments", repo.documents(actor.entCode()));
        }
        return summary;
    }

    RetailRepository.Product product(String sku) {
        return telemetry.measure("service.product", () -> {
            access.require();
            String key = sku(sku);
            String dataset = datasetId();
            return cache.get(dataset, key, () -> repo.product(dataset, key))
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "商品不存在"));
        });
    }

    List<RetailRepository.Product> products(String after, int limit) {
        access.require();
        return repo.products(datasetId(), after.isEmpty() ? after : sku(after), limit(limit));
    }

    @Transactional("erpTransactionManager")
    void rename(String sku, String name, int version) {
        var actor = access.require(ADMIN);
        String key = sku(sku);
        String dataset = datasetId();
        if (name == null || name.isBlank() || name.length() > 256 || version < 0) {
            invalid("商品名称或版本无效");
        }
        changed(repo.renameProduct(dataset, key, name.strip(), version));
        access.audit(actor, "rename_product", "committed", key);
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override
            public void afterCommit() {
                cache.invalidate(dataset, key);
            }
        });
    }

    OrderPage orders(LocalDate from, LocalDate until, String country, LocalDateTime date, Integer id, int limit) {
        access.require(ADMIN, FINANCE);
        dates(from, until);
        if ((date == null) != (id == null) || (id != null && id < 1)
                || (country != null && (country.isBlank() || country.length() > 80))) {
            invalid("分页游标或国家名称无效");
        }
        int size = limit(limit);
        var rows = repo.orders(datasetId(), from, until, country, date, id, size + 1);
        if (rows.size() <= size) {
            return new OrderPage(rows, null);
        }
        var last = rows.get(size - 1);
        return new OrderPage(List.copyOf(rows.subList(0, size)), new Cursor(last.date(), last.id()));
    }

    List<Map<String, Object>> orderLines(int orderId, int afterRow, int limit) {
        access.require(ADMIN, FINANCE);
        if (orderId < 1 || afterRow < 0) {
            invalid("订单或明细游标无效");
        }
        return repo.orderLines(datasetId(), orderId, afterRow, limit(limit));
    }

    SalesReport sales(LocalDate from, LocalDate until) {
        access.require(ADMIN, FINANCE);
        dates(from, until);
        var days = repo.sales(datasetId(), from, until);
        var amount = days.stream().map(RetailRepository.SalesDay::netGbp).reduce(BigDecimal.ZERO, BigDecimal::add);
        return new SalesReport("GBP", amount, days.stream().mapToLong(RetailRepository.SalesDay::units).sum(),
            days.stream().mapToLong(RetailRepository.SalesDay::orders).sum(), days);
    }

    ProductSalesReport productSales(LocalDate from, LocalDate until, String sku) {
        return telemetry.measure("service.product.sales", () -> {
            var actor = access.require(ADMIN, FINANCE);
            dates(from, until);
            String item = sku == null ? null : sku(sku);
            String dataset = datasetId();
            String scope = String.join(":", actor.entCode(), actor.department(), actor.role().name(), dataset,
                from.toString(), until.toString(), item == null ? "*" : item);
            return cache.analysis(scope, item != null, ProductSalesReport.class,
                () -> new ProductSalesReport("GBP", repo.productSales(dataset, from, until, item)));
        });
    }

    List<Map<String, Object>> inventory(int warehouse, String sku, boolean low, int limit) {
        var actor = access.require(ADMIN, WAREHOUSE);
        warehouse(actor, warehouse);
        return repo.inventory(datasetId(), warehouse, sku == null ? null : sku(sku), low, limit(limit));
    }

    @Transactional("erpTransactionManager")
    void updateStock(int warehouse, String sku, int onHand, int version) {
        var actor = access.require(ADMIN, WAREHOUSE);
        warehouse(actor, warehouse);
        String key = sku(sku);
        if (onHand < 0 || version < 0) {
            invalid("库存数量或版本无效");
        }
        changed(repo.setStock(datasetId(), warehouse, key, onHand, version));
        access.audit(actor, "update_stock", "committed", warehouse + "/" + key);
    }

    List<Map<String, Object>> suppliers() {
        access.require(ADMIN, WAREHOUSE);
        return repo.suppliers(datasetId());
    }

    List<Map<String, Object>> purchases(int warehouse, int after, int limit) {
        var actor = access.require(ADMIN, WAREHOUSE);
        warehouse(actor, warehouse);
        if (after < 0) {
            invalid("采购记录游标无效");
        }
        return repo.purchases(datasetId(), warehouse, after, limit(limit));
    }

    RetailProductCache.Stats cacheStats() {
        access.require(ADMIN);
        return cache.stats();
    }

    private Map<String, Object> dataset() {
        return repo.dataset().orElseThrow(() -> new ResponseStatusException(
            HttpStatus.SERVICE_UNAVAILABLE, "所选数据集尚未导入"));
    }

    private String datasetId() {
        return (String) dataset().get("id");
    }

    static String sku(String value) {
        if (value == null || !value.matches("[A-Za-z0-9][A-Za-z0-9._/-]{0,31}")) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "商品编码无效");
        }
        return value;
    }

    private static int limit(int value) {
        if (value < 1 || value > 100) {
            invalid("每页应为 1 到 100 条");
        }
        return value;
    }

    private static void dates(LocalDate from, LocalDate until) {
        if (from == null || until == null || from.getYear() < 1900 || until.getYear() > 2200
                || !from.isBefore(until) || ChronoUnit.DAYS.between(from, until) > 750) {
            invalid("日期区间无效或超过 750 天");
        }
    }

    private void warehouse(RetailAccess.Actor actor, int warehouse) {
        if (warehouse < 1 || warehouse > 3) {
            invalid("仓库编号无效");
        }
        if (actor.role() == WAREHOUSE && !Integer.valueOf(warehouse).equals(actor.warehouse())) {
            access.denied(actor, "warehouse_scope", Integer.toString(warehouse));
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "仓库不在授权范围");
        }
    }

    private static void changed(int rows) {
        if (rows != 1) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "记录不存在或版本已变更");
        }
    }

    private static void invalid(String reason) {
        throw new ResponseStatusException(HttpStatus.BAD_REQUEST, reason);
    }
}
