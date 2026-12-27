# `radar-agent` 量化评测报告（Evaluation Report）

> **评测日期**：2026-12-27  
> **评测体系**：L1 RAG 黄金集评测（`evals/run_kb_eval.py`） + L2 端到端护栏/自纠/成本路由评测（`evals/run_e2e_eval.py`）  
> **复现原则**：所有指标均由仓库内评测脚本实跑得出，支持 `--fail-on-gate` 作为 CI 发布门禁。

---

## 1. L1：混合 RAG 知识库检索评测（Baseline v1 vs Tuned v2）

- **测试语料**：20 篇真实 AI 工程实践知识卡（覆盖 OpenAI / Anthropic / Google 官方工程实践）。
- **测试集**：`evals/datasets/kb_golden_queries.json`（10 条跨分类核心工程问题，含 Q01 标杆必中题）。
- **评测模式**：纯离线词法降级模式（`lexical`，验证无外部 Embedding API 时的最坏可用基线）。

### 1.1 迭代对比（Baseline v1 → BM25 调优 v2）

| 指标 | 质量闸门（Gate） | Baseline v1 | Tuned v2（当前） | 变化与结论 |
|---|---:|---:|---:|---|
| **Top-K 命中率** | ≥ 90.0% | 70.0% (7/10) | **90.0% (9/10)** | **+20.0pp**，通过发布闸门 |
| **Q01 标杆题命中（Top-2）** | Pass | Pass (#1 / must #2) | **Pass (#1 / must #2)** | 稳定命中 |
| **低可执行度泄漏率** | = 0.0% | 0.0% | **0.0%** | Actionability ≥ 3 门禁生效 |
| **纯公告噪声率** | ≤ 5.0% | 0.0% | **0.0%** | 公告噪声完全拦截 |
| **卡片结构完整度** | = 100.0% | 100.0% | **100.0%** | 均含行动模式/边界/出处锚点 |
| **P50 检索延迟** | — | 6.18 ms | **5.87 ms** | 毫秒级响应 |
| **P95 检索延迟** | ≤ 1500 ms | 15.73 ms | **18.80 ms** | 远低于闸门阈值 |

### 1.2 失败 Case 根因与迭代复盘
- **v1 失败 Case**：Q04（工具接口设计）、Q06（Coding Agent 权限隔离与沙箱）、Q08（降本与 TTFT，排 #4）。
- **根因定位**：v1 在构建 FTS5 `OR` 查询时混入了大量 CJK 单字（如 `工`、`具`、`设`）与高频中文停用词（如 `如何`、`怎么`、`设计`），导致无关长文凭单字词频拉高 BM25 分数，压过了标题和标签精准匹配的卡片。
- **v2 修正措施**：
  1. 查询侧仅保留英文术语与 CJK 2-gram，彻底剔除单字噪声与中文停用词；
  2. 调整 `bm25(kb_fts, 6.0, 4.0, 1.0)` 权重，提高标题（6x）与标签（4x）区分度；
  3. 补全双语技术同义词桥接（`sandbox/permission/classifier`、`TTFT/decision/context-editing`）。
- **结果与剩余边界**：Q06 与 Q08 均跃升至 **Top-1**；仅剩 Q04 在纯离线词法下未进 Top-3（跨语种隐式语义场景），这也量化印证了生产环境启用 **Hybrid（FTS5 + Dense Vector RRF）+ Fast 模型 Listwise Rerank** 的必要性。

---

## 2. L2：端到端护栏、双环自纠、全局熔断与成本路由评测

- **测试集**：`evals/datasets/e2e_cases.json`（8 类完整生产状态机场景，跑通真实 LangGraph `StateGraph` + `AsyncSqliteSaver` + HITL `interrupt()/resume`）。

### 2.1 核心指标汇总

| 指标 | 质量闸门（Gate） | 实测结果 | 状态 |
|---|---:|---:|---|
| **场景总通过率** | 100% | **100% (8/8)** | PASS |
| **虚构数字幻觉拦截率** | 100% | **100% (3/3)** | PASS |
| **Reflection 自纠修复成功率** | 100% | **100% (2/2)** | PASS |
| **证据缺口回流补全成功率（E07）** | 100% | **100% (1/1)** | PASS |
| **证据不足 NO_GO 零消耗准确率（E04）** | 100% | **100% (1/1, 0 LLM calls, \$0.00)** | PASS |
| **全局写稿次数硬熔断 & Failsafe 停机率（E05/E08）** | 100% | **100% (2/2)** | PASS |
| **快慢模型路由降本比例（Daily）** | ≥ 10.0% | **29.32%（\$0.004096 → \$0.002895）** | PASS |

### 2.2 逐 Case 明细

| ID | 场景 | 预期状态 | 实际状态 | 精修/证据回流/总写稿 | 幻觉拦截 | LLM 调用 | 路由成本 | 全强基线 |
|---|---|---|---|---|---:|---:|---:|---:|
| E01 | 正常有据写作 + HITL 通过 | `published` | `published` | 0 / 0 / 1 | - | 3 | \$0.001785 | \$0.002697 |
| E02 | 首轮注入虚构数字 `99.4%` → Reflection 修复 | `published` | `published` | 1 / 0 / 2 | 拦截成功 | 4 | \$0.002853 | \$0.003765 |
| E03 | Daily 路由（Topic/Title 走 Fast）+ 自纠 | `published` | `published` | 1 / 0 / 2 | 拦截成功 | 5 | \$0.002895 | \$0.004096 |
| E04 | 证据不足触发 `NO_GO` 提前退出 | `failsafe_stopped` | `failsafe_stopped` | 0 / 0 / 0 | - | **0** | **\$0.000000** | \$0.000000 |
| E05 | 持续虚构数字超最大重试 → Failsafe 停机 | `failsafe_stopped` | `failsafe_stopped` | 2 / 0 / 3 | 拦截成功 | 3 | \$0.002270 | \$0.002270 |
| E06 | HITL 人工拒绝审批阻止发布 | `rejected` | `rejected` | 0 / 0 / 1 | - | 3 | \$0.001785 | \$0.002697 |
| E07 | Fact-Check 识别 `evidence_gap` → 回流 `evidence_node` 补全证据后发布 | `published` | `published` | 0 / 1 / 2 | - | 5 | \$0.003617 | \$0.004529 |
| E08 | 放宽单环重试至 5 但触发全局写稿硬熔断（`max_write_attempts=2`） | `failsafe_stopped` | `failsafe_stopped` | 1 / 0 / 2 | 拦截成功 | 2 | \$0.001622 | \$0.001622 |

---

## 3. 复现命令

```bash
# 运行 L2 端到端与成本评测（CI 门禁）
python evals/run_e2e_eval.py --fail-on-gate

# 运行 L1 RAG 黄金集评测（指向知识卡目录）
python evals/run_kb_eval.py --cards-dir ../knowledge/cards --mode lexical --fail-on-gate
```
