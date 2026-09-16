"""LLM integration test - requires Ollama running with qwen2.5:7b."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brainary_mas.demo.scenario import GameScenario


def test_llm_response_not_empty():
    """Verify Ollama generates non-empty, non-fallback responses."""
    from brainary_mas.utils.llm_client import LLMClient
    client = LLMClient()
    if not client.check_available():
        print("  [SKIP] Ollama not available")
        return

    with tempfile.TemporaryDirectory() as tmpdir:
        scenario = GameScenario(store_dir=tmpdir, use_llm=True, sharing_mode="realistic")
        # Talk to innkeeper - should generate a real response
        result = scenario.talk_to("莉莉", "单人间多少钱")
        reply = result.get("reply", "") if isinstance(result, dict) else str(result)
        assert reply and len(reply) > 5, f"Empty or too short: {reply!r}"
        # Should NOT be a fallback template
        fallbacks = ["我琢磨了一下", "你继续说", "我在听", "现在不想说话"]
        for fb in fallbacks:
            assert fb not in reply, f"Fallback detected: {fb!r} in {reply!r}"
        print(f"  LLM response: {reply}")


def test_llm_different_npcs():
    """Verify different NPCs give different responses to same input."""
    from brainary_mas.utils.llm_client import LLMClient
    client = LLMClient()
    if not client.check_available():
        print("  [SKIP] Ollama not available")
        return

    with tempfile.TemporaryDirectory() as tmpdir:
        scenario = GameScenario(store_dir=tmpdir, use_llm=True, sharing_mode="realistic")
        r1 = scenario.talk_to("铁手", "你好")
        r2 = scenario.talk_to("莉莉", "你好")
        reply1 = r1.get("reply", "") if isinstance(r1, dict) else str(r1)
        reply2 = r2.get("reply", "") if isinstance(r2, dict) else str(r2)
        assert reply1 != reply2, f"Same response from different NPCs: {reply1!r}"
        print(f"  铁手: {reply1}")
        print(f"  莉莉: {reply2}")


if __name__ == "__main__":
    test_llm_response_not_empty()
    test_llm_different_npcs()
    print("  [PASS] test_llm_response_not_empty")
    print("  [PASS] test_llm_different_npcs")
