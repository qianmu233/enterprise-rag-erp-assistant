package com.example.rag.retail;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.List;
import java.util.Map;

import com.example.rag.chat.chart.model.BusinessToolResult;
import com.example.rag.chat.guard.BusinessDataTurnGuard;
import org.junit.jupiter.api.Test;
import org.springframework.ai.document.Document;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class RetailFactRendererTest {
    private final BusinessDataTurnGuard guard = mock(BusinessDataTurnGuard.class);
    private final RetailFactRenderer renderer = new RetailFactRenderer(guard);

    @Test
    void rendersOnlySqlFactsAndRetrievedSources() {
        var finance = new BusinessToolResult(1, "retail_sales_totals", "code", List.of(Map.of(
            "from", "2011-10-01", "until", "2011-10-04", "net_gbp", new BigDecimal("75602.510000"),
            "net_units", 32936, "invoices", 127)), Instant.EPOCH);
        var evidence = Document.builder().text("净销售额按数量和单价计算。")
            .metadata(Map.of("citation_index", 3)).build();

        assertThat(renderer.render("auto", "净销售额与规则是什么？", List.of(finance), List.of(evidence)))
            .contains("75602.51 GBP", "32936", "127", "制度摘录 [3]", "单价");
    }

    @Test
    void absenceOfAuthorizedToolDataCannotProduceBusinessValues() {
        when(guard.requiresCurrentBusinessData("data", "sales")).thenReturn(true);
        assertThat(renderer.render("data", "sales", List.of(), List.of())).isEqualTo("资料不足，无法确认。");
    }
}
