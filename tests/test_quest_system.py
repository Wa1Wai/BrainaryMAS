"""
test_quest_system.py - main quest flow tests (side quests removed).

Quest flow (no elder approval, explicit purchase mechanism):
  1. iron_hand: "我来帮你修复工具" → ask_blacksmith (progress)
  2. zhao: player buys items via shop/buy_item(), then talks to zhao
     → buy_supplies auto-progresses (skipped, items already in inventory)
  3. iron_hand: "我带来了绳索和松油" → return_supplies (require items, reward 20 gold)
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brainary_mas.demo.quest_system import QuestSystem


def test_main_quest_flow():
    quest = QuestSystem()

    # Step 1: Talk to iron_hand to accept the quest
    first = quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    assert first is not None
    assert first.progressed is True
    assert "老赵" in first.reply

    # Wrong NPC: lily tries to buy supplies → redirect to zhao
    wrong = quest.handle_dialogue("lily", "我要买绳索和松油")
    assert wrong is not None
    assert "老赵" in wrong.reply

    # Step 2a: Talk to zhao without items → info reply (not progressed)
    second = quest.handle_dialogue("zhao", "我要买绳索和松油",
                                   {"gold": 50, "inventory": {}})
    assert second is not None
    assert not second.progressed
    assert second.blocking  # Blocking: player sees the purchase guidance
    assert "商店" in second.reply or "买" in second.reply

    # Step 2b: Player buys items via shop (simulate having items now)
    # Step 2c: Talk to zhao again with items → auto-progress (skipped)
    second_skip = quest.handle_dialogue("zhao", "绳索和松油",
                                        {"gold": 40, "inventory": {"绳索": 1, "松油": 1}})
    assert second_skip is not None
    assert second_skip.progressed is True
    assert second_skip.skipped is True
    assert second_skip.gold_change == 0  # No gold charged by quest
    assert "已经" in second_skip.reply

    # Step 3: Return supplies to iron_hand (need items in inventory)
    third = quest.handle_dialogue("iron_hand", "我带来了绳索和松油",
                                  {"gold": 40, "inventory": {"绳索": 1, "松油": 1}})
    assert third is not None
    assert third.progressed is True
    assert third.gold_change == 20
    assert third.items_consumed is not None
    assert "绳索" in third.items_consumed
    assert "松油" in third.items_consumed
    assert "完成" in quest.status_line() or quest.main.completed


def test_not_hijack_same_npc():
    """NPC with own future step in quest line responds naturally, not redirected."""
    quest = QuestSystem()
    # Current step is ask_blacksmith (iron_hand) — quest not yet advanced
    # Talk to zhao about supplies — he has a future step (buy_supplies), should respond naturally
    result = quest.handle_dialogue("zhao", "我要买绳索和松油")
    assert result is None


def test_buy_supplies_info_without_items():
    """Player at buy_supplies step without items gets purchase guidance."""
    quest = QuestSystem()
    # Advance to step 2 (buy_supplies)
    quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    # Talk to zhao without items → info reply
    result = quest.handle_dialogue("zhao", "我要买绳索和松油",
                                   {"gold": 50, "inventory": {}})
    assert result is not None
    assert not result.progressed
    assert result.blocking
    assert "商店" in result.reply or "买" in result.reply


def test_skip_purchase_with_existing_items():
    """Player who already has items skips the purchase step."""
    quest = QuestSystem()
    # Advance to step 2 (buy_supplies)
    quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    # Player already has the items → skip purchase
    result = quest.handle_dialogue("zhao", "我要买绳索和松油",
                                   {"gold": 50, "inventory": {"绳索": 1, "松油": 1}})
    assert result is not None
    assert result.progressed is True
    assert result.skipped is True
    assert result.gold_change == 0  # No gold charged


def test_missing_items_for_delivery():
    """Player cannot deliver supplies without having them."""
    quest = QuestSystem()
    # Advance to step 2 (buy_supplies)
    quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    # Skip step 2 by having items
    quest.handle_dialogue("zhao", "绳索和松油",
                          {"gold": 50, "inventory": {"绳索": 1, "松油": 1}})
    # Try to deliver without items (simulate consuming them)
    result = quest.handle_dialogue("iron_hand", "我带来了绳索和松油",
                                   {"gold": 50, "inventory": {}})
    assert result is not None
    assert not result.progressed
    assert "缺" in result.reply


if __name__ == "__main__":
    test_main_quest_flow()
    print("  [PASS] test_main_quest_flow")
    test_not_hijack_same_npc()
    print("  [PASS] test_not_hijack_same_npc")
    test_buy_supplies_info_without_items()
    print("  [PASS] test_buy_supplies_info_without_items")
    test_skip_purchase_with_existing_items()
    print("  [PASS] test_skip_purchase_with_existing_items")
    test_missing_items_for_delivery()
    print("  [PASS] test_missing_items_for_delivery")
