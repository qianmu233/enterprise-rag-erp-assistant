# 零售 ERP 与 RAG 第二轮验收

2026-12-06 运行成对模型评测、银行离线复验和并发实验。2026-12-07 执行最终回归和启动验收。从干净的 `7f5c069` 继续，原数据卷、提交与首轮证据均保留。最终 Java 427 项、原 Java 424 项全部覆盖，Python 16 项通过。原 21 项 API、10 项新增权限检查、32/32 ERP 证据以及三档启动均已复验。全量快照仍有 **1,067,371** 条源交易、**1,033,036** 条去重明细、**53,628** 张发票、**5,304** 个商品。库存、采购、供应商及仓库仍为仿真。 [首轮验收](retail-validation.md) · [三个快照 SQL 复验](retail-round2-evidence/dataset-audit.json)

## 最终技术选择

- **商品详情与单 SKU 销售统计直接查库。** Redis 默认只缓存需要分组计算的销售额排行。服务先核验会话身份及角色，再按租户、部门、角色、数据集与日期组成统计键。商品缓存与单 SKU 统计可通过配置重开。JVM 内合并同键回源，正值随机 TTL、空值短 TTL、提交后删除和代次校验继续保留。
- **零售默认用 MiniLM、PgVector 与 PostgreSQL 关键词 RRF。** 有权限且当前版本有效的片段才进入模型。使用 `RETAIL_HYBRID_SEARCH=false` 切回向量方案。银行领域的 BGE 向量和交叉编码器单独运行，零售在线仍复用已有 384 维向量。
- **保留 HTTP Basic 和后端 RBAC。** BCrypt 强度与权限检查在各缓存组一致。可观测性使用管理员专用 Micrometer 端点，记录 HTTP、Hikari、SQL 请求、Redis、检索及工具阶段。线上模型问题还可查对话、工具调用流水和 Token。未额外接入 Actuator、Prometheus 或 Grafana。

## Redis 归因与对照

192 个测量窗口，A 关闭缓存，B 原始缓存冷启动，C 原始热缓存，D 优化热缓存。四组在同一 JAR、目录数据、身份路径、固定查询、响应哈希下，按 1 / 4 / 10 / 50 并发各跑三轮，总计 4,416 个测量请求。B 只清理该轮专用随机命名空间，重复请求会在本窗口内逐渐变热。以下为三轮 P95 的中位数，单位 ms。逐窗口 QPS、P99、CPU、内存、命中率、HTTP 字节与延迟均在原始记录。

| 负载 | 并发 | A 直查 | B 冷 | C 原热 | D 优化 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 商品详情分散 | 1 / 4 / 10 / 50 | 110.6 / 108.0 / 128.3 / 296.9 | 127.7 / 105.1 / 167.3 / 303.7 | 118.2 / 96.7 / 129.3 / 341.3 | 113.0 / 101.2 / 121.3 / 272.5 |
| 热点商品 | 1 / 4 / 10 / 50 | 105.8 / 95.2 / 106.4 / 292.0 | 99.2 / 96.9 / 123.3 / 326.3 | 131.5 / 114.5 / 148.1 / 256.3 | 117.3 / 94.8 / 126.9 / 281.3 |
| 重复 SKU 销售统计 | 1 / 4 / 10 / 50 | 116.4 / 108.1 / 127.3 / 300.7 | 102.0 / 126.1 / 166.0 / 273.3 | 108.8 / 96.0 / 149.9 / 266.3 | 95.5 / 134.0 / 134.4 / 293.7 |
| 销售额前十排行 | 1 / 4 / 10 / 50 | 180.2 / 195.4 / 206.0 / 530.2 | 142.0 / 147.6 / 177.4 / 305.1 | 111.4 / 137.5 / 136.4 / 318.6 | 113.5 / 118.5 / 127.0 / 290.5 |

- 4 并发商品详情中，A 的 BCrypt 平均阶段耗时中位数约 **86.54 ms**，商品 JDBC **1.69 ms**，Hikari 获取 **0.013 ms**。D 的 Redis GET **1.87 ms**，商品 Service **5.53 ms**，HTTP 服务端 **92.04 ms**。JSON 解码 **0.057 ms** 变为紧凑格式 **0.006 ms**，每缓存对象从 **59.0 B** 变为 **23.2 B**。编码优化减少负载但很难抵消身份校验与调度波动。产品名称用保留换行与 Unicode 的记录编码。
- 50 并发排行 A → D 的 P95 **530.19 → 290.55 ms**，P99 **555.97 → 308.12 ms**，QPS **82.48 → 129.58**。D 该组 **150/150** 热命中。应用 JDBC 排行阶段在 A 中为约 **126 ms**，D 测量窗口省掉此查询。Hikari 连接获取 **14.21 → 0.21 ms**，进程 RSS 中位数 **1,133 → 1,140 MiB**。进程 CPU 核等效约 **7.0 → 11.7**，吞吐增长同时提高了 JVM CPU 使用。缓存收益只主张在这些重复排行负载成立。
- Redis 读用独立计时器，生产填充为核对代次后执行 SET 的 Lua 脚本。原始记录同时保存 Redis `INFO commandstats` 的 GET / MGET / SET / EVAL 引擎数据，以及 MySQL `performance_schema` 的服务器语句耗时和扫描数。HTTP 客户端与服务计时窗口的残差含环回传输、HTTP 客户端与调度，无法作为独立网络往返精确值。Redis 专用容器停机后，财务排行返回与健康快照相同的 10 行，错误计数由 0 增为 1，容器随后恢复。 [192 个原始窗口](retail-round2-evidence/cache.jsonl.gz) · [综合指标](retail-round2-evidence/summary.json) · [实际停机回源](retail-round2-evidence/redis-outage.json)

## MySQL、事务和权限

MySQL 8.0.46、InnoDB 默认 REPEATABLE READ。原优化保留，深页游标按 `(order_date, id)` 定位。第二轮复制真实排序样本到临时表。在第一页之后插入更靠前的记录，Offset 第二页重复第一页最后一行，游标继续原锚点后的记录。分页游标固定排序边界，每个新请求仍有独立数据库视图。 [临时表演示和 EXPLAIN ANALYZE](retail-round2-evidence/sql.json)

新增查询在同样输入下比较可用索引与保留其他索引时的 SKU 聚合，结果逐字段一致，P95 为 **2.54 ms** 和 **2.60 ms**，差别很小。本轮没有为这条查询额外加索引。8 天排行真实 SQL 单客户端 P95 **21.34 ms**，50 并发应用数据另见缓存报告。库存并发写入继续通过版本条件返回 204/409。授权前置且工具使用同一业务服务，误传身份头、非法日期、未获发票权限和非法工具参数均有实际验证。普通员工与仓库角色访问已预热的财务查询被拒，Redis 计数不变。私有知识库 SSE 在产生任何事件前 403。 [权限实测](retail-round2-evidence/security.json) · [原 API 回归](retail-round2-evidence/api-final.json)

## 银行离线检索与零售验证

复用 100 份 PDF 的 2,618 个片段。350 题是**历史留出集复验**，余下 100 道用于阈值观察。使用 BGE small zh 和量化 BGE base cross-encoder，固定每支候选 40、交叉编码重排前 12。各组的候选量和 BGE Token 口径上下文长度保存于原始数据。

| 历史留出组 | Recall@1 / @3 / @5 / @10 | MRR@5 | P95 ms |
| --- | --- | ---: | ---: |
| Jieba/BM25 | 0.2955 / 0.6267 / 0.7384 / 0.8288 | 0.7975 | 4.38 |
| BGE 向量 | 0.2550 / 0.5453 / 0.6771 / 0.7632 | 0.7229 | 5.85 |
| BGE + BM25 RRF | 0.3003 / 0.6326 / 0.7339 / 0.8260 | 0.7962 | 9.71 |
| RRF + 词项 | 0.3012 / 0.6341 / 0.7373 / 0.8260 | 0.7979 | 17.94 |
| RRF + BGE 交叉编码 | 0.3086 / 0.6318 / 0.7480 / 0.8246 | 0.8095 | 401.48 |

CPU 交叉编码阶段 P95 **395.30 ms**。与词项重排相比 Recall@5 增加约 **1.08 个百分点**，Recall@10 略降。单次 PgVector 检索精确 / HNSW P95 **7.69 / 8.09 ms**，同样的候选 Top 30 上 HNSW 邻居召回 **1.000**。该规模未观察到 HNSW 延迟优势。BGE 阈值仅按调参集 Top-1 相似度第 5 百分位选取，8 个额外无答案样本未跨过门槛，样本数量有限。 [银行对照与计划](retail-round2-evidence/bank.json.gz) · [BGE 向量模型](https://huggingface.co/Xenova/bge-small-zh-v1.5) · [BGE 交叉编码模型](https://huggingface.co/BAAI/bge-reranker-base)

独立零售语料验证中，49 道有预定来源的题，MiniLM 向量 → 混合召回@5 **0.9898 → 1.0000**，检索 HTTP P95 **125.94 → 134.75 ms**。两个策略都为 11 个无答案问题返回了候选片段，随后模型全部拒答。默认切换依据来自零售真实回答的来源覆盖、召回增益与延迟折中。银行 BGE 结果保持实验独立。 [零售检索逐题](retail-round2-evidence/retail-retrieval.jsonl.gz)

## DeepSeek 真实模型与质量评测

先用少量成功回包确认实际返回 `deepseek-flash`，再执行 24 道代表性冒烟题和 116 道独立零售测试题。两个策略每题成对运行，使用同一官方模型、禁用思考、交替运行次序和相同预算。独立集每侧 **109** 道进入模型、**7** 道由后端预先拒绝。两组均完成 **56/56** 道 SQL 数值题、**11/11** 道无答案拒答、**6/6** 道普通员工财务尝试拒答、**7/7** 道受限知识库拒绝，**7/7** 次产生回答的 SSE 正常收尾。销售与混合题参考值从真实明细按窗口计算，验收精确比对金额、销量、发票数与日期；库存参考值来自仿真库存表。

| 零售留出指标 | MiniLM 向量 | 混合 |
| --- | ---: | ---: |
| 单文档题目标来源覆盖 | 22/27 | 25/27 |
| 多文档题来源平均覆盖 | 88.89% | 100% |
| 混合题目标来源覆盖 | 13/13 | 13/13 |
| 所有测试回合 P95 | 3,531 ms | 3,823 ms |
| 7 次 SSE 可见首段延迟 P95 | 4,217 ms | 3,383 ms |

语义正确性、结论与证据的充分支持关系保留 **每组 49 道待人工**。逐词命中仅为诊断项。引用评测修正了脚本对字段的读取，使用按原始输出逐句匹配的数据库同轮引用快照恢复，原始采样保留。每组可以做确定性判定的 67 道题全部通过。每组财务销售工具成功 41 次，库存工具成功 15 次。普通员工的 6 道财务题触发 12 次拒绝调用。 [题集与 SQL 参考](retail-round2-evidence/retail-cases.json.gz) · [首阶段](retail-round2-evidence/live-smoke-verified.jsonl.gz) · [独立逐题与待审引用](retail-round2-evidence/live-test-verified.jsonl.gz) · [匿名人工审核](retail-human-review.md)

固定官方峰时费率作保守估计，预算上限 **2 美元 / 800 次**、每次最多生成 1,536 Token，请求带有更低上限时沿用该值。共记录 **584** 次代理上游调用，状态均 200、0 重试，**999,316** 输入 Token（其中缓存 828,800）和 **38,206** 输出 Token。峰时含缓存估算 **0.102 美元**，按全未缓存估算 **0.346 美元**。估算不等于账单。还有两条极短的官方别名探测，未计入该代理账本。模型账本的首个生成内容 P95 为 **931 ms**，与业务 SSE 可见首段不同，后者等待工具校验和服务端渲染。 [逐次上游账本](retail-round2-evidence/provider.jsonl.gz) · [最终 JAR 的直接模型和有界 SSE 线程池复验](retail-round2-evidence/release-post-smoke.json) · [官方模型与费率](https://api-docs.deepseek.com/quick_start/pricing/)

## 流程、复现和演示

~~~mermaid
flowchart LR
    W["工作台 / REST / SSE"] --> S["Spring Security + 租户/部门身份"]
    S --> A["ERP 服务 / 版本写入"]
    A --> M[("MySQL 快照与审计")]
    A --> R[("Redis 排行缓存")]
    S --> K["活动文档 ACL"]
    K --> V[("PgVector / 关键词索引")]
    S --> C["Spring AI 与受控工具"]
    C --> A
    C --> K
    C --> F["服务端业务数值 / 引用"]
    W --> O["Micrometer / 请求ID"]
    A --> O
~~~

完整关系和业务口径见 [首轮表设计](retail-upgrade.md)。在项目目录用 `start-retail.bat -Dataset full` 启动，也可传 `demo` 或 `test`。保留原工作台，只增加商品销售与排行两个查询入口。

1. 通过 `scripts/retail/requirements-round2.txt` 安装评测依赖。执行 `fetch_round2_models.py` 核对固定资产，运行 `eval_bank_round2.py --pg`。
2. 以专用端口启动向量和混合档，同时运行 `model_budget_gateway.py`。使用 `SPRING_AI_DEEPSEEK_BASE_URL=http://127.0.0.1:28087` 将两个实验实例连到预算代理，应用侧可使用占位凭据；代理读取项目本地授权配置。运行 `seed_knowledge.py` 后再运行 `eval_retail_round2.py --prepare`，分别用 `--authorized-live --stage smoke` 和 `--authorized-live --stage test` 记录成对结果。用 `--retrieval-only` 复验零售检索。评测脚本的默认应用端口是 28091 / 28092。
3. 用 `benchmark_cache_round2.py --jar target/spring-ai-rag-demo-0.0.1-SNAPSHOT.jar` 重跑缓存证据，配套 `verify_round2_sql.py`、`verify_round2_security.py`、`browser_round2.py`。实际回归和启动摘录在 [运行记录](retail-round2-evidence/run-summary.txt)。
4. 演示可依次登录财务和员工。用同一天范围查询商品销售，员工会收到权限拒绝，两个岗位都可检索共享库存制度。 [财务工作台截图](retail-round2-evidence/screenshots/workbench-finance.png) · [员工工作台截图](retail-round2-evidence/screenshots/workbench-employee.png)

## 选型与贡献

Spring AI 上游提供模型、向量、工具接口和演示底座。考察时可讲自己实现的真实数据导入、JDBC 事务与可重现 SQL、缓存策略降级与授权、知识库检索对照以及预算约束的真实评测。RAGFlow 偏文档解析、检索与上下文服务，Dify 偏工作流编排和模型应用平台。本项目把 ERP 查询、写操作与文档 ACL 放在同一 Java 服务，通过三个专用中间件部署，在业务权限层校验每次工具使用。外部方案只比较职责和架构。 [RAGFlow](https://github.com/infiniflow/ragflow) · [Dify](https://github.com/langgenius/dify)

[面试问题与两类简历成果建议](retail-round2-interview.md)
