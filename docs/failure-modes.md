# 生产故障模式与兜底矩阵（Failure Modes & Mitigations）

> 生产级 Agent 的核心标准不是“顺风局能跑通 Demo”，而是“逆风局知道哪里会崩、崩了怎么确定性兜底”。  
> 本文档列出 `radar-agent` 覆盖的 10 类真实生产故障、代码锚点与自动化回归验证。

| # | 故障模式 | 触发场景 | 代码防线（模块锚点） | 确定性兜底动作 | 自动化测试覆盖 |
|---|---|---|---|---|---|
| 1 | **LLM 429 限流 / 5xx / 网络超时** | 外部 API 突发抖动或限流 | `core/llm.py` (`_post_with_retry`) | 指数退避 + 随机抖动重试（最多 4 次）；记录 `event_type="error"` 到 `trace.jsonl` | `test_core.py` |
| 2 | **LLM 输出 JSON 畸形/带废话/裸换行** | 模型在 JSON 外包说明语、未转义换行或尾逗号 | `core/json_utils.py` (`parse_json_loose`) | 自动剥离围栏、扫描首对平衡括号、转义字符串内裸换行与控制字符、清除尾逗号 | `test_core.py` |
| 3 | **长文 Markdown 导致 JSON 解析崩溃** | 英文双引号/代码块反斜杠破坏 JSON 结构 | `core/json_utils.py` (`parse_frontmatter_markdown`) | 写作与精修强制改用 YAML Front Matter + 裸 Markdown 协议 | `test_core.py` |
| 4 | **写作凭空虚构数字（数值幻觉）** | 模型用训练语料记忆脑补 `99.4%` 等未核实数据 | `core/guardrails.py` (`check_numeric_grounding`) | 零成本提取正文与 `evidence.md` 数字差集 → 拦截并注入精确报错进入 `revise_node` | `test_guardrails.py`, `test_workflow.py` |
| 5 | **持续幻觉或双环嵌套导致写稿失控** | 模型连续多轮不修正，或表达环与证据补全环嵌套组合爆炸 | `graph/workflow.py` (`route_after_review`) + `failsafe_node` | 三重有界熔断：`max_retries=2`、`max_evidence_retries=1`、**全局写稿总次数硬熔断 `max_write_attempts=4`**，任一触发立即进 `failsafe_node` 停机 | `test_workflow.py`, `e2e_cases.json (E05/E08)` |
| 6 | **审阅发现上游证据链残缺（Evidence Gap）** | 写作忠实但原证据包缺关键边界或对比数据 | `tools/fact_check.py` + `graph/nodes.py` (`evidence_node`) | `FactChecker` 标 `failure_type="evidence_gap"` 并输出缺失查询词 → 回流 `evidence_node` 二次检索补全 `evidence.md` 后重写 | `test_workflow.py`, `e2e_cases.json (E07)` |
| 6 | **外部证据不足或网页抓取失败** | 源页面 404/反爬或仅抓到几十字导航栏 | `graph/nodes.py` (`evidence_node`) + `tools/web_fetch.py` | 正文 < 80 字触发 `NO_GO` 提前退出，**0 次 LLM 调用、\$0 成本消耗** | `test_workflow.py`, `e2e_cases.json (E04)` |
| 7 | **Fact-Check 节点返回非法格式** | 核验模型偶发输出非 JSON 文本 | `tools/fact_check.py` (`FactChecker.check`) | **Fail-Closed**：捕获解析异常直接返回 `passed=False, confidence=0.0`，防止漏放幻觉 | `test_tools.py` |
| 8 | **Embedding / Rerank API 故障或断网** | 向量接口超时或无外网环境 | `rag/retriever.py` (`HybridKBRetriever.search`) | 自动降级为离线 SQLite FTS5 + 双语同义词纯词法检索（实测 90% Hit@K，P95 < 20ms） | `test_rag.py` |
| 9 | **审批等待期间进程重启/断电** | 飞书 HITL 审批耗时数小时，进程已退出 | `graph/workflow.py` (`open_checkpointer`) | `AsyncSqliteSaver` 持久化图状态；恢复时凭 `thread_id` 从断点继续，**零重复 LLM 消耗** | `test_workflow.py` |
| 10 | **异常栈或 Trace 日志泄漏 API Key** | HTTP 错误体或 URL query 中携带 `key=` / `Bearer ` | `core/tracer.py` (`redact_secrets`) | 所有日志、异常信息与 `trace.jsonl` 落盘前强制掩码敏感密钥 | `test_core.py` |
