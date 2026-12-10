# 零售数据与后端升级

## 基线审计

2026-12-05 从目标仓库最新的本地干净副本 `publish/enterprise-rag-erp-assistant-docs-20261126` 的 `874cad8` 创建 `feature/enterprise-retail-upgrade`。旧开发副本 `spring-ai-rag-demo` 指向上游远程，含未提交的工作台与图表变更。2026-10-29 发布副本另有未提交的文档。两个副本保留原状。

| 审计项 | 结果 |
| --- | --- |
| JDK / Maven | Java 25.0.4.1、Maven 3.9.1，字节码目标 17。JDK 25 需要显式开启 Lombok 注解处理。 |
| 模型 | 本地多语言 MiniLM-L12-v2，384 维、128 token、余弦，已有 PgVector HNSW 配置。从旧副本读取与仓库 LFS 指针哈希一致的模型，无需重新下载。 |
| 基线测试 | 初次因注解处理及 LFS 指针失败，补齐环境后对独立基线快照运行 417 项 Java 测试和 16 项 Python 测试，均通过。 |
| 中间件 | Docker Desktop 29.8.1，验收使用 MySQL 8.0.46、PostgreSQL 16 / PgVector、Redis 7.4。E 盘审计时约 26 GB 可用。 |
| 原有功能 | ERP 演示种子、MyBatis-Plus、动态 SQL 工具、会话、计费、文档版本、引用、SSE、静态页面和 50 题评测。默认旧入口依赖受信网关的租户头。 |

上游示例提供 Spring AI、ERP 工具、基本 RAG 和前端。原公开快照已有 SSE 协议、模型适配、版本化知识库和质量诊断等改进。本分支新增公开数据导入、零售业务、授权和审计、Redis、预聚合、可选检索融合与验收。旧静态页面和原有外部演示启动器继续供原配置使用。 [原有二次开发记录](../README.md#二次开发与关键改进)

## 快速启动

运行 `start-retail.bat`。默认演示档，完整档用 `start-retail.bat -Dataset full`，十万级档用 `start-retail.bat -Dataset test`。需要 Docker Desktop、Java 17、Maven 和 Python 3.12。初次启动生成 `.local/retail.env`，其中四个演示账号的密码随机生成。导入数据由独立卷保留，再次启动跳过已导入的档位。构建时校验或下载固定版本的嵌入资产。 [现行复现指南](retail-reproduce.md)

- 工作台地址为 `http://127.0.0.1:28080/retail.html`，OpenAPI 位于 `/retail-openapi.yaml`。
- 账号是 `admin`、`employee`、`warehouse`、`finance`。接口使用 HTTP Basic 和请求头 `X-ERP-Request: 1`，工作台仅在页面内存持有授权信息。
- 用 `python scripts/retail/seed_knowledge.py` 导入三份演示制度，重复上传同一份内容沿用当前文档版本。通过启动脚本安装 Python 依赖时，执行其他脚本前设置 `$env:PYTHONPATH = '.local/python'`。
- 对话调用由显式提问或真实模型评测触发。使用真实模型前在本地环境配置对应密钥。业务查询和只检索模式无需远程模型。
- `-SkipBuild` 复用构建，`-SkipInfra` 复用容器。可配置 `RETAIL_HTTP_PORT`、`RETAIL_CACHE_ENABLED` 和 `RETAIL_HYBRID_SEARCH`。

~~~mermaid
flowchart LR
    UI["零售工作台"] --> S["Spring Security / 租户身份"]
    S --> R["Controller → Service → JDBC Repository"]
    R --> M[("MySQL")]
    R --> C[("Redis 商品缓存")]
    S --> A["Spring AI 对话与 SSE"]
    A --> T["受控工具"] --> R
    A --> K["ACL / 活动文档版本"]
    K --> P[("PgVector / 可选关键词索引")]
    K --> M
    X["UCI 工作簿"] --> I["清洗 / 版本化导入"] --> M
    B["银行基准"] --> E["独立离线评测"]
~~~

## 数据来源与表结构

| 档位 | 入库原始行 | 有效行 | 去重移出 | 交易明细 | 商品 | 发票 | 有标识客户 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| demo | 2,380 | 2,380 | 36 | 2,344 | 1,162 | 112 | 90 |
| test | 100,018 | 100,018 | 1,094 | 98,924 | 3,752 | 5,524 | 1,734 |
| full | 1,067,371 | 1,067,371 | 34,335 | 1,033,036 | 5,304 | 53,628 | 5,942 |

- Chen, D. (2012) Online Retail II 是一家英国零售商的历史交易，CC BY 4.0。字段为发票号、商品编码、描述、数量、交易时间、单价、客户标识及国家。缺失描述或客户仍保留。取消发票独立记录。有效行指字段可解析，包含带符号调整、零值和负价。完整清洗后按全部业务字段去重，完整原始层继续保存每行。发票级属性取首次有效记录。演示与测试档保留选中发票的其他明细，因此超过目标行数。 [UCI 数据与字典](https://archive.ics.uci.edu/dataset/502/online+retail+ii)
- Microsoft AdventureWorks 提供 SQL Server 的 OLTP、DW 和 LT 示例，样例仓库采用 MIT 许可。已核查资料，未导入其 SQL Server 备份。 [示例数据库](https://learn.microsoft.com/en-us/sql/samples/adventureworks-install-configure) · [许可](https://github.com/microsoft/sql-server-samples/blob/master/license.txt)
- Bank RAG Benchmark 为 CC BY 4.0，包含 100 份 PDF 和 450 题。离线脚本用独立语料和 PostgreSQL 临时表。零售知识库收录项目编写的演示制度。 [Bank RAG Benchmark](https://github.com/sjtu-suzhou-ai-zhiwei-tech/bank-rag-benchmark)
- 库存、采购、仓库和供应商为基于商品集合确定性生成的仿真数据。企业员工、部门和制度同样是演示数据。

| 表 | 键与职责 |
| --- | --- |
| `retail_dataset` / `retail_raw` | 快照标识包含来源哈希，原始记录保留源行号、原字段 JSON 与清洗状态 |
| `retail_customer` / `retail_product` | 数据集内客户号和 SKU，商品名称编辑使用乐观锁 |
| `retail_order` / `retail_line` | 发票号在数据集内唯一，明细关联发票、商品和原始行 |
| `retail_sales_daily` | `(dataset_id, sale_date)`，从发票和交易明细计算净额、净销量、发票数 |
| `retail_warehouse` / `retail_inventory` | 库存键为 `(dataset_id, warehouse_id, sku)`，带数量与版本约束 |
| `retail_supplier` / `retail_purchase` | 仿真采购关联数据集内库存和供应商 |
| `retail_department` / `retail_account` | 租户内部门、账户和角色，仓库人员绑定仓库 |
| `retail_knowledge_acl` / `retail_audit` | 库级角色授权与租户级业务审计 |

MySQL 导入采用 `LOAD DATA LOCAL INFILE`，事务中验证写入行数和警告。同一快照通过数据库命名锁串行发布。日聚合与原始和规范层在同一事务发布；重跑已有档位可补建旧数据的聚合。交易快照不可在业务接口编辑。完整 DDL 见 [schema.sql](../src/main/resources/db/retail/schema.sql)。

## 授权与缓存

| 角色 | 商品 | 财务销售和发票 | 仓库和采购 | 知识库与管理 |
| --- | --- | --- | --- | --- |
| 普通员工 | 读 | 拒绝 | 拒绝 | 共享及获授予的库 |
| 仓库人员 | 读 | 拒绝 | 授权仓库，库存写入携带版本 | 共享及获授予的库 |
| 财务人员 | 读 | 读 | 拒绝 | 共享及获授予的财务库 |
| 管理员 | 读写 | 读 | 全部演示仓库 | 本租户管理、授权、账号、部门、审计 |

HTTP 与模型工具复用业务授权服务；自然语言和工具参数不能设定租户或角色。检索前校验库级角色权限，候选只允许同租户、同库、匹配模型且当前版本可以读取的片段。ACL 变化时，原用户历史会话中已获授权的旧答案仍会保留。零售业务与混合问答由服务端渲染本轮授权工具返回的数值。混合模式追加授权制度摘录，SSE 在生成结束后发送核实的业务内容。另可通过 `/api/retail/evidence/sales` 获取数据库事实和知识片段。

商品缓存采用 Cache Aside。正值 TTL 为 120–150 秒，空值 TTL 为 20 秒。进程内合并同 Key 回源。提交后用 Redis 脚本推进代次并删除数据，旧回源不能填入新代次。失效失败时数据库写入已提交，旧值可能保留到 TTL，故障时回源 MySQL。库存读写直接访问数据库。库存更新与成功审计在同一事务，权限拒绝审计独立提交。

## 开源方案参考

本项目展示业务权限、结构化数据与 RAG 在同一 Spring 应用中的整合。RAGFlow 侧重通用文档解析和检索上下文，Dify 侧重工作流和模型应用编排。内部实验范围不包含外部系统性能。 [RAGFlow](https://github.com/infiniflow/ragflow) · [Dify](https://github.com/langgenius/dify)
