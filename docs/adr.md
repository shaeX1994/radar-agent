# Architecture Decision Records (ADR)

本文档记录 `radar-agent` 架构演进中的 5 项核心技术取舍，说明**为什么这样做、放弃了什么替代方案、以及这套方案的适用边界**。

---

## ADR-001：LangGraph 薄编排层 + 纯 Python 零耦合核心层

- **状态**：已采纳（`src/radar_agent/graph/` vs `src/radar_agent/core/`）
- **背景**：内容生产 Agent 不是简单一问一答，包含条件分支（`NO_GO` 停机）、有环自纠（Reflection 最多 N 轮）、长任务断点续跑与人工审批挂起恢复（HITL）。
- **候选方案**：
  1. **纯手写状态机**：可控但需要自己维护持久化快照、并发锁与挂起恢复协议。
  2. **LangChain + LangGraph 全家桶**：开发快，但黑盒抽象遮蔽了 Prompt 组装、HTTP 重试、宽容 JSON 解析和精确 Token 计费。
  3. **LangGraph 薄编排 + 纯 Python 核心（选定）**：`graph/` 仅承担 `StateGraph` 路由、`AsyncSqliteSaver` 断点续跑和原生 `interrupt()`；所有 LLM 调用、模型路由、防幻觉护栏、RAG 检索和 Trace/Cost 账本全部保持纯 Python、零框架依赖。
- **收益与代价**：
  - 收益：既获得了工业界标准状态机能力，又能毫秒级离线单测核心逻辑，且随时可替换底层编排框架。
  - 代价：需要自行维护极简的 `AsyncLLMClient`（约 260 行）与 `TraceLedger`（约 140 行）。

---

## ADR-002：证据包隔离（`evidence.md`）+ 两层防幻觉校验

- **状态**：已采纳（`src/radar_agent/core/guardrails.py` + `src/radar_agent/tools/fact_check.py`）
- **背景**：纯靠 Prompt 约束“不要编造数字”在长文写作中失效率极高；而全靠大模型做 Fact-Check 既昂贵又存在漏检风险。
- **决策**：
  1. **输入隔离**：`write_node` 禁止联网，只能读取 `evidence_node` 产出的 `evidence.md`；证据不足（<80 字）直接走 `NO_GO` 零消耗停机。
  2. **Layer 1 确定性机检（零成本毫秒级）**：正则提取正文与 `evidence.md` 的量化数字差集（排除日期与标题序号），任何未在证据包中出现的数字直接拦截并打回 `revise_node`。
  3. **Layer 2 语义事实核验（Fail-Closed）**：仅在 Layer 1 通过后才调用强模型核对结论边界与实验条件；若核验模型返回畸形 JSON，采用 **Fail-Closed** 直接判不通过，绝不静默放行。
- **实测效果**：L2 评测中虚构数字拦截率 **100%**，Reflection 自纠修复率 **100%**，持续幻觉 Failsafe 停机率 **100%**。

---

## ADR-003：长文写作使用 YAML Front Matter 替代 JSON 包装

- **状态**：已采纳（`src/radar_agent/core/json_utils.py`）
- **背景**：生产中要求 LLM 输出 `{"summary": "...", "article": "# 标题\n..."}` 时，长文 Markdown 内的英文双引号、代码块反斜杠与真实换行极易触发 `JSONDecodeError`，导致昂贵的强模型长文生成报废。
- **决策**：
  - 仅在短结构化输出（选题、标题候选、Fact-Check 报告）使用 JSON + `parse_json_loose()` 宽容解析（剥离围栏、平衡括号扫描、转义裸换行、清洗尾逗号）。
  - 所有长文生成（`write_node` / `revise_node`）一律采用 **YAML Front Matter（放 `summary`）+ 裸 Markdown 正文**，由 `parse_frontmatter_markdown()` 解析。
- **收益**：彻底消除长文 JSON 转义崩溃，且 Prompt 无需浪费 Token 强调转义规则。

---

## ADR-004：零外部向量库的 SQLite Hybrid RAG + 离线优雅降级

- **状态**：已采纳（`src/radar_agent/rag/indexer.py` + `src/radar_agent/rag/retriever.py`）
- **背景**：知识库规模在数百至数千篇高质量工程实践卡之间，引入独立向量数据库（Milvus / Qdrant）会显著增加运维与 CI 复现成本。
- **决策**：
  - 单文件 SQLite 同时承载 `kb_docs`（元数据 + `array('f')` 向量 BLOB）与 `kb_fts`（FTS5 全文索引）。
  - 检索采用 **BM25 + Dense Vector RRF（K=60）融合** + **带 Floor 的时间衰减**（`evergreen` 最低保留 0.90，防止经典架构文档被时间淹没）+ **Actionability 门禁**（拦截低可执行度与纯发布公告噪声）。
  - 当 Embedding API 超时或离线时，自动无缝降级为纯词法模式（中英 2-gram + 双语技术同义词桥接）。
- **实测效果**：纯离线词法降级模式下，10 条黄金集 Top-K 命中率经 BM25 调优从 **70% 提升至 90%**，P50 = **5.87 ms**，P95 = **18.80 ms**，噪声泄漏 **0%**。

---

## ADR-005：Fast/Strong 快慢模型路由与 `trace.jsonl` 成本账本

- **状态**：已采纳（`configs/models.yaml` + `src/radar_agent/core/tracer.py`）
- **背景**：把所有节点全交给高价强模型既拖慢延迟又推高单篇成本；而没有统一账本时无法回答“哪一步最贵最慢”。
- **决策**：
  - 在 `configs/models.yaml` 显式分层：`fast` 层（DeepSeek Chat / Gemini Flash）负责选题、列表重排与标题优化；`strong` 层（Gemini Pro）仅负责受控写作、Reflection 精修与语义事实核验。
  - 每次 LLM 调用与节点结束自动落盘 `runs/<thread_id>/trace.jsonl`，并在落盘前经 `redact_secrets()` 强制脱敏。
- **实测效果**：L2 评测 Daily 模式下，快慢路由相对全强基线单篇降本 **29.91%**。
