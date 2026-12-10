package com.example.rag.retail;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;

@RestController
@Profile("retail")
@RequestMapping("/api/retail")
class RetailController {
    record ProductEdit(String name, Integer version) {}
    record StockEdit(Integer onHand, Integer version) {}

    private final RetailService service;
    private final RetailAccess access;
    private final com.example.rag.chat.ErpAssistantService assistant;

    RetailController(RetailService service, RetailAccess access, com.example.rag.chat.ErpAssistantService assistant) {
        this.service = service;
        this.access = access;
        this.assistant = assistant;
    }

    @GetMapping("/evidence/sales")
    Map<String, Object> salesEvidence(@RequestParam LocalDate from, @RequestParam LocalDate until,
            @RequestParam String question, @RequestParam(required = false) String knowledgeBaseId) {
        if (question.isBlank() || question.length() > 1000) {
            throw new org.springframework.web.server.ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid question");
        }
        var facts = service.sales(from, until);
        return Map.of("facts", facts, "knowledge", assistant.searchDocs(question, 5, knowledgeBaseId));
    }

    @GetMapping("/me")
    RetailAccess.Actor me() {
        return access.require();
    }

    @GetMapping("/dataset")
    Map<String, Object> summary() {
        return service.summary();
    }

    @GetMapping("/products")
    List<RetailRepository.Product> products(@RequestParam(defaultValue = "") String after,
                                            @RequestParam(defaultValue = "25") int limit) {
        return service.products(after, limit);
    }

    @GetMapping("/products/{sku}")
    RetailRepository.Product product(@PathVariable String sku) {
        return service.product(sku);
    }

    @PutMapping("/products/{sku}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void rename(@PathVariable String sku, @RequestBody ProductEdit edit) {
        service.rename(sku, edit.name(), required(edit.version()));
    }

    @GetMapping("/orders")
    RetailService.OrderPage orders(@RequestParam LocalDate from, @RequestParam LocalDate until,
            @RequestParam(required = false) String country, @RequestParam(required = false) LocalDateTime cursorDate,
            @RequestParam(required = false) Integer cursorId, @RequestParam(defaultValue = "25") int limit) {
        return service.orders(from, until, country, cursorDate, cursorId, limit);
    }

    @GetMapping("/orders/{id}/lines")
    List<Map<String, Object>> orderLines(@PathVariable int id, @RequestParam(defaultValue = "0") int after,
                                       @RequestParam(defaultValue = "25") int limit) {
        return service.orderLines(id, after, limit);
    }

    @GetMapping("/sales")
    RetailService.SalesReport sales(@RequestParam LocalDate from, @RequestParam LocalDate until) {
        return service.sales(from, until);
    }

    @GetMapping("/sales/products")
    RetailService.ProductSalesReport productSales(@RequestParam LocalDate from, @RequestParam LocalDate until,
                                                   @RequestParam(required = false) String sku) {
        return service.productSales(from, until, sku);
    }

    @GetMapping("/inventory")
    List<Map<String, Object>> inventory(@RequestParam int warehouse, @RequestParam(required = false) String sku,
            @RequestParam(defaultValue = "false") boolean low, @RequestParam(defaultValue = "25") int limit) {
        return service.inventory(warehouse, sku, low, limit);
    }

    @PutMapping("/inventory/{warehouse}/{sku}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void updateStock(@PathVariable int warehouse, @PathVariable String sku, @RequestBody StockEdit edit) {
        service.updateStock(warehouse, sku, required(edit.onHand()), required(edit.version()));
    }

    @GetMapping("/suppliers")
    List<Map<String, Object>> suppliers() {
        return service.suppliers();
    }

    @GetMapping("/purchases")
    List<Map<String, Object>> purchases(@RequestParam int warehouse, @RequestParam(defaultValue = "0") int after,
                                       @RequestParam(defaultValue = "25") int limit) {
        return service.purchases(warehouse, after, limit);
    }

    @GetMapping("/cache")
    RetailProductCache.Stats cacheStats() {
        return service.cacheStats();
    }

    private static int required(Integer value) {
        if (value == null) {
            throw new org.springframework.web.server.ResponseStatusException(HttpStatus.BAD_REQUEST, "缺少必填参数");
        }
        return value;
    }
}
