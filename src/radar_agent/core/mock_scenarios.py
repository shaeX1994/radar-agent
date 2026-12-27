"""Built-in deterministic mock responders for offline demos and regression tests."""

from __future__ import annotations

import json

from radar_agent.core.llm import MockResponder

SAMPLE_EVIDENCE = """# 证据包：解耦 Agent 的大脑与双手

- 来源：Anthropic Engineering · 2026-12-11
- URL：https://www.anthropic.com/engineering/decoupling-brain-from-hands
- 核心实验数据：
  - 将长程 Agent 的推理循环（大脑）与工具执行沙箱（双手）解耦后，单次会话恢复耗时降低 42%。
  - 在 120 个长程编程任务基准中，断点续跑成功率从 68% 提升至 93%。
  - 通过将筛选与摘要路由至轻量模型，平均单任务成本下降 35%。
- 适用边界：仅适用于单任务超过 10 轮工具调用或需要跨分钟持久化状态的场景；短对话问答引入沙箱解耦反而增加首字延迟。
"""


def build_mock_responder(scenario: str = "hallucination_then_fix") -> MockResponder:
    """Create a deterministic MockResponder for offline demos and pytest.

    Scenarios:
      - happy_path: passes guardrails and fact-check on the first attempt.
      - hallucination_then_fix: injects an ungrounded number (99.4%) on first write,
        triggers deterministic guardrail interception, then fixes it in Reflection loop.
      - persistent_hallucination: never fixes the hallucinated number, triggering failsafe stop.
      - evidence_gap_then_enrich: first fact-check reports evidence_gap and triggers backtracking
        to evidence_node to enrich evidence_md, then succeeds on rewrite.
    """
    state = {"write_calls": 0, "revise_calls": 0, "fact_check_calls": 0}

    def responder(node: str, prompt: str, model: str) -> str:
        if node == "topic_node":
            return json.dumps(
                {
                    "angle": "长程 Agent 架构解耦：为什么把推理循环和沙箱执行拆开能把续跑成功率拉到 93%",
                    "target_reader": "Agent 后端工程师",
                    "key_takeaway": "只在超过 10 轮工具调用的长程任务里解耦，短任务别过度设计",
                },
                ensure_ascii=False,
            )

        if node == "write_node":
            state["write_calls"] += 1
            if scenario in ("hallucination_then_fix", "persistent_hallucination"):
                # Deliberately inject an ungrounded figure "99.4%" to verify guardrail interception
                return """---
summary: 本文拆解 Anthropic 长程 Agent 解耦大脑与双手的工程实践，结合实测数据说明会话恢复耗时与断点续跑成功率的真实收益及适用边界。
---

# 长程 Agent 怎么防崩：把大脑和双手拆开

很多团队做长程 Agent 时，把推理循环和代码执行塞在同一个进程里，一旦沙箱超时或重启，整段上下文直接丢失。

Anthropic 的工程实践给出了更稳的做法：把 **推理循环（大脑）** 和 **工具执行沙箱（双手）** 解耦。实测显示，会话恢复耗时降低 42%，并且宣称吞吐量暴涨 99.4%。

在 120 个长程编程任务基准里，断点续跑成功率从 68% 提升至 93%。同时把筛选类步骤路由到轻量模型，平均单任务成本下降 35%。

不过这套架构有明确边界：只有单任务超过 10 轮工具调用、需要跨分钟持久化状态时才划算；普通短问答硬上沙箱解耦，反而会拖慢首字延迟。

---

## 来源

1. Anthropic Engineering · 2026-12-11 · [Decoupling Brain from Hands](https://www.anthropic.com/engineering/decoupling-brain-from-hands)
"""
            return """---
summary: 本文拆解 Anthropic 长程 Agent 解耦大脑与双手的工程实践，结合实测数据说明会话恢复耗时与断点续跑成功率的真实收益及适用边界。
---

# 长程 Agent 怎么防崩：把大脑和双手拆开

很多团队做长程 Agent 时，把推理循环和代码执行塞在同一个进程里，一旦沙箱超时或重启，整段上下文直接丢失。

Anthropic 的工程实践给出了更稳的做法：把 **推理循环（大脑）** 和 **工具执行沙箱（双手）** 解耦。实测显示，单次会话恢复耗时降低 42%。

在 120 个长程编程任务基准里，断点续跑成功率从 68% 提升至 93%。同时把筛选类步骤路由到轻量模型，平均单任务成本下降 35%。

不过这套架构有明确边界：只有单任务超过 10 轮工具调用、需要跨分钟持久化状态时才划算；普通短问答硬上沙箱解耦，反而会拖慢首字延迟。

---

## 来源

1. Anthropic Engineering · 2026-12-11 · [Decoupling Brain from Hands](https://www.anthropic.com/engineering/decoupling-brain-from-hands)
"""

        if node == "revise_node":
            state["revise_calls"] += 1
            if scenario == "persistent_hallucination":
                return """---
summary: 本文拆解 Anthropic 长程 Agent 解耦大脑与双手的工程实践，结合实测数据说明会话恢复耗时与断点续跑成功率的真实收益及适用边界。
---

# 长程 Agent 怎么防崩：把大脑和双手拆开

依然保留了未核实的 99.4% 数据，单次会话恢复耗时降低 42%。

---

## 来源

1. Anthropic Engineering · 2026-12-11 · [Decoupling Brain from Hands](https://www.anthropic.com/engineering/decoupling-brain-from-hands)
"""
            # Reflection fixes the hallucinated 99.4% figure cleanly
            return """---
summary: 本文拆解 Anthropic 长程 Agent 解耦大脑与双手的工程实践，结合实测数据说明会话恢复耗时与断点续跑成功率的真实收益及适用边界。
---

# 长程 Agent 怎么防崩：把大脑和双手拆开

很多团队做长程 Agent 时，把推理循环和代码执行塞在同一个进程里，一旦沙箱超时或重启，整段上下文直接丢失。

Anthropic 的工程实践给出了更稳的做法：把 **推理循环（大脑）** 和 **工具执行沙箱（双手）** 解耦。实测显示，单次会话恢复耗时降低 42%。

在 120 个长程编程任务基准里，断点续跑成功率从 68% 提升至 93%。同时把筛选类步骤路由到轻量模型，平均单任务成本下降 35%。

不过这套架构有明确边界：只有单任务超过 10 轮工具调用、需要跨分钟持久化状态时才划算；普通短问答硬上沙箱解耦，反而会拖慢首字延迟。

---

## 来源

1. Anthropic Engineering · 2026-12-11 · [Decoupling Brain from Hands](https://www.anthropic.com/engineering/decoupling-brain-from-hands)
"""

        if node == "fact_check":
            state["fact_check_calls"] += 1
            if scenario == "evidence_gap_then_enrich" and state["fact_check_calls"] == 1:
                return json.dumps(
                    {
                        "passed": False,
                        "failure_type": "evidence_gap",
                        "issues": ["证据包缺少短对话场景延迟代价的补充对照，需回流补全证据链。"],
                        "missing_evidence_queries": ["长程 Agent 沙箱解耦 短任务首字延迟代价"],
                        "confidence": 0.88,
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "passed": True,
                    "failure_type": "none",
                    "issues": [],
                    "missing_evidence_queries": [],
                    "confidence": 0.96,
                },
                ensure_ascii=False,
            )

        if node == "title_node":
            return json.dumps(
                {
                    "preferred": "长程 Agent 总中断？把大脑和双手拆开续跑率到 93%",
                    "candidates": [
                        "长程 Agent 总中断？把大脑和双手拆开续跑率到 93%",
                        "Anthropic 长程 Agent 架构拆解：恢复提速 42% 的做法",
                        "超过 10 轮工具调用才值得做：Agent 解耦边界复盘",
                    ],
                },
                ensure_ascii=False,
            )

        return "{}"

    return responder
