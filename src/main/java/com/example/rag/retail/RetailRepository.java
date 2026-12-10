package com.example.rag.retail;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Profile;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

@Repository
@Profile("retail")
class RetailRepository {
    record Product(String sku, String name, int version) {}
    record Order(int id, String invoice, LocalDateTime date, String country, boolean cancelled) {}
    record SalesDay(LocalDate date, long units, BigDecimal netGbp, long orders) {}
    record ProductSales(String sku, long units, BigDecimal netGbp, long invoices) {}

    private final JdbcTemplate db;
    private final String profile;
    private final RetailTelemetry telemetry;

    RetailRepository(@Qualifier("erpJdbcTemplate") JdbcTemplate db,
                     @Value("${app.retail.dataset-profile}") String profile, RetailTelemetry telemetry) {
        this.db = db;
        this.telemetry = telemetry;
        this.profile = switch (profile) {
            case "demo", "test", "full" -> profile;
            default -> throw new IllegalArgumentException("Unknown retail dataset profile");
        };
    }

    Optional<Map<String, Object>> dataset() {
        return telemetry.measure("jdbc.dataset", () -> db.queryForList("""
            SELECT id, profile, source_sha256, source_rows, raw_rows, valid_rows, duplicate_rows,
                   line_rows, product_rows, order_rows, customer_rows, loaded_at
            FROM retail_dataset WHERE profile=? ORDER BY loaded_at DESC, id DESC LIMIT 1
            """, profile).stream().findFirst());
    }

    Optional<Product> product(String dataset, String sku) {
        return telemetry.measure("jdbc.product", () -> db.query("SELECT sku, name, version FROM retail_product WHERE dataset_id=? AND sku=?",
            (rs, row) -> new Product(rs.getString(1), rs.getString(2), rs.getInt(3)), dataset, sku)
            .stream().findFirst());
    }

    List<Product> products(String dataset, String after, int limit) {
        return db.query("SELECT sku, name, version FROM retail_product WHERE dataset_id=? AND sku>? ORDER BY sku LIMIT ?",
            (rs, row) -> new Product(rs.getString(1), rs.getString(2), rs.getInt(3)), dataset, after, limit);
    }

    int renameProduct(String dataset, String sku, String name, int version) {
        return db.update("""
            UPDATE retail_product SET name=?, version=version+1 WHERE dataset_id=? AND sku=? AND version=?
            """, name, dataset, sku, version);
    }

    List<Order> orders(String dataset, LocalDate from, LocalDate until, String country,
                       LocalDateTime cursorDate, Integer cursorId, int limit) {
        List<Object> args = new ArrayList<>(List.of(dataset, from.atStartOfDay(), until.atStartOfDay()));
        StringBuilder sql = new StringBuilder("""
            SELECT id, invoice, order_date, country, cancelled FROM retail_order
            WHERE dataset_id=? AND order_date>=? AND order_date<?
            """);
        if (country != null) {
            sql.append(" AND country=?");
            args.add(country);
        }
        if (cursorId != null) {
            sql.append(" AND (order_date < ? OR (order_date = ? AND id < ?))");
            args.addAll(List.of(cursorDate, cursorDate, cursorId));
        }
        sql.append(" ORDER BY order_date DESC, id DESC LIMIT ?");
        args.add(limit);
        return db.query(sql.toString(), (rs, row) -> new Order(rs.getInt(1), rs.getString(2),
            rs.getObject(3, LocalDateTime.class), rs.getString(4), rs.getBoolean(5)), args.toArray());
    }

    List<Map<String, Object>> orderLines(String dataset, int orderId, int afterRow, int limit) {
        return db.queryForList("""
            SELECT source_row, sku, quantity, unit_price, quantity*unit_price AS net_gbp
            FROM retail_line WHERE dataset_id=? AND order_id=? AND source_row>?
            ORDER BY source_row LIMIT ?
            """, dataset, orderId, afterRow, limit);
    }

    List<SalesDay> sales(String dataset, LocalDate from, LocalDate until) {
        return db.query("""
            SELECT sale_date, net_units, net_gbp, invoice_count FROM retail_sales_daily
            WHERE dataset_id=? AND sale_date>=? AND sale_date<? ORDER BY sale_date
            """, (rs, row) -> new SalesDay(rs.getObject(1, LocalDate.class), rs.getLong(2),
            rs.getBigDecimal(3), rs.getLong(4)), dataset, from, until);
    }

    List<ProductSales> productSales(String dataset, LocalDate from, LocalDate until, String sku) {
        String sql = """
            SELECT l.sku, SUM(l.quantity), SUM(l.quantity*l.unit_price) AS net_gbp, COUNT(DISTINCT l.order_id)
            FROM retail_order o JOIN retail_line l ON l.dataset_id=o.dataset_id AND l.order_id=o.id
            WHERE o.dataset_id=? AND o.order_date>=? AND o.order_date<?
            """ + (sku == null ? "" : " AND l.sku=?") + " GROUP BY l.sku ORDER BY net_gbp DESC,l.sku LIMIT 10";
        Object[] parameters = sku == null ? new Object[]{dataset, from, until} : new Object[]{dataset, from, until, sku};
        return telemetry.measure(sku == null ? "jdbc.sales.ranking" : "jdbc.sales.sku",
            () -> db.query(sql, (rs, row) -> new ProductSales(rs.getString(1), rs.getLong(2),
                rs.getBigDecimal(3), rs.getLong(4)), parameters));
    }

    List<Map<String, Object>> inventory(String dataset, int warehouse, String sku, boolean low, int limit) {
        return db.queryForList("""
            SELECT sku, warehouse_id, on_hand, reorder_point, version FROM retail_inventory
            WHERE dataset_id=? AND warehouse_id=?
            """ + (sku == null ? "" : " AND sku=?")
                + (low ? " AND on_hand<reorder_point" : "") + " ORDER BY sku LIMIT ?",
            sku == null ? new Object[]{dataset, warehouse, limit} : new Object[]{dataset, warehouse, sku, limit});
    }

    int setStock(String dataset, int warehouse, String sku, int onHand, int version) {
        return db.update("""
            UPDATE retail_inventory SET on_hand=?, version=version+1
            WHERE dataset_id=? AND warehouse_id=? AND sku=? AND version=?
            """, onHand, dataset, warehouse, sku, version);
    }

    List<Map<String, Object>> suppliers(String dataset) {
        return db.queryForList("SELECT id,name FROM retail_supplier WHERE dataset_id=? ORDER BY id", dataset);
    }

    List<Map<String, Object>> purchases(String dataset, int warehouse, int after, int limit) {
        return db.queryForList("""
            SELECT id, warehouse_id, supplier_id, sku, ordered_at, quantity FROM retail_purchase
            WHERE dataset_id=? AND warehouse_id=? AND id>? ORDER BY id LIMIT ?
            """, dataset, warehouse, after, limit);
    }

    long documents(String tenant) {
        return db.queryForObject("""
            SELECT COUNT(*) FROM a_knowledge_document WHERE ent_code=? AND status='ready'
            """, Long.class, tenant);
    }
}
