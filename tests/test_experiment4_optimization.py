"""
experiment4_post_optimization.py — 优化后验证

验证修复路由优先级bug后的效果：
  优化前：商人被问"有什么任务" → 错误转引给铁匠，回复"打造和修理"（5/6 正确）
  优化后：商人被问"有什么任务" → 直接告知铁匠需要帮忙（6/6 正确）

优化包含两部分：
  1. 关键词优先路由：防止 quest 意图误匹配 quest.blacksmith
  2. quest 意图不再触发转引：所有 NPC 均可直接告知铁匠需要帮忙
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brainary_mas.agent.skill_registry import boundary_handoff_reply
from brainary_mas.utils.llm_client import DialoguePolicy


def test_optimization_result():
    """验证优化后的越界转引效果"""
    print("=" * 60)
    print("  优化后验证：路由优先级修复 + quest 不转引")
    print("=" * 60)

    # 越界转引测试（quest 意图不再转引，改为直接回答）
    test_inputs = [
        ("铁匠", "单人间多少钱", "room_price", "莉莉"),
        ("铁匠", "有什么吃的", "dining", "莉莉"),
        ("旅店老板", "钢刀盾多少钱", "equipment_price", "铁手"),
        ("旅店老板", "我要买绳索和松油", "trade", "老赵"),
        ("商人", "有什么任务", "quest", None),  # ← quest 不再转引，handoff 返回 None
        ("商人", "单人间多少钱", "room_price", "莉莉"),
    ]

    correct = 0
    for role, user_input, intent, expected_target in test_inputs:
        reply = boundary_handoff_reply(role, user_input, intent)
        if expected_target is None:
            passed = reply is None
        else:
            passed = reply is not None and expected_target in reply
        status = "✓" if passed else "✗"
        if passed:
            correct += 1
        print(f"  {status} [{role}] \"{user_input}\" -> {reply or '无转引(直接回答)'}")

    print(f"\n  优化后正确率: {correct}/{len(test_inputs)}")
    assert correct == len(test_inputs), f"仍有 {len(test_inputs) - correct} 个未通过"
    print("  [PASS] 优化后所有越界提问均正确处理")


def test_quest_direct_answer():
    """验证 quest 意图不再转引，NPC 直接回答。"""
    # 商人直接告知铁匠需要帮忙
    reply = DialoguePolicy.deterministic_reply("老赵", "商人", "有什么任务", {}, "quest", "")
    assert reply is not None
    assert "铁手" in reply or "铁匠" in reply
    assert "帮忙" in reply or "需要" in reply
    print(f"  ✓ 商人直接回答: {reply}")

    # 旅店老板直接告知
    reply = DialoguePolicy.deterministic_reply("莉莉", "旅店老板", "有什么任务", {}, "quest", "")
    assert reply is not None
    assert "铁手" in reply
    print(f"  ✓ 旅店老板直接回答: {reply}")

    # 铁匠自己是任务发布者，直接回答
    reply = DialoguePolicy.deterministic_reply("铁手", "铁匠", "有什么任务", {}, "quest", "")
    assert reply is not None
    assert "炉钳" in reply or "绳索" in reply
    print(f"  ✓ 铁匠直接回答: {reply}")

    print("  [PASS] quest 意图所有 NPC 均直接回答，无错误转引")


if __name__ == "__main__":
    test_optimization_result()
    print()
    test_quest_direct_answer()
