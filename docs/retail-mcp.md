# 零售 ERP MCP 接入与验收

## 改造前后

改造基线是 `381945d`。原系统的浏览器和 API 走 Spring MVC，对话走 Spring AI ChatClient，ERP 工具经过 `RetailTool` 到 `RetailService`。现有零售代码没有 MCP 客户端或服务端依赖。项目目标 Java 17，Spring Boot 4.0.7、Spring AI 2.0.0。新增 Starter 由现有 Spring AI BOM 管理，实际执行的 MCP Java SDK 为 2.0.0。

```mermaid
flowchart LR
    Browser["原有工作台 / REST"] --> Security["Spring Security / TenantFilter"]
    Security --> Chat["ChatClient / RAG / SSE"]
    Security --> REST["RetailController"]
    Chat --> FC["RetailTool / Function Calling"]
    FC --> Domain["RetailService / RetailAccess"]
    REST --> Domain
    Client["新增 Python Agent 或 MCP Client"] --> Boundary["本机 MCP 入口 / Spring Security / TenantFilter"]
    Boundary --> SDK["官方 Streamable HTTP / MCP SDK"]
    SDK --> Adapters["四个只读适配器"]
    Adapters --> Domain
    Domain --> DB[("MySQL")]
    Domain --> Cache[("Redis 销售排行")]
    Adapters --> Audit[("retail_audit")]
```

对 `agent-security-gateway` 做了只读参考，沿用显式工具注册、服务端身份映射、审计字段白名单的思路。该项目的 Spring AI 1.1.2、写入审批和实验安全网关保留在其自身目录。零售项目采用现有账户和数据库事务。以本地 2.0.0 Starter 的 `McpServerStreamableHttpProperties` 和运行结果确认端点配置键是 `spring.ai.mcp.server.streamable-http.mcp-endpoint`。 [Spring AI 2.0 MCP 文档](https://docs.spring.io/spring-ai/reference/2.0/api/mcp/mcp-stateless-server-boot-starter-docs.html) · [MCP Streamable HTTP 规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [官方 Python SDK](https://github.com/modelcontextprotocol/python-sdk)

## 工具契约

日期一律用 `YYYY-MM-DD`，包含起始日、不包含结束日，允许 1900–2200 年。工具声明 `readOnlyHint` 和 `additionalProperties=false`。成功返回 `structuredContent.requestId` 和 `data`，同样的 JSON 也作为文本内容供兼容客户端读取。适配层拒绝返回 `isError=true`，包含错误码和 Request ID。SDK 自身拒绝的工具请求以同一 HTTP 响应的 `X-Request-ID` 关联审计。

| 工具 | 参数 | 权限与数据 |
| --- | --- | --- |
| `query_sales` | `from`、`until`，最长 750 天 | 财务或管理员。GBP 净销售额 `netSales`、带符号净销量 `netUnits`、去重发票 `invoices`，含日期和币种。 |
| `query_inventory` | `warehouse` 为 1–3 的整数，`sku` 为 1–32 字符且精确匹配 | 仓库人员只能读分配范围，管理员可读所有仓。含仿真来源 `source` 和 `rows`，行字段为 `sku`、`warehouse_id`、`on_hand`、`reorder_point` 和 `version`。空结果返回空数组。 |
| `query_sales_rank` | `from`、`until`，最长 31 天；`limit` 选填 1–10，默认 10 | 财务或管理员。按净额降序与 SKU 升序排序，含 `rows[*].sku/units/netGbp/invoices` 和币种。复用既有 Top 10 缓存，Top N 从同一结果截取。 |
| `query_orders` | `from`、`until`，最长 31 天；`limit` 选填 1–25，默认 10；`cursorDate` 和 `cursorId` 同时传入 | 财务或管理员。返回 `orders[*].id/invoice/date/country/cancelled` 和下一页 `next.date`、`next.id`。末页 `next` 为空。 |

销售与发票来自 UCI Online Retail II 公开历史交易。仓储数量用于仿真。既有 REST 返回日序列等更丰富的数据，MCP 销售总额接口只返回本工具说明中的字段。模型不直接连接数据库。 [数据来源与导入](retail-reproduce.md)

```json
{
  "data": {
    "from": "2011-10-01",
    "until": "2011-10-04",
    "currency": "GBP",
    "netSales": 75602.51,
    "netUnits": 32936,
    "invoices": 127
  },
  "requestId": "b1861f1e-344d-47d0-a6c5-19e0f538ec18"
}
```

同一全量档的 Python SDK 实测中，一号仓的 `85123A` 返回 71 件仿真库存，补货阈值为 20。2011-10-01 到 2011-10-09 的销售排行首位是 `23284`，净额 5,046.24 GBP。订单接口用首组返回的 `next` 拉取下一组，与独立 SQL 的前 6 张发票逐行一致。 [实际 Schema 和输出](retail-mcp-evidence/direct-examples.json) · [MCP 验收明细](retail-mcp-evidence/acceptance.json)

## 启动及演示

在项目根目录执行。原有 `start-retail.bat` 照常启动工作台，默认关闭 MCP。独立入口默认端口 28088，可通过 `RETAIL_HTTP_PORT` 覆盖。首次运行安装项目本地 Python 虚拟环境的 MCP SDK，调用原 BAT 启动中间件和零售应用，并检查容器健康、初始化、工具发现及财务读数。首次导入等待时间较长，可调整 `-TimeoutSeconds`。若同一目录已运行已构建的 JAR，Windows 下可用 `-SkipBuild` 复用已包含 MCP 的 JAR。应用日志在 `.local/mcp/server.stdout.log` 和 `.local/mcp/server.stderr.log`。

```powershell
.\start-retail-mcp.bat -Dataset full
.\start-retail-mcp.bat -Check
$p = '.\.local\mcp\venv\Scripts\python.exe'
& $p scripts/retail/mcp_client.py list
& $p scripts/retail/mcp_client.py call query_sales from=2011-10-01 until=2011-10-04
& $p scripts/retail/mcp_client.py --role warehouse call query_inventory warehouse=1 sku=85123A
& $p scripts/retail/mcp_client.py call query_sales_rank from=2011-10-01 until=2011-10-09 limit=3
& $p scripts/retail/mcp_client.py call query_orders from=2011-10-01 until=2011-10-04 limit=3
```

客户端默认从 `.local/retail.env` 读取选定的角色账户。自建账户可在进程同时配置 `ERP_MCP_USERNAME` 与 `ERP_MCP_PASSWORD`。可用 `--url` 或 `ERP_MCP_URL` 指定本机 URL。也可以在原 BAT 启动前设置 `RETAIL_MCP_ENABLED=true`。本地启动配置或 API Key 都留在 Git 忽略目录。

真实 Agent 需要项目本地授权的 DeepSeek 密钥。它把 `tools/list` 的名称和 Schema 提供给模型，实际用 MCP 调用模型选择的工具，再把工具结构化结果提供给模型生成答案。每次最多三轮模型和三次工具调用，使用 DeepSeek Flash 非思考模式。用公开或仿真数据做演示。

```powershell
& $p scripts/retail/mcp_client.py agent --live-model '请查询 2011-10-01 到 2011-10-04（不含结束日）的净销售额、净销量和发票张数。'
```

## 安全实现与适用范围

- 服务默认关闭。零售监听回环地址。MCP 路径验证套接字对端和 Host，拒绝携带浏览器 Origin 的请求。原浏览器 API 的自定义头规则保持原样。MCP 客户端使用 HTTP Basic 并在每个请求重新认证，普通工作台和 MCP 同时可用。
- `TenantFilter` 只从认证主体与数据库账号写入租户及用户上下文。调用方给出的角色、租户和用户字段不进入业务授权，工具继续使用 `RetailAccess` 检查角色和仓库。
- 8 KiB 请求体上限同时覆盖有长度和分块请求，Starter 负责 JSON-RPC、Schema 校验和工具查找。Java 适配另外校验真实日期、半开范围、精确 SKU 和成对订单游标。前端、模型工具、MCP 复用 ERP 业务查询、同一 SQL 和缓存。
- `retail_audit` 记录固定工具名、状态、服务端 Request ID、耗时和分类原因。适配回调之前的 SDK 拒绝也纳入审计，未知名称统一记录为 `unregistered`。应用不保存调用参数、凭据或模型全文到 MCP 审计。回调成功时审计写入失败会阻止返回业务数据。
- 本版面向本机演示。若将来开放给跨主机客户端，需要单独设计 TLS、MCP HTTP 授权、访问配额和审计保留策略。当前同步只读工具无需服务端推送，GET 流返回 405。无会话型 MCP 写权限。

## 2026-12-09 实测

Windows、本机 JDK 25.0.4.1（源码编译目标 17）、Maven 3.9.1、Python 3.12.3、MCP Python SDK 1.30.0。零售专用容器为 MySQL 8.0.46、PostgreSQL 16.15 + PgVector、Redis 7.4.11。全量档保留 1,067,371 条原始交易和 1,033,036 条规范明细。

| 验收范围 | 通过 / 失败 | 证据 |
| --- | ---: | --- |
| 改造前 Java 基线 | 427 / 0 | 基线日志 |
| 改造后 Java 回归 | 434 / 0 | 含 7 项 MCP 单元测试 |
| 原 Python 回归 | 19 / 0 | 离线检索及人工评测准备 |
| 官方 Python SDK、HTTP 边界、权限、SQL、审计、Redis | 56 / 0 | 24 条审计记录逐项核对，四个工具与现有 REST 和 MySQL 结果一致 |
| 原有零售 API | 21 / 0 | [MCP 已启用实例的 API 验收](retail-mcp-evidence/rest-regression.json) |
| 原有浏览器财务与员工流程 | 2 / 0 | [同一实例的业务权限和引用](retail-mcp-evidence/browser.json) |
| 原有 Java 真实问答与流式输出 | 4 / 0 | 知识、ERP、混合 3 题和 1 道 SSE，观察到 `delta → chart → done` |
| 独立 Python Agent 真实模型 | 1 / 0 | DeepSeek Flash 选中 `query_sales`，2 次模型请求、1 次 MCP 工具调用 |

Python Agent 最终答案为 75,602.51 GBP、32,936 件、127 张发票，与独立 SQL 校验一致。本次 Agent 记录 2,346 个输入 Token 和 154 个输出 Token。向模型提供结构化工具结果的 Agent 验证与直接 SDK 读工具的联调独立记录。验收过程中实际停止并恢复了零售专用 Redis，停机期间同一排行 10 行相等，降级计数递增。 [SDK 验收](retail-mcp-evidence/acceptance.json) · [真实 Python Agent](retail-mcp-evidence/live-agent.json) · [原有真实问答和 SSE](retail-mcp-evidence/java-model-sse.json)

初次联调发现当前 Starter 的端点键与文档属性表有偏差，修正后客户端完成握手。Windows 下使用虚拟环境加载 SDK 的运行依赖。Schema 拒绝在官方 SDK 层发生，补齐了未进入适配回调时的审计，最终复跑为零失败。留空开关后，原 BAT 的工作台仍返回 HTTP 200，MCP 路径返回 404。业务数据证据保留在仓库，过程日志在本项目 `.local/mcp/`。

```powershell
mvn -o -B test
python -m unittest discover -s scripts/tests
.\start-retail-mcp.bat -Dataset full
# 在另一个终端启动普通实例，MCP 保持默认关闭
.\start-retail.bat -Dataset full -SkipBuild
$p = '.\.local\mcp\venv\Scripts\python.exe'
& $p -m pip install -r scripts/retail/requirements.txt
& $p scripts/retail/verify_mcp.py --disabled-port 28080 --redis-outage
$env:PYTHONPATH = (Resolve-Path .local/python).Path
python scripts/retail/check_api.py --port 28088 --output .local/mcp/rest-regression.json
python scripts/retail/browser_round2.py --port 28088 --output .local/mcp/browser
python scripts/retail/eval_model.py --port 28088 --live-model --max-cases 3 --stream --output .local/mcp/java-model-sse.json
```

`--redis-outage` 测试会停启专用容器，运行期间暂停该实例的其他缓存测试。省略此参数可复验其他检查。原浏览器检查依赖已有的财务和共享库存制度，干净数据卷先按复现指南入库，并安装浏览器检查依赖。 [零售复现指南](retail-reproduce.md)

## 简历描述

为 Spring AI 零售 ERP 接入标准 MCP Streamable HTTP，复用原 Java 角色及仓库授权、MySQL 查询与 Redis 排行缓存，开放 4 个只读工具。在 106.7 万条历史交易快照上完成 56 项端到端校验，并验证 DeepSeek Agent 可从自然语言选择 MCP 工具，金额、销量和发票数均与 SQL 一致。

## 改动文件

| 范围 | 文件 |
| --- | --- |
| 依赖与开关 | `pom.xml`、`application.yml`、`application-retail.yml` |
| MCP 业务适配 | `RetailMcpTools.java`、`RetailMcpBoundary.java`、`RetailSecurity.java`、`RetailAccess.java` |
| 外部客户端 | `scripts/retail/mcp_client.py`、`requirements-mcp.txt`、`retail_settings.py`、`check_api.py` |
| 启动与验证 | `start-retail-mcp.bat`、`deploy/start-retail-mcp.ps1`、`RetailMcpTest.java`、`scripts/retail/verify_mcp.py` |
| 说明 | `README.md`、`README_EN.md`、本页与实测证据 |

## 现场追问

1. **MCP 和 Function Calling 有什么不同？** Function Calling 是模型选择并返回函数参数的方式。MCP 定义外部客户端怎样发现工具、调用以及接收结果。Python Agent 先从 MCP 获得 Schema，再通过 DeepSeek Function Calling 选择，最终仍经 MCP 执行。
2. **为什么选无状态 Streamable HTTP？** 四个查询都在单个请求内结束。已有项目是 WebMVC，无需维护 MCP 会话或长连接。模型对话的 SSE 继续使用原链路。
3. **模型传 `role=ADMIN` 会怎样？** Schema 拒绝额外字段，适配层也复核白名单。每次认证由 Spring Security 完成，服务从数据库读取当前角色。
4. **员工可否用已经缓存的财务结果？** `productSales` 先检查授权，再构造角色、部门、数据集和日期范围的缓存键。拒绝分支不查缓存。
5. **Redis 停机时如何保持业务口径？** 既有 Cache Aside 回落到同一个 MySQL 查询。本轮停启的是零售专用 Redis 容器，用固定范围核对排行相等。
6. **审计怎么区分无效输入和越权？** SDK 拒绝通过请求 ID 补记，适配器对语义参数和业务拒绝使用固定码。日志不回显外来名称和参数。
7. **如何证明模型选了工具？** 独立保存模型实际给出的工具名和参数、MCP 返回及模型最终回答。预算限定的运行与 SDK 直调输出分别标记。
8. **为什么对排行和订单只允许 31 天？** MCP 是面向外部助手的受限入口，固定窗口限制每次范围扫描。排行复用既有 Top 10，订单双游标复用已有索引和顺序。
