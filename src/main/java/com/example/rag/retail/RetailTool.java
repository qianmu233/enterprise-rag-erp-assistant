package com.example.rag.retail;

import java.time.LocalDate;
import java.util.List;
import java.util.Map;

import com.example.rag.tool.BaseTool;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.ai.tool.annotation.ToolParam;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.context.annotation.Profile;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
@Profile("retail")
class RetailTool extends BaseTool {
    private final RetailService service;

    RetailTool(@Qualifier("erpJdbcTemplate") JdbcTemplate db, RetailService service) {
        super(db);
        this.service = service;
    }

    @Tool(name = "retail_sales_totals", description = "查询 UCI 零售交易的净销售额 GBP、净销量和发票数，结束日期为开区间。")
    public Map<String, Object> sales(@ToolParam(description = "起始日期 YYYY-MM-DD") String from,
                                    @ToolParam(description = "结束日期 YYYY-MM-DD，不含") String until) {
        var result = service.sales(LocalDate.parse(from), LocalDate.parse(until));
        return Map.of("from", from, "until", until, "currency", result.currency(), "net_gbp", result.netSales(),
            "net_units", result.netUnits(), "invoices", result.invoices());
    }

    @Tool(name = "retail_stock_query", description = "查询指定仓库和商品的库存数量、预警阈值。库存为仿真数据。")
    public List<Map<String, Object>> inventory(@ToolParam(description = "仓库编号 1 至 3") int warehouse,
                                               @ToolParam(description = "商品编码，必填") String sku) {
        return service.inventory(warehouse, RetailService.sku(sku), false, 1);
    }

    @Tool(name = "retail_product_detail", description = "按准确商品编码查询 Online Retail II 商品目录。")
    public RetailRepository.Product product(@ToolParam(description = "商品编码，必填") String sku) {
        return service.product(sku);
    }
}
