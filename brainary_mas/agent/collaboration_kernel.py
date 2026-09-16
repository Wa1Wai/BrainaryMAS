"""
collaboration_kernel.py - lightweight collaboration loop for mid-term review.

The kernel maps the Day 6 collaboration pattern to code:
decompose -> route -> execute -> aggregate -> human review -> retry/fallback.
It is deliberately small and dependency-free so it can be used in experiments
and explained in course slides.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional


ReviewCallback = Callable[["TaskStep", str], bool]
FailureInjector = Callable[["TaskStep", int], bool]


ANON_AGENT_LABELS = {
    "iron_hand": "Agent A",
    "lily": "Agent B",
    "zhao": "Agent C",
    "marcus": "Agent D",
}


@dataclass(frozen=True)
class TaskStep:
    """A small unit of work that can be routed to one Agent."""

    step_id: str
    title: str
    route_hint: str
    prompt: str
    target_agent: str = ""
    requires_review: bool = False
    max_retries: int = 1


@dataclass
class StepTrace:
    """Observable trace for one collaboration step."""

    step_id: str
    title: str
    target_agent: str
    status: str
    attempts: int = 0
    output: str = ""
    retry_reason: str = ""
    review_required: bool = False
    review_decision: str = ""


@dataclass
class CollaborationResult:
    """Result of a multi-step collaboration run."""

    goal: str
    status: str
    final_output: str
    traces: List[StepTrace] = field(default_factory=list)

    def report(self, anonymize: bool = True) -> str:
        lines = [f"协作目标: {self.goal}", f"最终状态: {self.status}", "执行 trace:"]
        for item in self.traces:
            agent = ANON_AGENT_LABELS.get(item.target_agent, item.target_agent) if anonymize else item.target_agent
            retry = f"，重试原因: {item.retry_reason}" if item.retry_reason else ""
            review = f"，人工确认: {item.review_decision}" if item.review_required else ""
            lines.append(
                f"- {item.step_id} -> {agent} | {item.status} | 尝试 {item.attempts} 次{retry}{review}"
            )
        lines.append(f"汇总输出: {self.final_output}")
        return "\n".join(lines)


class CollaborationKernel:
    """Minimal Supervisor collaboration loop."""

    ROUTE_TABLE: Dict[str, str] = {
        "craft": "iron_hand",
        "trade": "zhao",
        "quest": "marcus",
    }

    def decompose(self, goal: str) -> List[TaskStep]:
        """Turn one player goal into small, routed steps."""
        text = goal.strip()
        steps: List[TaskStep] = []

        if any(key in text for key in ("修复", "炉钳", "工具", "铁手", "铁匠", "帮忙")):
            steps.extend([
                TaskStep("quest.ask_elder", "领取委托", "quest", "有什么任务"),
                TaskStep("quest.ask_blacksmith", "确认需求", "craft", "我来帮你修复工具"),
                TaskStep("quest.buy_supplies", "取得补给", "trade", "我要买绳索和松油"),
                TaskStep(
                    "quest.return_supplies",
                    "交付材料",
                    "craft",
                    "我带来了绳索和松油",
                    requires_review=True,
                ),
            ])

        if not steps:
            steps.append(TaskStep("dialogue.general", "一般对话", "quest", goal))
        return steps

    def route(self, step: TaskStep) -> str:
        return step.target_agent or self.ROUTE_TABLE.get(step.route_hint, "marcus")

    def run(self, scenario, goal: str,
            review_callback: Optional[ReviewCallback] = None,
            failure_injector: Optional[FailureInjector] = None) -> CollaborationResult:
        traces: List[StepTrace] = []
        outputs: List[str] = []

        for step in self.decompose(goal):
            target_agent = self.route(step)
            trace = self._execute_step(
                scenario=scenario,
                step=step,
                target_agent=target_agent,
                review_callback=review_callback,
                failure_injector=failure_injector,
            )
            traces.append(trace)
            if trace.status == "failed":
                final = self.aggregate(outputs, fallback="部分步骤失败，已保留可用结果。")
                return CollaborationResult(goal=goal, status="failed", final_output=final, traces=traces)
            outputs.append(trace.output)

        return CollaborationResult(
            goal=goal,
            status="done",
            final_output=self.aggregate(outputs),
            traces=traces,
        )

    def _execute_step(self, scenario, step: TaskStep, target_agent: str,
                      review_callback: Optional[ReviewCallback],
                      failure_injector: Optional[FailureInjector]) -> StepTrace:
        attempts = 0
        retry_reason = ""
        output = ""

        for attempt in range(1, step.max_retries + 2):
            attempts = attempt
            if failure_injector and failure_injector(step, attempt):
                retry_reason = "模拟节点中断"
                output = ""
            else:
                output = scenario.talk_to(target_agent, step.prompt)

            if self._is_usable(output):
                break
            retry_reason = retry_reason or "空回复或不可用回复"
        else:
            return StepTrace(
                step_id=step.step_id, title=step.title, target_agent=target_agent,
                status="failed", attempts=attempts, output="", retry_reason=retry_reason,
            )

        review_decision = ""
        if step.requires_review:
            approved = True if review_callback is None else review_callback(step, output)
            review_decision = "approved" if approved else "rejected"
            if not approved:
                return StepTrace(
                    step_id=step.step_id, title=step.title, target_agent=target_agent,
                    status="failed", attempts=attempts, output=output,
                    retry_reason="human_rejected", review_required=True,
                    review_decision=review_decision,
                )

        return StepTrace(
            step_id=step.step_id, title=step.title, target_agent=target_agent,
            status="done", attempts=attempts, output=output,
            retry_reason=retry_reason, review_required=step.requires_review,
            review_decision=review_decision,
        )

    @staticmethod
    def _is_usable(output: str) -> bool:
        text = str(output or "").strip()
        if not text:
            return False
        bad_markers = ("没有找到", "现在不想说话", "系统错误")
        return not any(marker in text for marker in bad_markers)

    @staticmethod
    def aggregate(outputs: List[str], fallback: str = "") -> str:
        if not outputs:
            return fallback or "暂无可汇总结果。"
        compact = []
        for output in outputs[-4:]:
            text = str(output).strip()
            if text and text not in compact:
                compact.append(text[:42])
        return "；".join(compact)
