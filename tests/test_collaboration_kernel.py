"""
test_collaboration_kernel.py - collaboration loop regression tests.
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brainary_mas.agent.collaboration_kernel import CollaborationKernel
from brainary_mas.demo.scenario import GameScenario


def test_collaboration_kernel_retry_and_review():
    with tempfile.TemporaryDirectory() as tmpdir:
        scenario = GameScenario(store_dir=tmpdir, use_llm=False, sharing_mode="realistic")
        kernel = CollaborationKernel()

        result = kernel.run(
            scenario,
            "修复铁匠的炉钳",
            review_callback=lambda step, output: True,
            failure_injector=lambda step, attempt: step.step_id == "quest.buy_supplies" and attempt == 1,
        )

        assert result.status == "done"
        assert any(trace.attempts >= 2 for trace in result.traces)
        assert any(trace.review_required for trace in result.traces)
        report = result.report(anonymize=True)
        assert any(label in report for label in ("Agent A", "Agent B", "Agent C", "Agent D"))
        assert result.final_output
        assert "汇总输出" in report

        scenario.manager.end_all_episodes(success=True)
        reports = [agent.memory.snapshot() for agent in scenario.manager.get_all_agents()]
        assert any(info["episodic_count"] > 0 for info in reports)
        assert any(info["semantic"]["entities"] for info in reports)


if __name__ == "__main__":
    test_collaboration_kernel_retry_and_review()
    print("  [PASS] test_collaboration_kernel_retry_and_review")
