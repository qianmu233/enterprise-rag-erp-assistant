# 数据导入与实验复现

## 数据与模型来源

| 数据或资产 | 使用范围 | 规模与来源 |
| --- | --- | --- |
| UCI Online Retail II | 零售 MySQL 原始交易与订单事实 | 英国零售商 2009–2011 年的历史发票明细，Chen (2012)，DOI `10.24432/C5CG6D`，CC BY 4.0。完整档 1,067,371 条可解析原始记录，34,335 条重复，1,033,036 条规范明细，53,628 张发票，5,304 个商品，5,942 个已识别客户。 |
| 项目生成的零售示例 | 零售库存、仓库、供应商、采购、账号与文档 | 基于原数据 SKU 构造业务关联。系统演示曾入库 11 份资料，其中 8 份固定为第二轮问答语料。 |
| Bank RAG Benchmark | 中文银行独立离线检索 | 固定提交 `228f44edf12daf51b84015fa30210fd842fa167c`，CC BY 4.0。100 份 PDF、265 页、2,618 个片段、450 题。银行语料在独立的离线流程中使用。 |
| Microsoft AdventureWorks | SQL Server 选型参考 | 阅读示例库及许可。零售 MySQL 快照未纳入该示例。 |
| MiniLM / BGE | MiniLM 用于在线零售，BGE 用于银行离线对照 | 固定 ONNX 版本和 SHA-256。模型与数据归档下载到本地。 |

[UCI 原始数据及署名](https://archive.ics.uci.edu/dataset/502/online+retail+ii) · [银行固定版本与许可](https://github.com/sjtu-suzhou-ai-zhiwei-tech/bank-rag-benchmark/tree/228f44edf12daf51b84015fa30210fd842fa167c) · [AdventureWorks](https://learn.microsoft.com/en-us/sql/samples/adventureworks-install-configure) · [项目制度](retail-policy/round2) · [实际 SQL 计数](retail-round2-evidence/dataset-audit.json) · [模型资产](../src/main/resources/models/embedding/MODEL.md)

## 首次启动和导入

```powershell
.\start-retail.bat -Dataset full
```

BAT 使用 `deploy/retail-compose.yml` 启动专用 MySQL、PostgreSQL 和 Redis，默认绑定本机端口 23306、25432、26379。UCI ZIP 下载到 `.local/datasets/online-retail-ii.zip`。导入使用已固定的归档 SHA-256、配置档和规则版本生成数据集 ID，成功提交后重复运行复用快照。原始层保留重复行和业务符号，规范层按完整业务字段去重，空客户保持为空，取消单据独立保留。演示档和测试档尽量保留抽样发票的全部明细，实际原始行数为 2,380 和 100,018。 [数据导入脚本](../scripts/retail/import_retail.py) · [导入及字段口径](retail-upgrade.md#数据来源与表结构)

在第二个终端执行以下验收。通过 BAT 安装的 Python 依赖可由 `PYTHONPATH` 加载。第二轮扩展包使用另外的依赖文件。

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) '.local/python'
python -m pip install --target .local/python -r scripts/retail/requirements.txt
python -m pip install --target .local/python -r scripts/retail/requirements-round2.txt
python scripts/retail/seed_knowledge.py
python scripts/retail/check_api.py
python scripts/retail/audit_data.py
python scripts/retail/eval_erp.py
python scripts/retail/verify_round2_security.py
```

在下文 `--prepare` 入库第二轮语料后，执行 `python scripts/retail/browser_round2.py --output .local/round2/screenshots`。脚本用本机 Edge，也可通过 `--browser` 指定 Chromium。准备语料无须调用真实模型。

## 分组实验

```powershell
New-Item -ItemType Directory -Force .local/retail-repro | Out-Null
python scripts/retail/benchmark_sql.py --output .local/retail-repro/sql-first.json
python scripts/retail/verify_round2_sql.py --output .local/retail-repro/sql.json
python scripts/retail/benchmark_cache_round2.py --jar target/spring-ai-rag-demo-0.0.1-SNAPSHOT.jar --output .local/retail-repro/cache.jsonl
python scripts/retail/fetch_round2_models.py
python scripts/retail/eval_bank_round2.py --pg --output .local/retail-repro/bank.json
```

缓存脚本在专用应用进程上预热，各轮使用独立命名空间。先停止其他压测再采样。需要复现 Redis 停机证据时，`verify_round2_redis_outage.py` 只作用于零售专用 Redis 容器，运行期间暂停该项目其他回归。银行文件由评测脚本按固定提交下载，服务器向量对照使用独立临时表。 [首轮口径](retail-validation.md) · [第二轮口径](retail-round2.md) · [指标核对表](retail-publication-checklist.md#指标口径核对)

零售检索和真实模型实验使用两个额外终端。先正常构建全量档，再用现有 JAR 分别启动两种策略。在每个策略终端设置其端口与检索开关。

```powershell
# Vector terminal
$env:RETAIL_HTTP_PORT = '28091'
$env:RETAIL_HYBRID_SEARCH = 'false'
$env:SPRING_AI_DEEPSEEK_BASE_URL = 'http://127.0.0.1:28087'
$env:DEEPSEEK_API_KEY = 'local-proxy-placeholder'
.\start-retail.bat -Dataset full -SkipInfra -SkipBuild
```

```powershell
# Hybrid terminal
$env:RETAIL_HTTP_PORT = '28092'
$env:RETAIL_HYBRID_SEARCH = 'true'
$env:SPRING_AI_DEEPSEEK_BASE_URL = 'http://127.0.0.1:28087'
$env:DEEPSEEK_API_KEY = 'local-proxy-placeholder'
.\start-retail.bat -Dataset full -SkipInfra -SkipBuild
```

在控制终端运行准备与离线检索。如果只复现检索，不启动预算代理。若需要付费复现，在不同终端启动代理，代理读取项目本地的授权密钥。以下两轮命令需显式授权标志。使用官方返回的模型名和账本核对当次版本、Token 与费用估算。重跑会产生新的模型输出。

```powershell
python scripts/retail/eval_retail_round2.py --prepare --plan .local/retail-repro/cases.json
python scripts/retail/eval_retail_round2.py --stage test --retrieval-only --plan .local/retail-repro/cases.json --output .local/retail-repro/retail-retrieval.jsonl
# Budget gateway terminal, used only for a live run
python scripts/retail/model_budget_gateway.py --max-usd 2 --max-calls 800 --output .local/retail-repro/provider.jsonl
# Evaluation terminal
python scripts/retail/eval_retail_round2.py --stage smoke --authorized-live --plan .local/retail-repro/cases.json --output .local/retail-repro/live-smoke.jsonl
python scripts/retail/eval_retail_round2.py --stage test --authorized-live --plan .local/retail-repro/cases.json --output .local/retail-repro/live-test.jsonl
python scripts/retail/summarize_round2.py --dir .local/retail-repro
```

[首次实测模型与账本](retail-round2.md#deepseek-真实模型与质量评测) · [独立人工审核](retail-human-review.md)
