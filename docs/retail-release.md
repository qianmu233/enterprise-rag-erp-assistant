# 零售 ERP 与 RAG 发布说明

## 快速演示

在 Windows x86-64 AVX2 环境安装 JDK 17、Maven、Python 3.12 和 Docker Desktop。运行 `start-retail.bat` 启动演示档，或用 `start-retail.bat -Dataset test` 启动十万档、`start-retail.bat -Dataset full` 启动全量档。首次构建会从固定上游版本准备嵌入模型并验证 SHA-256，已有同一文件会复用。打开 [零售工作台](http://127.0.0.1:28080/retail.html) 后，从项目本地 `.local/retail.env` 读取随机生成的演示账号密码。需要演示真实对话时，在该文件中配置已授权的 `DEEPSEEK_API_KEY` 并重启。

依次用财务和普通员工登录，同一路径查询商品销售。财务可以查看以 GBP 表示的统计，员工收到权限拒绝。随后使用已入库的共享库存制度查询预警条件，打开引用定位原文。演示混合问答时，用财务账号询问 “2011-08-07 到 2011-08-10（不含结束日）的净销售额、净销量与发票张数，并说明销售额的币种和公式”。金额与数量从授权工具获取，制度口径由知识库提供。全新环境请先按复现指南入库制度。 [财务工作台](retail-round2-evidence/screenshots/workbench-finance.png) · [员工工作台](retail-round2-evidence/screenshots/workbench-employee.png) · [OpenAPI](../src/main/resources/static/retail-openapi.yaml) · [导入与复现](retail-reproduce.md)

## 系统架构

```mermaid
flowchart LR
    UI["零售工作台与 OpenAPI"] --> HTTP["Spring MVC · REST / SSE"]
    HTTP --> Auth["Spring Security · BCrypt · RBAC"]
    Auth --> ERP["零售业务服务 · 参数校验 · 范围权限"]
    Auth --> AI["Spring AI · 会话和工具编排"]
    ERP --> SQL[("MySQL · ERP 快照、账号和审计")]
    ERP --> Cache[("Redis · 销售排行 Cache Aside")]
    AI --> ERP
    AI --> RAG["文档入库与授权检索"]
    RAG --> SQL
    RAG --> Vector[("PostgreSQL / PgVector")]
    AI --> Model["配置的对话模型"]
    AI --> Render["依据授权工具与来源渲染"]
    Render --> HTTP
    HTTP --> Metrics["Micrometer · 请求 ID"]
    ERP --> Metrics
```

MySQL 是销售、库存、权限和审计的业务来源。HTTP 和模型工具复用业务服务做授权，缓存只存重复排行并在故障时回源。库存写入受版本号约束，提交后触发相关失效。Micrometer 记录 JDBC、Redis、检索、认证及接口阶段，管理端点受管理员权限保护。 [缓存、权限与可观测性证据](retail-round2.md)

## 数据库 ER 图

```mermaid
erDiagram
    retail_dataset ||--o{ retail_raw : contains
    retail_dataset ||--o{ retail_customer : scopes
    retail_dataset ||--o{ retail_product : scopes
    retail_dataset ||--o{ retail_order : scopes
    retail_customer o|--o{ retail_order : places
    retail_raw ||--o| retail_line : normalizes
    retail_order ||--o{ retail_line : includes
    retail_product ||--o{ retail_line : identifies
    retail_dataset ||--o{ retail_sales_daily : scopes
    retail_dataset ||--o{ retail_warehouse : scopes
    retail_dataset ||--o{ retail_supplier : scopes
    retail_warehouse ||--o{ retail_inventory : stocks
    retail_product ||--o{ retail_inventory : identifies
    retail_inventory ||--o{ retail_purchase : replenishes
    retail_supplier ||--o{ retail_purchase : supplies
    retail_department ||--o{ retail_account : includes
```

图中连线对应 MySQL 外键。历史发票允许客户为空。商品以 `(dataset_id, sku)` 唯一，发票编号在同一数据集唯一，明细用 `(dataset_id, source_row)` 保留原始行关联。库存以 `(dataset_id, warehouse_id, sku)` 唯一，采购引用库存与供应商的复合键。按日销售汇总经导入事务生成。账号的仓库范围、租户审计身份、角色与知识库之间的关联由业务层控制。 [零售 DDL](../src/main/resources/db/retail/schema.sql)

```mermaid
flowchart LR
    ACL["MySQL · retail_knowledge_acl"] -->|租户与角色| KB["MySQL · a_knowledge_base"]
    KB -->|文档及版本| DOC["MySQL · a_knowledge_document"]
    DOC -.->|知识库、文档与版本元数据| V["PgVector · vector_store"]
    CONV["MySQL · a_chat_conversation"] --> MESSAGE["MySQL · a_chat_message"]
    CONV --> TOOLS["MySQL · a_tool_call_log"]
```

跨库箭头描述应用通过元数据匹配的逻辑关系。 [会话与知识库 DDL](../src/main/resources/db/init/conversation-billing-schema.sql)

## RAG 与数据工具流程

```mermaid
flowchart TD
    Upload["上传 · 解析、切片、内容哈希与模型标识"] --> Embed["固定 MiniLM 384 维嵌入"]
    Embed --> Ready["PgVector 保存片段，MySQL 提交当前可读版本"]
    Query["问题 · knowledge / data / auto"] --> Identity["服务端认证与知识库授权"]
    Identity -->|knowledge / auto| Eligible["限定租户、知识库、当前版本、嵌入模型"]
    Ready --> Eligible
    Eligible --> Dense["向量召回"]
    Eligible --> Keyword["PostgreSQL 中文二字切分与关键词召回"]
    Dense --> Merge["RRF 排序融合 · 选择证据"]
    Keyword --> Merge
    Identity -->|data / auto| Tools["业务服务再次授权 · 校验工具参数"]
    Tools --> Mysql["SQL 计算与工具结果"]
    Merge --> Answer["Spring AI · 答案和引用"]
    Mysql --> Answer
    Answer --> Output["服务端呈现业务数值 · 来源定位 · REST / SSE"]
```

零售默认混合检索，`RETAIL_HYBRID_SEARCH=false` 可切回向量。语料内容作为证据传入模型，工具权限仍由 Java 控制。向量和关键词候选都依赖可读文档条件。银行 BGE 与 Cross-Encoder 在独立离线环境运行。 [效果、延迟与负例](retail-round2.md#银行离线检索与零售验证)

## 开源来源与个人贡献

| 阶段 | 内容 |
| --- | --- |
| 上游 4.0.0，`b0bd1fd` | ERP 示例业务与工具、基础向量问答、会话、图表与工作台；Spring AI、PgVector 等能力来自各自项目。 |
| 先前公开快照 | 下游改进 SSE 跨块处理、协议与工具测试、可选模型网关、拒答与输出诊断、历史 50 题对照。独立 Git 根保留了来源及许可。 |
| 零售升级分支，`93a463f` 至 `7f5c069` | 可重复导入公开 UCI 交易、版本化业务快照、ERP REST 服务与游标、角色及数据范围控制、工具与文档权限、库存版本冲突、Redis 及自动验收。 |
| 第二轮，`fc2b878` 至 `67235bc` | 排行缓存策略与阶段指标、零售混合检索默认配置、BGE 离线实验和真实模型成对验证。 |
| 发布准备 | 匿名人工审核、发布资产检查、复现说明、架构与面试材料。 |

保留 Apache-2.0 与第三方声明。RAGFlow 和 Dify 的选型说明只涉及职责和架构，仓库证据未评价它们的性能。 [上游固定提交](https://github.com/ly1836/spring-ai-rag-demo/tree/b0bd1fd571e57e4943b5768a41bef0dba86852b3) · [NOTICE](../NOTICE) · [第三方资源](third-party-resources.md)
