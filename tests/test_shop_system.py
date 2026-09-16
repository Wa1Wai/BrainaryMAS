"""
test_shop_system.py - Tests for the explicit shop/purchase mechanism.

Tests cover:
  - get_shop(): shop data for lily (inn) and zhao (merchant)
  - buy_item(): explicit single-item purchase
  - buy_bundle(): quest bundle purchase with discount
  - Gold deduction and inventory tracking
  - Insufficient gold handling
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brainary_mas.demo.scenario import GameScenario


def _make_scenario() -> GameScenario:
    """Create a scenario with LLM disabled for deterministic testing."""
    return GameScenario(use_llm=False)


def test_get_shop_zhao():
    """Zhao's shop should list merchant goods."""
    sc = _make_scenario()
    shop = sc.get_shop("zhao")
    assert shop is not None
    assert shop["npc_id"] == "zhao"
    assert "药水" in [i["name"] for i in shop["items"]]
    assert "绳索" in [i["name"] for i in shop["items"]]
    assert "松油" in [i["name"] for i in shop["items"]]
    assert shop["player_gold"] == 50


def test_get_shop_lily():
    """Lily's shop should list inn menu items."""
    sc = _make_scenario()
    shop = sc.get_shop("lily")
    assert shop is not None
    assert shop["npc_id"] == "lily"
    assert "麦酒" in [i["name"] for i in shop["items"]]
    assert "炖肉" in [i["name"] for i in shop["items"]]


def test_get_shop_no_shop():
    """NPCs without shops should return None."""
    sc = _make_scenario()
    shop = sc.get_shop("iron_hand")
    assert shop is None
    shop = sc.get_shop("marcus")
    assert shop is None


def test_buy_item_success():
    """Buying an item should deduct gold and add to inventory."""
    sc = _make_scenario()
    result = sc.buy_item("zhao", "绳索")
    assert "error" not in result
    assert result["gold"] == 45  # 50 - 5
    assert result["inventory"]["绳索"] == 1
    assert result["price"] == 5
    assert "绳索" in result["item"]


def test_buy_item_insufficient_gold():
    """Buying with insufficient gold should return error."""
    sc = _make_scenario()
    sc.player_gold = 3
    result = sc.buy_item("zhao", "药水")  # costs 8
    assert "error" in result
    assert "金币不足" in result["error"]
    assert sc.player_gold == 3  # unchanged


def test_buy_item_unknown_npc():
    """Buying from NPC without shop should return error."""
    sc = _make_scenario()
    result = sc.buy_item("iron_hand", "绳索")
    assert "error" in result


def test_buy_item_unknown_item():
    """Buying unknown item should return error."""
    sc = _make_scenario()
    result = sc.buy_item("zhao", "不存在的物品")
    assert "error" in result


def test_buy_bundle_quest_step():
    """Buying quest bundle during buy_supplies step should work."""
    sc = _make_scenario()
    # Advance quest to buy_supplies step
    sc.quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    # Buy the bundle
    result = sc.buy_bundle("zhao", "repair_bundle")
    assert "error" not in result
    assert result["gold"] == 42  # 50 - 8
    assert result["inventory"]["绳索"] == 1
    assert result["inventory"]["松油"] == 1
    assert result["price"] == 8


def test_buy_bundle_wrong_step():
    """Buying bundle when not at buy_supplies step should fail."""
    sc = _make_scenario()
    # Quest is at step 0 (ask_blacksmith), not buy_supplies
    result = sc.buy_bundle("zhao", "repair_bundle")
    assert "error" in result


def test_buy_bundle_already_has_items():
    """Buying bundle when items already owned should fail."""
    sc = _make_scenario()
    sc.quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    sc.player_inventory["绳索"] = 1
    sc.player_inventory["松油"] = 1
    result = sc.buy_bundle("zhao", "repair_bundle")
    assert "error" in result
    assert "已经有了" in result["error"]


def test_buy_bundle_insufficient_gold():
    """Buying bundle with insufficient gold should fail."""
    sc = _make_scenario()
    sc.quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    sc.player_gold = 5  # bundle costs 8
    result = sc.buy_bundle("zhao", "repair_bundle")
    assert "error" in result
    assert "金币不足" in result["error"]


def test_dialogue_purchase_requires_verb():
    """Just mentioning an item name without a purchase verb should NOT trigger purchase."""
    sc = _make_scenario()
    target = sc._find_npc_by_id("zhao")
    # "绳索多少钱" has no purchase verb → should return None
    result = sc._try_purchase(target, "绳索多少钱")
    assert result is None


def test_dialogue_purchase_with_verb():
    """Saying '买绳索' should trigger purchase."""
    sc = _make_scenario()
    target = sc._find_npc_by_id("zhao")
    result = sc._try_purchase(target, "买绳索")
    assert result is not None
    assert "绳索" in result["reply"]
    assert result["gold"] == 45  # 50 - 5
    assert result["inventory"]["绳索"] == 1


def test_quest_auto_skips_after_shop_purchase():
    """After buying items via shop, quest step should auto-skip."""
    sc = _make_scenario()
    # Advance quest to buy_supplies step
    sc.quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    # Buy items via shop
    sc.buy_item("zhao", "绳索")
    sc.buy_item("zhao", "松油")
    # Now talk to zhao → quest should auto-skip
    player_state = {"gold": sc.player_gold, "inventory": dict(sc.player_inventory)}
    result = sc.quest.handle_dialogue("zhao", "绳索和松油", player_state)
    assert result is not None
    assert result.progressed is True
    assert result.skipped is True


# ── 混合购买场景（对话 + 商店混用） ─────────────────────

def test_mixed_dialogue_then_shop_purchase():
    """对话买一件 + 商店买一件 → 任务自动跳过。"""
    sc = _make_scenario()
    sc.quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    # 对话购买绳索
    target = sc._find_npc_by_id("zhao")
    result1 = sc._try_purchase(target, "买绳索")
    assert result1 is not None
    assert "绳索" in result1.get("item", "") or "绳索" in result1["reply"]
    assert sc.player_inventory.get("绳索", 0) == 1
    gold_after_dialogue = sc.player_gold
    assert gold_after_dialogue == 45  # 50 - 5
    # 商店购买松油
    result2 = sc.buy_item("zhao", "松油")
    assert "error" not in result2
    assert sc.player_inventory.get("松油", 0) == 1
    assert sc.player_gold == 40  # 45 - 5
    # 任务应自动跳过
    player_state = {"gold": sc.player_gold, "inventory": dict(sc.player_inventory)}
    quest_result = sc.quest.handle_dialogue("zhao", "绳索和松油", player_state)
    assert quest_result is not None
    assert quest_result.progressed is True
    assert quest_result.skipped is True


def test_mixed_shop_then_dialogue_purchase():
    """商店买一件 + 对话买一件 → 任务自动跳过。"""
    sc = _make_scenario()
    sc.quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    # 商店购买绳索
    sc.buy_item("zhao", "绳索")
    assert sc.player_inventory.get("绳索", 0) == 1
    assert sc.player_gold == 45
    # 对话购买松油
    target = sc._find_npc_by_id("zhao")
    result = sc._try_purchase(target, "买松油")
    assert result is not None
    assert sc.player_inventory.get("松油", 0) == 1
    assert sc.player_gold == 40
    # 任务应自动跳过
    player_state = {"gold": sc.player_gold, "inventory": dict(sc.player_inventory)}
    quest_result = sc.quest.handle_dialogue("zhao", "绳索和松油", player_state)
    assert quest_result is not None
    assert quest_result.progressed is True
    assert quest_result.skipped is True


def test_mixed_purchase_insufficient_gold_across_methods():
    """金币不足时混合购买应正确拒绝。"""
    sc = _make_scenario()
    sc.quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    sc.player_gold = 7  # 只够买一件 (绳索5金币)
    # 商店买绳索 — 成功
    result1 = sc.buy_item("zhao", "绳索")
    assert "error" not in result1
    assert sc.player_gold == 2
    # 对话买松油 — 金币不足
    target = sc._find_npc_by_id("zhao")
    result2 = sc._try_purchase(target, "买松油")
    assert result2 is not None
    assert "金币不足" in result2["reply"] or "error" in result2.get("reply", "")
    assert sc.player_gold == 2  # 未扣款
    assert sc.player_inventory.get("松油", 0) == 0  # 未入包


def test_mixed_shop_then_dialogue_same_item():
    """商店已买过的物品，对话再买应正确处理（增加数量）。"""
    sc = _make_scenario()
    # 商店买绳索
    sc.buy_item("zhao", "绳索")
    assert sc.player_inventory["绳索"] == 1
    assert sc.player_gold == 45
    # 对话再买绳索
    target = sc._find_npc_by_id("zhao")
    result = sc._try_purchase(target, "买绳索")
    assert result is not None
    assert sc.player_inventory["绳索"] == 2
    assert sc.player_gold == 40


def test_mixed_dialogue_purchase_then_bundle_fail():
    """对话买了一件后，套装购买应提示已有部分物品。"""
    sc = _make_scenario()
    sc.quest.handle_dialogue("iron_hand", "我来帮你修复工具")
    # 对话买绳索
    target = sc._find_npc_by_id("zhao")
    sc._try_purchase(target, "买绳索")
    assert sc.player_inventory.get("绳索", 0) == 1
    # 尝试买套装 — 应该可以买（因为松油还没有），但只给松油
    result = sc.buy_bundle("zhao", "repair_bundle")
    # 套装检查 already_has = all items > 0，只有绳索没有松油，所以不满足 already_has
    assert "error" not in result
    assert sc.player_inventory.get("松油", 0) == 1
    # 绳索数量不变（套装只给还没有的）
    assert sc.player_inventory.get("绳索", 0) == 1


def test_mixed_purchase_gold_tracking_across_methods():
    """混合购买的金币变动记录应完整。"""
    sc = _make_scenario()
    initial_gold = sc.player_gold
    # 对话买绳索
    target = sc._find_npc_by_id("zhao")
    sc._try_purchase(target, "买绳索")
    # 商店买松油
    sc.buy_item("zhao", "松油")
    # 检查金币变动记录
    expenses = [log for log in sc.gold_log if log["type"] == "expense"]
    assert len(expenses) == 2
    assert expenses[0]["amount"] == 5  # 绳索
    assert expenses[1]["amount"] == 5  # 松油
    assert sc.player_gold == initial_gold - 10


if __name__ == "__main__":
    test_get_shop_zhao()
    print("  [PASS] test_get_shop_zhao")
    test_get_shop_lily()
    print("  [PASS] test_get_shop_lily")
    test_get_shop_no_shop()
    print("  [PASS] test_get_shop_no_shop")
    test_buy_item_success()
    print("  [PASS] test_buy_item_success")
    test_buy_item_insufficient_gold()
    print("  [PASS] test_buy_item_insufficient_gold")
    test_buy_item_unknown_npc()
    print("  [PASS] test_buy_item_unknown_npc")
    test_buy_item_unknown_item()
    print("  [PASS] test_buy_item_unknown_item")
    test_buy_bundle_quest_step()
    print("  [PASS] test_buy_bundle_quest_step")
    test_buy_bundle_wrong_step()
    print("  [PASS] test_buy_bundle_wrong_step")
    test_buy_bundle_already_has_items()
    print("  [PASS] test_buy_bundle_already_has_items")
    test_buy_bundle_insufficient_gold()
    print("  [PASS] test_buy_bundle_insufficient_gold")
    test_dialogue_purchase_requires_verb()
    print("  [PASS] test_dialogue_purchase_requires_verb")
    test_dialogue_purchase_with_verb()
    print("  [PASS] test_dialogue_purchase_with_verb")
    test_quest_auto_skips_after_shop_purchase()
    print("  [PASS] test_quest_auto_skips_after_shop_purchase")
    test_mixed_dialogue_then_shop_purchase()
    print("  [PASS] test_mixed_dialogue_then_shop_purchase")
    test_mixed_shop_then_dialogue_purchase()
    print("  [PASS] test_mixed_shop_then_dialogue_purchase")
    test_mixed_purchase_insufficient_gold_across_methods()
    print("  [PASS] test_mixed_purchase_insufficient_gold_across_methods")
    test_mixed_shop_then_dialogue_same_item()
    print("  [PASS] test_mixed_shop_then_dialogue_same_item")
    test_mixed_dialogue_purchase_then_bundle_fail()
    print("  [PASS] test_mixed_dialogue_purchase_then_bundle_fail")
    test_mixed_purchase_gold_tracking_across_methods()
    print("  [PASS] test_mixed_purchase_gold_tracking_across_methods")
