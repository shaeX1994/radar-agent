# `radar-agent` — Production-Grade Editorial & Knowledge Agent

[![CI](https://github.com/shaeX1994/radar-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/shaeX1994/radar-agent/actions/workflows/ci.yml)

`radar-agent` 是一个面向工程实践追踪与受控内容生产的 **LangGraph + 纯 Python 混合架构智能体平台**。  
核心设计目标是解决真实生产环境中的四大痛点：**事实幻觉、长链路中断、不可观测成本、与人机审批协同（HITL）**。

> 完整需求见 [PRD.md](PRD.md) ｜ 完整量化评测报告见 [docs/eval-report.md](docs/eval-report.md)。

## 核心量化指标（实测）

| 评测维度 | 指标 | 实测结果 |
|---|---|---:|
| **L1 离线 RAG 检索** | Top-K 命中率（10 条黄金集，BM25 调优前后） | 70.0% → **90.0%** |
| **L1 离线 RAG 检索** | 低可执行度 / 纯公告噪声泄漏率 | **0.0% / 0.0%** |
| **L1 离线 RAG 检索** | P50 / P95 延迟 | **5.87 ms / 18.80 ms** |
| **L2 端到端护栏** | 虚构数字拦截 / Reflection 自纠 / 证据缺口回流补全 | **100% / 100% / 100%** |
| **L2 异常与熔断** | `NO_GO` 零消耗停机 / 全局写稿次数硬熔断（`max_write_attempts`） | **100% / 100%** |
| **L2 成本优化** | 快慢模型路由（Fast/Strong）单篇降本 | **-29.32%** |

## 架构设计：LangGraph 双环薄编排 + 纯 Python 零耦合核心

```mermaid
flowchart LR
    EV["evidence_node<br/>证据采集 / 回流补全 / NO_GO 门禁"] -->|合格| WR["write_node<br/>受控写作 (Strong)"]
    EV -->|daily 模式| TP["topic_node<br/>选题定角 (Fast)"] --> WR
    EV -->|证据不足| FS["failsafe_node<br/>有界熔断停机"]
    WR --> RV["review_node<br/>确定性机检 + Fact-Check 根因分类"]
    RV -->|"writing_issue & retry < max"| FX["revise_node<br/>表达/幻觉修正环"] --> RV
    RV -->|"evidence_gap & ev_retry < max"| EV
    RV -->|"超单环上限 / 全局写稿熔断"| FS
    RV -->|通过| TI["title_node<br/>标题 Skill (Fast)"]
    TI --> AP["approval_node<br/>HITL interrupt()"]
    AP -->|approve / edit_title| PB["publish_node<br/>产物落盘与发布"]
```

- **LangGraph 薄编排层（`src/radar_agent/graph/`）**：仅负责 `StateGraph` 有环路由（Reflection 自纠）、`SqliteSaver` 断点续跑、以及原生 `interrupt()` 人工审批挂起/恢复。
- **纯 Python 核心层（`src/radar_agent/core/`）**：零框架依赖，完全掌控异步 `httpx` 重试退避、快慢模型路由、YAML Front Matter / 宽容 JSON 解析、密钥脱敏、确定性数字防幻觉护栏，以及全链路 `trace.jsonl` Token/Cost 账本。
- **可复用 Skill 资产（`skills/`、`configs/`）**：内置 `wechat-title-writer` 与 `gzh-design` Skill 及多阶段 Prompt 模板。

## 30 秒离线体验（无需 API Key）

默认内置 `hallucination_then_fix` 场景：首轮写作故意注入未在证据包中出现的虚构数字 `99.4%` → 触发确定性护栏拦截 → 自动进入 Reflection 自纠环修正 → 在 HITL 节点挂起等待审批 → 通过 `resume` 恢复并落盘产物与 `trace.jsonl`。

```powershell
# 1. 安装（Python 3.12+）
cd radar-agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 2. 运行离线端到端 Demo（直到 HITL 审批挂起）
.\.venv\Scripts\radar-agent.exe run --kind url --mock --thread-id demo-01 --scenario hallucination_then_fix

# 3. 模拟人工审批并修改标题恢复执行
.\.venv\Scripts\radar-agent.exe resume --thread-id demo-01 --action edit_title --title "长程 Agent 防崩指南：解耦大脑与双手" --mock

# 4. 查看本次运行的 Token / Cost / 耗时账本
.\.venv\Scripts\radar-agent.exe trace-report runs/demo-01/trace.jsonl

# 5. 构建与检索混合 RAG 知识库（支持索引任意 Markdown 知识卡目录）
.\.venv\Scripts\radar-agent.exe kb-index --cards-dir ../knowledge/cards
.\.venv\Scripts\radar-agent.exe kb-search "如何执行长时间任务" --mode lexical --limit 3

# 6. 运行全套离线单元测试与 L2 评测门禁
.\.venv\Scripts\pytest.exe -v
.\.venv\Scripts\python.exe evals/run_e2e_eval.py --fail-on-gate
```

## 工程文档导航

- [PRD.md](PRD.md)：产品与工程需求文档、状态机与资产迁移规范
- [docs/eval-report.md](docs/eval-report.md)：L1 RAG（70% → 90%）与 L2 端到端护栏/成本路由（-29.91%）量化评测报告
- [docs/adr.md](docs/adr.md)：5 项核心架构决策记录（LangGraph 薄编排、两层防幻觉、YAML Front Matter、SQLite Hybrid RAG、快慢路由）
- [docs/failure-modes.md](docs/failure-modes.md)：10 类线上故障模式、代码防线与确定性兜底矩阵
- [docs/postmortem-guardrails-and-rag-eval.md](docs/postmortem-guardrails-and-rag-eval.md)：技术复盘长文（RAG 调优与数字幻觉拦截实践）

## 开发里程碑（Phase 1 ~ Phase 4 全部完成）
- [x] **Phase 1**：`radar-agent/` 独立包结构、Skills/Configs 迁移、纯 Python 异步 Core（LLM 路由/重试/脱敏/宽容解析/Trace & Cost 账本/确定性防幻觉护栏）、LangGraph `StateGraph` + `AsyncSqliteSaver` + HITL `interrupt()`、CLI 与全套离线 `pytest`。
- [x] **Phase 2**：混合 RAG 引擎（`rag/indexer.py`、`rag/retriever.py`：SQLite FTS5 + 向量 RRF + 带 Floor 时间衰减 + 跨语种同义词桥接 + Actionability 门禁 + Listwise Rerank + 离线降级）、Pydantic 强校验工具层（`web_fetch`、`fact_check` fail-closed 核验、经典蓝公众号确定性 `renderer`），并全部打通进 LangGraph 节点与 CLI。
- [x] **Phase 3**：L1 RAG 黄金集评测（`evals/run_kb_eval.py`，BM25 调优 Hit@K 70% → 90%）+ L2 端到端护栏/自纠/成本路由评测（`evals/run_e2e_eval.py`，降本 29.91%）+ [docs/eval-report.md](docs/eval-report.md) + GitHub Actions CI + Dockerfile。
- [x] **Phase 4**：架构决策记录（[docs/adr.md](docs/adr.md)）、10 类故障兜底矩阵（[docs/failure-modes.md](docs/failure-modes.md)）与硬核技术复盘长文。
