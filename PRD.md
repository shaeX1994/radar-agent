# `radar-agent` 项目开发 PRD（Product & Engineering Requirements Document）

> **版本**：v1.0  
> **创建日期**：2026-12-27  
> **目标目录**：`radar-agent/`（本仓库内独立工程目录，零侵入现有 `.ps1` 生产脚本，未来可一键独立拆分发布到 GitHub）  
> **核心定位**：面向生产级的 AI 工程实践追踪与内容生产智能体平台（遵循生产级 Agent 工程标准：稳定、可控、可观测、可评测、可运维）。

---

## 1. 背景与目标

### 1.1 为什么做这次重构升级
现有根目录 `ai-practice-radar` 已经验证了完整的真实业务闭环（多源采集 → 证据核验 → RAG 检索 → 写作与润色 → 机检与事实核验 → 飞书 HITL 审批 → 飞书文档与公众号草稿发布），并沉淀了大量真实踩坑经验与高质量 Skill / Prompt 资产。

但从**生产级 Agent 工程标准**审视，存在四项核心差距：
1. **工程底座分散**：编排层以 PowerShell（`.ps1`）为主，缺少标准 Python 异步工程结构（`pyproject.toml`、`asyncio`、`httpx`、Pydantic 强类型契约、容器化与 CI）。
2. **缺少标准化有环状态机**：现有编排偏硬编码 DAG，Reflection（失败反思重写）、Checkpointer 断点续跑与 HITL（人工审批挂起/恢复）散落在脚本与临时 JSON 中，未抽象为标准 Agent Runtime。
3. **缺少全链路可观测性与成本账本**：缺乏统一的 `trace_id`、分阶段耗时（P50/P95）、Token 消耗与单次运行成本（USD/CNY）审计，无法量化模型路由降本效果。
4. **评测与展示面不完整**：现有评测仅覆盖知识库检索（`kb-eval.ps1`），缺少端到端事实忠实度、幻觉拦截率、自纠修复率与成本基线的系统化评测报告。

### 1.2 核心建设目标
在 `radar-agent/` 内打造一个**架构清晰、可离线复现、带完整评测与观测数据**的生产级 Agent 工程：
- **架构原则**：**LangGraph 薄编排层 + 纯 Python 零框架耦合核心层**（不用 LangChain 黑盒全家桶，保持对 Prompt、重试、JSON 容错、Token 计费的 100% 掌控）。
- **资产复用原则**：直接迁移并标准化复用原项目已验证的 `skills/`、`config/prompts/`、`kb_search.py` 混合检索算法与 `guardrails` 防幻觉规则。
- **生产交付标准**：提供一键离线 Demo、完整单元测试与评测套件、量化对比报告、架构决策记录（ADR）与线上故障兜底设计。

---

## 2. 系统架构设计

### 2.1 分层架构图

```mermaid
flowchart TB
    subgraph Entry["入口层 (CLI / FastAPI / Scheduler)"]
        CLI["CLI: radar-agent run --kind url|topic|daily|article"]
        HITL_CB["审批恢复: radar-agent resume --thread-id ..."]
    end

    subgraph Orchestration["薄编排层 (LangGraph StateGraph)"]
        direction LR
        EV["evidence_node<br/>证据采集与回流补全"] --> TP["topic_node<br/>选题去重与定角"]
        TP --> WR["write_node<br/>受控写作与润色"]
        WR --> RV["review_node<br/>机检护栏 + Fact-Check 根因分类"]
        RV -->|"writing_issue & retry < max"| FIX["revise_node<br/>表达反思精修"]
        FIX --> RV
        RV -->|"evidence_gap & ev_retry < max"| EV
        RV -->|"通过"| TI["title_node<br/>标题优化 Skill"]
        RV -->|"超环上限 / 全局写稿熔断"| FS["failsafe_node<br/>有界熔断停机"]
        TI --> AP["approval_node<br/>HITL interrupt()"]
        AP -->|"approve / edit_title"| PB["publish_node<br/>飞书 + 公众号草稿"]
        AP -->|"reject"| END_R["安全归档退出"]
    end

    subgraph Core["纯 Python 核心层 (框架无关)"]
        LLM["AsyncLLMClient<br/>模型路由 / 指数退避 / 脱敏 / 宽容JSON"]
        RAG["HybridRAG Engine<br/>FTS5 + Embedding + RRF + 时间衰减 + Rerank"]
        GUARD["Guardrail Engine<br/>数字防幻觉 / 禁用格式 / 段长 / 完整性"]
        TRACE["Tracer & Cost Ledger<br/>trace.jsonl / Token / Cost / Latency"]
        SKILL["Skill & Prompt Loader<br/>skills/ + configs/prompts/"]
    end

    subgraph Storage["持久化与外部工具"]
        CKPT[("SQLite Checkpointer<br/>断点续跑 & HITL 状态")]
        KBDB[("SQLite KB Index<br/>知识库向量与全文索引")]
        EXT["外部适配: Web Fetch / Feishu / WeChat Draft"]
    end

    Entry --> Orchestration
    Orchestration --> Core
    Orchestration --> CKPT
    RAG --> KBDB
    Core --> EXT
```

### 2.2 关键技术选型与边界（ADR 摘要）

| 维度 | 选型方案 | 取舍理由 |
|---|---|---|
| **编排框架** | **LangGraph (`StateGraph` + `SqliteSaver` + `interrupt`)** | 精准解决 4 个状态机痛点：有环自纠（Reflection）、断点续跑、HITL 人工审批挂起/恢复、强类型 State 流转。 |
| **LLM 调用层** | **自研纯 Python 异步客户端（`httpx.AsyncClient` + Pydantic）** | 拒绝 LangChain 黑盒封装：便于精准控制 DeepSeek / Gemini 多模型路由、自定义 JSON 宽容解析、密钥脱敏与逐次 Token/Cost 精确记账。 |
| **RAG 检索层** | **SQLite FTS5 + Embedding + RRF + 时间衰减（带 Floor）+ Listwise Rerank** | 零外部向量库运维成本；支持跨语种同义词桥接与离线纯词法降级，保证无网/API 故障时仍可用。 |
| **输出协议** | **YAML Front Matter + Markdown 正文（替代大段 JSON）** | 解决长文本 Markdown 在 JSON 中频繁因双引号/换行符转义失败的生产级痛点。 |
| **防幻觉机制** | **证据包隔离（`evidence.md`）+ 确定性数字正则校验 + LLM Fact-Check** | 写作节点禁止联网、只能读取证据包；成稿出现证据包外的新数字直接触发确定性拦截或回滚。 |

---

## 3. 目录结构规划（`radar-agent/`）

```text
radar-agent/
├── PRD.md                          # 本文档：产品与工程需求文档
├── README.md                       # 项目总览（架构图 + 评测看板 + 一键离线 Demo）
├── pyproject.toml                  # Python 3.12+ 依赖管理、pytest/ruff/mypy 配置
├── .env.example                    # 环境变量模板（含模型路由与价格表配置）
├── Dockerfile                      # 一键容器化运行
├── configs/                        # 从根目录迁移的配置与提示词（单一事实源）
│   ├── prompts/                    # 写作/审阅/事实核验/证据整理/知识卡等 Prompt
│   ├── models.yaml                 # 模型路由与 Token 单价配置（Fast / Strong / Embed）
│   ├── rotation.json               # 每日内容方向轮换与证据门槛
│   ├── sources.json                # 官方一手信息源清单
│   └── wechat-style.json           # 公众号经典蓝样式令牌与文末 CTA
├── skills/                         # 从根目录迁移的可复用 Skills
│   ├── wechat-title-writer/        # 公众号标题优化规则 Skill
│   └── gzh-design/                 # 公众号经典蓝排版组件与校验 Skill
├── src/radar_agent/
│   ├── __init__.py
│   ├── cli.py                      # 统一 CLI 入口（run / resume / eval / trace-report）
│   ├── config.py                   # Pydantic Settings 配置加载
│   ├── core/                       # 【框架无关核心层】
│   │   ├── llm.py                  # 异步 LLM Client（DeepSeek + Gemini + Mock）、重试、路由
│   │   ├── json_utils.py           # 宽容 JSON 解析、YAML front matter 解析
│   │   ├── tracer.py               # 全链路 Trace 与 Cost Ledger（输出 trace.jsonl）
│   │   ├── guardrails.py           # 成稿确定性机检（数字防幻觉/段长/禁用元素/加粗配对）
│   │   └── skills.py               # Skill 与 Prompt 加载器
│   ├── rag/                        # 【混合检索层】
│   │   ├── indexer.py              # 知识卡切块、FTS5 + Embedding 索引构建
│   │   └── retriever.py            # RRF 融合 + 时间衰减 + Listwise Rerank + 离线降级
│   ├── tools/                      # 【Pydantic 强校验工具层】
│   │   ├── web_fetch.py            # 异步网页抓取与 HTML→Markdown 清洗
│   │   ├── fact_check.py           # 证据对照事实体检工具
│   │   ├── renderer.py             # 公众号 HTML 渲染与宽表转图适配
│   │   └── publishers.py           # 飞书文档/卡片 + 微信草稿箱适配（支持 DryRun/Mock）
│   └── graph/                      # 【LangGraph 薄编排层】
│       ├── state.py                # RadarState Pydantic/TypedDict 定义
│       ├── nodes.py                # 各阶段薄节点（只调 core/tools 并写 Trace）
│       └── workflow.py             # StateGraph、条件边、SqliteSaver、HITL interrupt
├── evals/                          # 【量化评测体系】
│   ├── datasets/
│   │   ├── kb_golden_queries.json  # 迁移自 tests/kb-golden-queries.json（L1 检索黄金集）
│   │   └── e2e_cases.json          # 端到端与对抗样本集（含虚构数字/证据不足/超长等）
│   ├── run_kb_eval.py              # L1 检索评测（Hit@K / P50 / P95 / 噪声率 / Gate）
│   └── run_e2e_eval.py             # L2 端到端评测（忠实度 / 护栏拦截率 / 修复率 / 成本）
├── tests/                          # 【pytest 离线自动化测试】
│   ├── test_llm_client.py          # 异步重试、脱敏、宽容 JSON、Cost 计算
│   ├── test_guardrails.py          # 迁移 guardrails.ps1 核心回归用例
│   ├── test_rag.py                 # 混合检索、时间衰减、离线降级
│   └── test_workflow.py            # LangGraph 完整状态机（正常/自纠/NO_GO/HITL 挂起恢复）
└── docs/                           # 【架构与工程沉淀文档】
    ├── adr.md                      # 架构决策记录（框架选型、防幻觉、成本控制取舍）
    ├── eval-report.md              # 量化评测报告（Baseline vs 优化后对比）
    ├── failure-modes.md            # 故障模式与兜底矩阵
    └── postmortem-guardrails-and-rag-eval.md  # 技术复盘长文
```

---

## 4. 现有资产迁移清单

不重复造轮子，以下原仓库资产直接迁移/复用至 `radar-agent/`：

| 原仓库路径 | 迁移目标 | 迁移方式 |
|---|---|---|
| `skills/wechat-title-writer/` | `radar-agent/skills/wechat-title-writer/` | 直接复制，由 `core/skills.py` 统一加载 |
| `skills/gzh-design/` | `radar-agent/skills/gzh-design/` | 直接复制，供排版与 HTML 校验调用 |
| `config/prompts/*.md` | `radar-agent/configs/prompts/` | 直接复制，统一做模板变量校验 |
| `config/sources.json`, `rotation.json`, `wechat-style.json` | `radar-agent/configs/` | 直接复制 |
| `scripts/lib/llm_client.py` | `radar-agent/src/radar_agent/core/llm.py` | 保留脱敏与宽容 JSON 解析，升级为 `asyncio + httpx` + Token/Cost 审计 |
| `scripts/kb_index.py`, `scripts/kb_search.py` | `radar-agent/src/radar_agent/rag/` | 模块化封装为可导入包，保留 RRF/时间衰减/Rerank/离线降级 |
| `scripts/gzh_render.py`, `scripts/wechat_draft.py` | `radar-agent/src/radar_agent/tools/` | 封装为 Pydantic 入参出参的 Tool |
| `tests/kb-golden-queries.json` | `radar-agent/evals/datasets/kb_golden_queries.json` | 直接迁移并扩展 |
| `tests/guardrails.ps1` 中的边界用例 | `radar-agent/tests/test_guardrails.py` | 转为标准 `pytest` 离线回归套件 |

---

## 5. 核心功能规格

### 5.1 全局状态契约（`RadarState`）
所有节点只通过强类型 `RadarState` 交换数据，避免隐式文件依赖：
- **任务元信息**：`thread_id`、`trace_id`、`kind`（`url | topic | daily | article`）、`input_payload`、`direction`、`status`
- **事实与检索产物**：`kb_hits`、`sources`、`evidence_md`、`evidence_valid`、`no_go_reason`
- **写作与审阅产物**：`selected_topic`、`draft_md`、`summary`、`guardrail_issues`、`fact_check_report`、`retry_count`、`max_retries`（默认 2）
- **标题与审批产物**：`title_candidates`、`final_title`、`approval_decision`（`approve | edit_title | reject`）
- **发布与审计产物**：`published_artifacts`、`total_prompt_tokens`、`total_completion_tokens`、`total_cost_usd`、`step_metrics`

### 5.2 四种业务入口（对齐原 `PIPELINES.md`）
1. **`url`**：单篇官方工程文章 URL → `evidence → write → review (+revise) → title → approval → publish`
2. **`topic`**：主题研究 → `evidence (KB RAG + Web) → write → review (+revise) → title → approval → publish`
3. **`daily`**：按日历方向轮换从活跃库选源 → `evidence → topics → write → review (+revise) → title → approval → publish`
4. **`article`**：成品文章直通 → `meta → format → publish`（可选开启 `review`）

### 5.3 Reflection 自纠环与安全停机
- `review_node` 执行两层检查：
  1. **确定性机检（`core/guardrails.py`）**：零成本毫秒级执行，校验标题长度、摘要字数、段长、禁用元素（表格/引用/外链）、加粗配对、以及**证据包数字一致性**（禁止凭空冒出未在 `evidence_md` 出现的数字）。
  2. **语义事实核验（`tools/fact_check.py`）**：由强模型核对结论边界、实验条件与出处。
- 若存在可修复项且 `retry_count < max_retries`：路由至 `revise_node`，将精确的失败项列表注入反思 Prompt 进行针对性重写，并保留上一版草稿快照以便失败回滚。
- 若证据不足（`NO_GO`）或超过最大重试次数仍存在严重事实违规：路由至 `failsafe_node`，安全终止并输出结构化失败报告，**绝不强行发布**。

### 5.4 可观测性与成本账本（Observability & Cost Ledger）
每次运行生成独立 `runs/<thread_id>/trace.jsonl`，每条事件记录：
```json
{
  "ts": "2026-12-27T15:40:00Z",
  "trace_id": "tr_9f8a2c",
  "thread_id": "2026-12-27-url-agent-memory",
  "node": "write_node",
  "model": "gemini-2.5-pro",
  "tier": "strong",
  "latency_ms": 4820,
  "prompt_tokens": 3120,
  "completion_tokens": 1450,
  "cost_usd": 0.0184,
  "status": "ok",
  "retry_attempt": 0
}
```
并提供 `radar-agent trace-report` 命令，一键汇总单次或批量运行的：各节点耗时占比、P50/P95 延迟、模型路由成本分布、平均单篇成本。

### 5.5 异常兜底与护栏矩阵

| 故障场景 | 检测方式 | 兜底策略 |
|---|---|---|
| LLM 429 限流 / 5xx / 超时 | HTTP 状态码 + `httpx` 超时异常 | 指数退避 + 抖动重试（最多 4 次）；可选降级备选 Provider |
| 模型输出 JSON 截断或非法转义 | `json_utils` 宽容解析 / YAML front matter | 自动修复控制字符与围栏；长文强制使用 YAML front matter 避免 JSON 转义崩 |
| 写作凭空虚构数字（幻觉） | 正则提取正文数字与 `evidence.md` 差集比对 | 触发 `revise_node` 强制删除或补证；超限则回滚并 `failsafe` 停机 |
| 外部证据不足 / 抓取失败 | `evidence_node` 校验来源数与正文长度 | 显式标记 `NO_GO` 提前退出，不消耗后续写作 Token |
| Embedding / Rerank API 不可用 | 检索异常捕获 | 自动降级为离线 SQLite FTS5 + 双语同义词纯词法检索 |
| 飞书审批挂起后进程重启 | LangGraph `SqliteSaver` Checkpointer | 凭 `thread_id` 从断点无损恢复，不重复执行前面的 LLM 节点 |
| 敏感密钥泄漏风险 | 日志拦截器 `_redact()` | 自动掩码 `key=`、`Bearer ` 及已加载的环境变量密钥 |

---

## 6. 量化评测体系与验收闸门（Evals & Pass Gates）

### 6.1 L1：RAG 知识库检索评测（`evals/run_kb_eval.py`）
基于黄金测试集（≥10 条核心工程问题，支持 `hybrid` vs `lexical` 对照）：
- **Top-3 命中率**：≥ 90%（核心标杆题 Q01 必进 Top-2）
- **低可执行度泄漏率**：= 0%
- **纯公告噪声率**：≤ 5%
- **结构完整度（含行动模式 + 边界条件 + 锚点）**：= 100%
- **延迟闸门**：Lexical P95 ≤ 1500ms；Hybrid P95 ≤ 12000ms

### 6.2 L2：端到端与护栏评测（`evals/run_e2e_eval.py`）
基于 20~30 条真实样本 + 人工构造的对抗样本（注入虚构数字、禁用格式、缺证据、超长正文）：
- **虚构数字幻觉拦截率**：100%
- **Reflection 自纠修复成功率**：≥ 85%
- **证据不足安全停机率（NO_GO Accuracy）**：100%
- **单篇运行成本基线与模型路由降本比例**：对比“全强模型 Baseline” vs “快慢模型路由”的 Token 成本与耗时差异，写入 `docs/eval-report.md`

---

## 7. 四阶段开发里程碑

| 阶段 | 时间 | 核心开发任务 | 验收标准（DoD） |
|---|---|---|---|
| **Phase 1：工程底座与 LangGraph 主环** | Week 1 | 创建 `radar-agent/` 包结构与 `pyproject.toml`；迁移 `skills/` 与 `configs/`；实现异步 `core/llm.py`、`core/guardrails.py`、`core/tracer.py`；搭建 LangGraph `StateGraph` + `SqliteSaver` + HITL `interrupt()`；提供 Mock LLM 离线模式。 | `pytest` 全绿；无 API Key 时执行 `radar-agent run --kind url --mock` 可完整跑通“生成 → 机检失败 → Reflection 自纠 → HITL 挂起 → resume 发布”并输出 `trace.jsonl`。 |
| **Phase 2：RAG、真实工具与模型路由** | Week 2 | 迁移并封装 `rag/`（混合检索 + 时间衰减 + Rerank + 离线降级）；接入 `web_fetch`、`fact_check`、`renderer`、`publishers`；接入真实 DeepSeek / Gemini 模型路由与成本账本；跑通真实端到端样本。 | 真实 API 下跑通 `url` 与 `topic` 两条主链；`trace-report` 准确输出分阶段延迟、Token 与成本拆解；模拟断网/429 时降级与重试生效。 |
| **Phase 3：量化评测与失败 Case 迭代** | Week 3 | 落地 `evals/run_kb_eval.py` 与 `evals/run_e2e_eval.py`；针对失败 Case 做至少 2 轮 Prompt/护栏/检索调参迭代；生成 `docs/eval-report.md`；补齐 GitHub Actions CI 与 Dockerfile。 | 全部 L1/L2 评测闸门通过；产出带“Baseline vs 优化后”量化对比表的评测报告；CI 自动运行离线测试与评测门禁。 |
| **Phase 4：架构沉淀与文档完善** | Week 4 | 完善 `README.md`（架构图 + 指标表 + 30 秒离线体验）；完成 `docs/adr.md`、`docs/failure-modes.md` 与技术复盘长文。 | 新开发者 clone 仓库后 3 分钟内能看懂架构、跑通离线 Demo 并复现量化评测报告。 |

---

## 8. 确认项（开工前对齐）

在进入 **Phase 1 编码** 前，请确认以下 3 个细节（默认采用推荐选项）：
1. **目录命名**：使用 `radar-agent/`（推荐，干净且方便后续独立推 GitHub）。
2. **Python 环境与包管理**：使用 `pyproject.toml` + `venv`/`uv`（Python 3.12），核心依赖极简：`langgraph`、`langgraph-checkpoint-sqlite`、`httpx`、`pydantic`、`pydantic-settings`、`pyyaml`、`pytest`、`pytest-asyncio`。
3. **开发节奏**：先完成 Phase 1（目录搭建 + Skills/Configs 迁移 + 异步 Core + LangGraph 主环 + Mock 离线可跑 + `pytest` 验收），再依次推进 Phase 2~4。
