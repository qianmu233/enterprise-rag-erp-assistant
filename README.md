# Enterprise RAG & ERP Assistant

**企业知识库与 ERP 智能问答平台**

[English](README_EN.md)

基于 Java 17、Spring Boot 和 Spring AI 构建的企业智能问答平台，面向企业文档检索、销售分析、库存查询、订单查询及经营决策辅助场景。

结合 RAG、Function Calling、MCP 和 SSE 流式响应，实现企业非结构化知识与结构化业务数据的统一问答，并通过角色权限控制、MySQL 查询优化和 Redis 缓存提高系统的可靠性与业务查询效率。

`Java 17` `Spring Boot` `Spring AI` `RAG` `Function Calling` `MCP` `SSE` `MySQL` `Redis` `PgVector` `Docker`

## 1. 项目展示
<img width="2457" height="1212" alt="image" src="https://github.com/user-attachments/assets/9eb09ccf-a38b-4a12-a3a6-111b4ee7c3d2" />

<img width="2512" height="1241" alt="image" src="https://github.com/user-attachments/assets/e1e3e095-d22e-4c4c-b419-531c119ed622" />


前端基于 [RAGFlow](https://github.com/infiniflow/ragflow) 开源组件进行二次开发，提供企业问答、知识库文档、零售业务数据、MCP 工具、角色权限及历史评测等功能。

## 2. 核心功能

| 功能 | 实现说明 |
|---|---|
| RAG 知识库问答 | 文档解析、文本切分、Embedding 向量化、混合检索及证据引用 |
| Function Calling | 模型自主选择业务工具并生成结构化调用参数 |
| ERP 业务查询 | 支持销售、库存、订单及销售排行等结构化数据查询 |
| MCP Server | 通过 Streamable HTTP 对外提供标准化业务工具 |
| 权限控制 | 支持角色权限、知识库权限及仓库级数据访问控制 |
| SSE 流式输出 | 跨数据块缓存与增量处理，过滤内部标记并保留业务字段 |
| MySQL 性能优化 | 基于索引与游标分页优化百万级数据深分页查询 |
| Redis 缓存 | 采用 Cache Aside 模式优化高频销售排行查询 |
| 模型网关 | 可选 Python / FastAPI 网关，支持模型请求转发及异常处理 |
| 实验评测 | 支持检索效果、数据库查询性能、缓存性能及工具调用验证 |

## 3. 应用场景

### 3.1 企业知识库问答

用户可以通过自然语言查询企业制度、业务规范、产品资料和操作流程，系统通过 RAG 检索相关文档并生成带有引用依据的回答。

示例：

- 发现库存低于补货阈值时，仓库应该如何处理？
- 企业销售金额采用什么统计口径？
- 商品采购及库存管理有哪些业务规范？

### 3.2 ERP 智能业务查询

通过 Function Calling 调用后端业务工具，获取数据库中的实际业务结果，而不是由模型直接编造数据。

示例：

- 查询2011年10月份的销售情况。
- 查询指定月份销量排名前10的商品。
- 查询指定仓库的商品库存。
- 根据订单编号查询订单明细。

### 3.3 跨系统 Agent 工具服务

通过 MCP Server 对外提供标准化业务查询工具，使外部 Python Agent 或其他兼容客户端能够发现并调用企业业务能力。

关联项目：[ResearchPilot 多技能、多智能体自主调研与分析平台](https://github.com/qianmu233/research-pilot)

ResearchPilot 可以通过 MCP 获取 ERP 销售及库存数据，并结合多智能体工作流生成经营分析报告。

## 4. 系统架构

```mermaid
flowchart TD
    U["用户"] --> UI["RAGFlow-based Frontend"]
    UI --> AUTH["身份认证与权限校验"]
    AUTH --> API["Spring Boot API"]
    API --> MODE{"问答模式"}

    MODE -->|knowledge| RAG["知识库检索"]
    MODE -->|data| LLM["Spring AI 工具调用"]
    MODE -->|auto| RAG
    MODE -->|auto| LLM

    subgraph KB["知识库与检索"]
        DOC["企业文档"] --> CHUNK["文档解析与切片"]
        CHUNK --> EMB["Embedding"]
        EMB --> PG[("PostgreSQL / PgVector")]
        RAG --> HY["向量检索 / 关键词检索"]
        HY --> PG
        HY --> RR["RRF 融合与重排序"]
        RR --> EV["文档证据"]
    end

    subgraph ERP["ERP 业务服务"]
        LLM --> TOOL["Function Calling"]
        TOOL --> PERM["业务权限校验"]
        PERM --> SVC["Java Business Service"]
        SVC --> CACHE[("Redis")]
        SVC --> MYSQL[("MySQL")]
        CACHE -.->|未命中或不可用| MYSQL
    end

    EXT["ResearchPilot / External Agent"] --> MCP["MCP Server"]
    MCP --> PERM

    EV --> GEN["Spring AI 回答组织"]
    SVC --> GEN
    GEN --> SSE["SSE 增量处理"]
    SSE --> UI
```

系统将企业文档检索、结构化业务查询、权限控制及模型交互进行分层设计。

Function Calling 和 MCP 复用已有 Java 业务服务及授权逻辑，避免针对不同 Agent 重复实现业务查询功能。

## 5. 核心技术实现

### 5.1 RAG 混合检索与证据引用

文档在入库阶段完成解析、切片及 Embedding 向量化，通过 PostgreSQL / PgVector 保存和检索文档向量。

在线问答结合关键词检索与向量检索，使用 RRF 进行结果融合，并通过词项覆盖重排序提高相关证据的检索效果。

在知识库访问及检索阶段进行权限校验，避免未授权文档进入模型上下文。

最终回答保留文档来源及相关引用信息。

### 5.2 Function Calling 与业务查询

通过 Spring AI 将销售、库存、订单等后端业务能力封装为模型可调用的工具。

模型根据用户问题选择工具并生成参数，由应用程序完成参数校验、权限检查、业务执行及结果回传。

系统支持三种问答模式：

| 模式 | 主要用途 |
|---|---|
| `knowledge` | 企业文档与知识库问答 |
| `data` | ERP 结构化业务数据查询 |
| `auto` | 结合知识库检索与业务工具调用 |

业务查询基于受控工具和后端服务执行，模型不直接获得任意数据库访问权限。

### 5.3 MCP Server

基于 Spring AI MCP 集成组件实现 Streamable HTTP 服务，对外提供四类只读业务工具。

| 工具名称 | 功能 |
|---|---|
| `query_sales` | 查询销售统计数据 |
| `query_inventory` | 查询商品及仓库库存 |
| `query_sales_rank` | 查询商品销售排行 |
| `query_orders` | 查询订单及相关明细 |

MCP 客户端可以动态发现工具名称、功能描述及参数定义，并通过标准化协议发起调用。

服务端复用原有 Java Service、MySQL、Redis 和业务授权机制，确保外部 Agent 的工具调用仍受实际权限约束。

### 5.4 角色权限与数据访问控制

系统提供管理员、普通员工、财务及仓储四类本地演示角色。

| 角色 | 账号 | 主要访问范围 |
|---|---|---|
| 管理员 | `admin` | 企业知识库及完整授权业务查询 |
| 普通员工 | `employee` | 商品及授权知识库问答 |
| 财务 | `finance` | 销售、订单、销售排行及授权知识库 |
| 仓储 | `warehouse` | 授权仓库的库存、采购及相关知识库 |

权限校验在服务端执行，而不是仅依靠前端隐藏按钮或模型 Prompt 限制。

例如，仓储角色只能查询其授权仓库。访问未授权仓库时，系统拒绝请求。

Function Calling 和 MCP 工具调用均应遵循相应业务授权规则。

### 5.5 SSE 流式响应优化

针对模型内部标记跨 SSE 数据块输出，以及响应清理过程中业务字段可能被误删的问题，实现跨块缓存和增量处理机制。

- 缓存不完整标记并识别跨块边界。
- 过滤不应出现在最终回答中的内部标记和工具执行提示。
- 保留正常 ERP 业务字段。
- 检查工具参数拼接、工具结果回传及 SSE 完成事件。

通过自动化测试验证正常响应、分块输出及异常场景。

### 5.6 百万级数据查询优化

基于 UCI Online Retail II 公开历史零售交易数据，导入去重后的 **1,033,036条真实历史交易明细**。

针对传统 OFFSET 深分页需要扫描和跳过大量记录的问题，结合索引及游标分页减少不必要的数据扫描。

通过 SQL 执行计划和同条件查询实验验证优化效果。

### 5.7 Redis Cache Aside

针对销售排行等高频聚合查询，引入 Redis 缓存。

读取时，优先查询 Redis；缓存未命中时，查询 MySQL 并回填缓存。

业务数据更新时，在数据库事务成功提交后删除相关缓存，下一次查询时重新加载。

Redis 不可用时回退至 MySQL，保证业务查询的基本可用性。

该设计用于降低重复聚合查询开销，不提供缓存与数据库之间的绝对强一致性保证。

## 6. 实验与工程成果

### 6.1 数据规模

| 数据指标 | 实际规模 |
|---|---:|
| 原始历史零售交易明细 | 1,067,371条 |
| 去重后交易明细 | **1,033,036条** |

数据来源：[UCI Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii)

销售和订单分析基于公开历史交易数据。库存及部分 ERP 扩展业务采用模拟数据，不代表真实企业生产库存。

### 6.2 MySQL 深分页优化

| 指标 | 优化前 | 优化后 |
|---|---:|---:|
| 查询 P95 | 53.35 ms | **8.55 ms** |
| 扫描行数 | 20,025 | **25** |
| 查询方式 | OFFSET 分页 | 索引 + 游标分页 |

P95 查询耗时降低约84%，扫描行数减少约99.88%。

主要收益来自减少深分页中的无效数据扫描，而不是减少业务数据规模。

### 6.3 Redis 销售排行缓存优化

在50并发的重复销售排行查询测试中：

| 指标 | 优化效果 |
|---|---:|
| 查询吞吐量 | **提升57.1%** |
| 查询 P95 | **降低45.2%** |

通过 Redis 复用高频查询结果，减少 MySQL 重复执行聚合和排序操作。

该结果适用于对应的重复查询及缓存测试条件，不代表所有 ERP 接口均获得相同幅度的性能提升。

### 6.4 RAG 检索效果评测

在独立的350道检索评测题上，对比向量检索与 RRF 混合检索及词项覆盖重排序。

| 检索策略 | Recall@5 |
|---|---:|
| 向量检索基线 | 55.14% |
| RRF 混合检索 + 词项覆盖重排序 | **73.93%** |

Recall@5 提升18.79个百分点。

该评测使用独立检索基准，不能直接解释为零售业务问答准确率。

### 6.5 工具调用与系统测试

- 最新版本完成434项 Java 自动化回归测试。
- 验证 Spring AI 模型工具调用及 SSE 流式输出。
- 验证 MCP 工具发现、调用、结果返回和角色权限拒绝。
- 验证 Redis 不可用时的业务查询回退。
- 完成角色登录、知识库问答、业务查询和引用预览的实际浏览器验收。

通过关联项目 ResearchPilot，进一步完成真实 DeepSeek 与 Java ERP 的 MCP 跨系统经营分析评测。

详细的跨系统实验结果见 [ResearchPilot](https://github.com/qianmu233/research-pilot)。

### 6.6 历史问答质量评测

早期版本基于50道固定测试题开展三轮 RAG 问答质量评测：

| 指标 | 第一轮 | 第三轮 |
|---|---:|---:|
| 最终空回答数 | 25/50 | 0/50 |
| 关键事实短语字面命中率 | 36.73% | 53.06% |

该实验用于历史问答质量诊断，与最新独立检索评测采用不同测试集及评价口径。

完整历史测试记录见 [TEST_REPORT.md](TEST_REPORT.md)。

## 7. 技术栈

| 技术 | 用途 |
|---|---|
| Java 17 / Spring Boot | 后端业务服务与接口 |
| Spring AI / ChatClient | 模型交互、RAG 及工具调用 |
| Function Calling | 模型自主选择业务工具及参数生成 |
| MCP | 标准化业务工具服务 |
| PostgreSQL / PgVector | 文档向量存储及语义检索 |
| ONNX Runtime / Embedding | 本地文本向量生成 |
| RRF / Reranking | 混合检索及候选证据排序 |
| MySQL | ERP 业务数据及应用数据存储 |
| Redis | 高频销售排行缓存 |
| SSE | 大模型流式响应 |
| Python / FastAPI | 可选模型网关 |
| RAGFlow | 开源前端组件及工作台二次开发 |
| Docker Compose | 本地依赖服务部署 |
| Maven / JUnit 5 | 项目构建与自动化测试 |

## 8. 快速启动

### 环境要求

- JDK 17
- Maven
- Node.js
- Docker Desktop / Docker Compose
- PostgreSQL / PgVector、MySQL、Redis
- Git LFS（需要获取相应模型资源时）
- Python 环境（启用可选模型网关时）
- 已配置的本地或云端大模型服务

### 8.1 克隆项目

```bash
git clone https://github.com/qianmu233/enterprise-rag-erp-assistant.git
cd enterprise-rag-erp-assistant
```

### 8.2 Windows 一键启动

完成必要的环境准备后，使用项目提供的启动脚本：

```text
启动企业知识库ERP.bat
```

启动脚本负责检查项目依赖、数据库容器状态和服务就绪情况，并启动前后端应用。

默认前端访问地址：

```text
http://127.0.0.1:5172
```

### 8.3 本地演示账号

系统支持以下演示账号：

- 管理员：`admin`
- 普通员工：`employee`
- 财务：`finance`
- 仓储：`warehouse`

密码由本地启动和配置流程生成或设置，具体以本地 `.local/retail.env` 中对应的 `RETAIL_*_PASSWORD` 配置为准。

公开仓库不包含实际生效的演示密码、API Key 或其他认证凭据。

### 8.4 MCP 工具服务

启动对应 ERP MCP 服务后，兼容客户端可以通过配置的 Streamable HTTP 地址连接服务。

业务工具发现、调用及访问权限均以实际服务配置为准。

使用跨系统经营分析功能时，可结合 ResearchPilot 进行演示。


## 9. 技术文档

- [应用启动、问答流程与协议复现](docs/p2-demo.md)
- [可选模型网关](docs/model-gateway.md)
- [历史测试与质量验证报告](TEST_REPORT.md)
- [RAG 检索对照实验](docs/p2-rag-quality-comparison.md)
- [来源与修改记录](docs/publication-sync.md)

## 10. 开源来源与许可证

本项目基于以下开源项目进行二次开发：

- 后端基础应用：[ly1836/spring-ai-rag-demo](https://github.com/ly1836/spring-ai-rag-demo)
- 前端组件：[RAGFlow](https://github.com/infiniflow/ragflow)

在原有应用基础上，主要完成了企业业务问答扩展、权限控制、SSE 流式响应优化、混合检索评测、百万级数据查询优化、Redis 缓存、MCP 工具服务及独立前端集成。

项目采用 Apache License 2.0。

具体许可条款、上游来源及第三方资源信息见 [LICENSE](LICENSE)、[NOTICE](NOTICE) 和[第三方资源清单](docs/third-party-resources.md)。

欢迎通过 Issues 交流问题与改进建议。
