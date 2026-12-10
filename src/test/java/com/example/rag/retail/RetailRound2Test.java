package com.example.rag.retail;

import java.math.BigDecimal;
import java.util.List;

import com.alibaba.fastjson2.JSON;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

class RetailRound2Test {
    @Test
    void compactProductEncodingPreservesUnicodeAndDelimiters() {
        var product = new RetailRepository.Product("85123A", "茶灯\nSKU", 15);
        assertThat(RetailProductCache.unpackProduct(product.sku(), RetailProductCache.packProduct(product)))
            .isEqualTo(product);
        assertThatThrownBy(() -> RetailProductCache.unpackProduct(product.sku(), "missing separator"))
            .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void productSalesCachePreservesExactDecimalsAndRowOrder() {
        var first = new RetailRepository.ProductSales("85123A", -2, new BigDecimal("-15.030001"), 1);
        var second = new RetailRepository.ProductSales("85123B", 4, new BigDecimal("1.000000"), 4);
        var report = new RetailService.ProductSalesReport("GBP", List.of(first, second));
        assertThat(JSON.parseObject(JSON.toJSONString(report), RetailService.ProductSalesReport.class)).isEqualTo(report);
    }

    @Test
    void malformedToolArgumentsDoNotReachService() {
        var service = mock(RetailService.class);
        var tool = new RetailTool(mock(org.springframework.jdbc.core.JdbcTemplate.class), service);
        assertThatThrownBy(() -> tool.sales("2011-13-01", "2011-10-01")).isInstanceOf(java.time.DateTimeException.class);
        assertThatThrownBy(() -> tool.inventory(1, " ")).isInstanceOf(ResponseStatusException.class);
        verifyNoInteractions(service);
    }
}
