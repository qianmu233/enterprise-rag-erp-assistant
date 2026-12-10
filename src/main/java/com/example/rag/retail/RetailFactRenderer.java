package com.example.rag.retail;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import com.example.rag.chat.chart.model.BusinessToolResult;
import com.example.rag.chat.guard.BusinessDataTurnGuard;
import org.springframework.ai.document.Document;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

@Component
@Profile("retail")
public class RetailFactRenderer {
    private final BusinessDataTurnGuard guard;

    RetailFactRenderer(BusinessDataTurnGuard guard) {
        this.guard = guard;
    }

    public boolean applies(String mode) {
        return "data".equals(mode) || "auto".equals(mode);
    }

    public String render(String mode, String question, List<BusinessToolResult> results, List<Document> sources) {
        List<String> facts = new ArrayList<>();
        for (var result : results) {
            for (var row : result.rows()) {
                String line = format(result.toolName(), row);
                if (line != null && !facts.contains(line)) {
                    facts.add(line);
                }
            }
        }
        if (facts.isEmpty() && guard.requiresCurrentBusinessData(mode, question)) {
            return "资料不足，无法确认。";
        }
        if ("auto".equals(mode)) {
            for (int i = 0; i < Math.min(sources.size(), 2); i++) {
                Document document = sources.get(i);
                Object index = document.getMetadata().get("citation_index");
                String content = document.getText().strip().replaceAll("\\s+", " ");
                if (!content.isEmpty()) {
                    facts.add("制度摘录 [" + (index instanceof Number number ? number.intValue() : i + 1)
                        + "] " + text(content));
                }
            }
        }
        return facts.isEmpty() ? "资料不足，无法确认。" : String.join("\n\n", facts);
    }

    private String format(String name, Map<String, Object> row) {
        return switch (name) {
            case "retail_sales_totals" -> "查询区间 " + text(row.get("from")) + " 至 " + text(row.get("until"))
                + "（不含结束日），净销售额 " + text(row.get("net_gbp")) + " GBP，净销量 "
                + text(row.get("net_units")) + "，发票数 " + text(row.get("invoices")) + "。";
            case "retail_stock_query" -> "仿真库存 · 仓库 " + text(row.get("warehouse_id")) + " · 商品 "
                + text(row.get("sku")) + " · 可用数量 " + text(row.get("on_hand")) + " · 补货阈值 "
                + text(row.get("reorder_point")) + "。";
            case "retail_product_detail" -> "商品 " + text(row.get("sku")) + " · " + text(row.get("name")) + "。";
            default -> null;
        };
    }

    private static String text(Object value) {
        if (value instanceof BigDecimal amount) {
            return amount.stripTrailingZeros().toPlainString();
        }
        return String.valueOf(value).replace("<", "&lt;").replace(">", "&gt;");
    }
}
