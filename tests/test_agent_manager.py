"""
test_agent_manager.py - Supervisor (AgentManager) 独立单元测试。

测试覆盖 Supervisor 四大职责：
  1. 事件传播 — trigger_gossip 抽象/真实模式
  2. 任务编排 — player_interact 路由与记录
  3. 记忆生命周期 — episode 管理 (begin/end)
  4. 可观测记录 — interaction_log / message_log / village_status 结构验证

辅助覆盖：
  - 情感分析驱动情绪/信任度更新
  - 记忆隔离：不同 NPC 记忆互不串读
  - 真实传播延迟投递链路
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brainary_mas.agent.agent_manager import AgentManager
from brainary_mas.agent.npc_agent import NPCRole
from brainary_mas.agent.gossip_protocol import (
    GossipImportance,
    GossipPersonality,
    LocationType,
    SharingMode,
)


def _make_manager(sharing_mode="abstract", marcus_connected=False) -> AgentManager:
    """创建带 4 个 NPC 的测试 Manager（LLM 关闭）。

    :param marcus_connected: 若 True，将 marcus 加入 iron_hand 的直接连接，
                             使延迟传播测试具有确定性（不依赖 lily 的 80% 二次传播概率）。
    """
    tmp = tempfile.mkdtemp()
    mgr = AgentManager(sharing_mode=sharing_mode)

    # 铁手 — 户外
    iron_connections = ["lily", "zhao", "marcus"] if marcus_connected else ["lily", "zhao"]
    mgr.add_agent("iron_hand", "铁手", NPCRole.BLACKSMITH,
                  connections=iron_connections, location=(0.0, 0.0), store_dir=tmp)
    # 莉莉 — 议事厅，大嘴巴
    mgr.add_agent("lily", "莉莉", NPCRole.INNKEEPER,
                  connections=["iron_hand", "zhao", "marcus"], location=(0.8, 0.4), store_dir=tmp)
    # 老赵 — 集市
    mgr.add_agent("zhao", "老赵", NPCRole.MERCHANT,
                  connections=["lily", "iron_hand"], location=(1.2, 0.1), store_dir=tmp)
    # 马库斯 — 议事厅(偏远)
    mgr.add_agent("marcus", "马库斯", NPCRole.ELDER,
                  connections=["lily", "zhao", "iron_hand"], location=(5.0, 4.5), store_dir=tmp)

    # 注册位置类型
    mgr.gossip.register_location("iron_hand", 0.0, 0.0, LocationType.OUTDOOR)
    mgr.gossip.register_location("lily", 0.8, 0.4, LocationType.MEETING_HALL)
    mgr.gossip.register_location("zhao", 1.2, 0.1, LocationType.MARKETPLACE)
    mgr.gossip.register_location("marcus", 5.0, 4.5, LocationType.MEETING_HALL)

    # 八卦性格
    mgr.gossip.register_gossip_personality("iron_hand", GossipPersonality.NORMAL)
    mgr.gossip.register_gossip_personality("lily", GossipPersonality.GOSSIPY)
    mgr.gossip.register_gossip_personality("zhao", GossipPersonality.NORMAL)
    mgr.gossip.register_gossip_personality("marcus", GossipPersonality.CAUTIOUS)

    # 社交亲密度
    mgr.gossip.register_social_affinity("lily", "zhao", 0.8)
    mgr.gossip.register_social_affinity("iron_hand", "zhao", 0.6)
    mgr.gossip.register_social_affinity("lily", "marcus", 0.5)

    return mgr


def _begin_episode(mgr, npc_id, instruction="测试对话"):
    """手动开启 episode（player_interact 不自动开启，需外部调用）。"""
    agent = mgr.get_agent(npc_id)
    if agent and not agent.memory._episode_id:
        agent.memory.begin_episode(task_instruction=instruction, scene="test")


# ── 1. 事件传播 ──────────────────────────────────────────

def test_trigger_gossip_abstract_immediate():
    """抽象模式下 trigger_gossip 立即传播给社交网络中的连接者。"""
    mgr = _make_manager()
    # 先让铁手有一段情景记忆（trigger_gossip 会检索）
    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
    mgr.end_all_episodes(success=True)

    receivers = mgr.trigger_gossip("iron_hand", "修复工具",
                                    importance=GossipImportance.HIGH,
                                    event_summary="玩家帮铁手修好了炉钳")
    # 铁手连接了 lily 和 zhao
    assert "lily" in receivers
    assert "zhao" in receivers
    # 马库斯不在直接连接中
    assert "marcus" not in receivers


def test_trigger_gossip_unknown_sender():
    """向不存在的 NPC 触发 gossip 应返回空列表。"""
    mgr = _make_manager()
    receivers = mgr.trigger_gossip("unknown_npc", "test")
    assert receivers == []


def test_trigger_gossip_writes_to_receiver_semantic():
    """gossip 传播后，接收方语义记忆应新增 world_event。"""
    mgr = _make_manager()
    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
    mgr.end_all_episodes(success=True)

    # 记录传播前老赵的 world_events 数量
    zhao_before = len(mgr.get_agent("zhao").memory.semantic.world_events)

    mgr.trigger_gossip("iron_hand", "修复工具",
                       importance=GossipImportance.HIGH,
                       event_summary="玩家帮铁手修好了炉钳")

    zhao_after = len(mgr.get_agent("zhao").memory.semantic.world_events)
    assert zhao_after > zhao_before, "接收方语义记忆应新增 world_event"


def test_trigger_gossip_realistic_delayed_delivery():
    """真实模式下远距离 NPC 延迟收到 gossip。"""
    mgr = _make_manager(sharing_mode="realistic", marcus_connected=True)
    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
    mgr.end_all_episodes(success=True)

    # 铁手在 (0,0)，老赵在 (1.2,0.1) — 距离 ~1.2，在 hearing_radius=1.6 内
    # 莉莉在 (0.8,0.4) — 距离 ~0.89，也在半径内
    # 马库斯在 (5.0,4.5) — 距离 ~6.7，应延迟
    immediate = mgr.trigger_gossip("iron_hand", "修复工具",
                                    importance=GossipImportance.HIGH,
                                    event_summary="玩家帮铁手修好了炉钳")

    # 近距离的应该立即旁听
    assert "lily" in immediate or "zhao" in immediate

    # 马库斯不应在立即旁听列表中（距离太远）
    assert "marcus" not in immediate

    # 检查 pending 中是否有给马库斯的延迟消息
    pending = mgr.get_pending_gossip()
    pending_receivers = [p["receiver_id"] for p in pending]
    assert "marcus" in pending_receivers, "马库斯应有延迟投递的 pending gossip"


def test_process_pending_gossip_delivers_after_delay():
    """推进 turn 后，延迟 gossip 被投递到接收方语义记忆。"""
    mgr = _make_manager(sharing_mode="realistic", marcus_connected=True)
    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
    mgr.end_all_episodes(success=True)

    mgr.trigger_gossip("iron_hand", "修复工具",
                       importance=GossipImportance.HIGH,
                       event_summary="玩家帮铁手修好了炉钳")

    # 马库斯在延迟列表中
    pending_before = mgr.get_pending_gossip()
    assert any(p["receiver_id"] == "marcus" for p in pending_before)

    # 马库斯此时还没有收到消息
    marcus_before = len(mgr.get_agent("marcus").memory.semantic.world_events)

    # 推进足够的 turn（铁手到马库斯距离 ~6.7，延迟约3 turn）
    delivered = []
    for _ in range(15):
        delivered = mgr.process_pending_gossip()
        if any(d["receiver_id"] == "marcus" for d in delivered):
            break

    # 马库斯应该已收到
    marcus_after = len(mgr.get_agent("marcus").memory.semantic.world_events)
    assert marcus_after > marcus_before, "推进 turn 后马库斯应收到延迟 gossip"


def test_gossip_updates_relationship_affinity():
    """gossip 传播后，接收方对发送方的社交亲密度应增加。"""
    mgr = _make_manager()
    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
    mgr.end_all_episodes(success=True)

    # 老赵对铁手的初始 affinity（注册时为 0.6）
    zhao = mgr.get_agent("zhao")
    # 检查 semantic 中的 relationships
    rel_before = zhao.memory.semantic.relationships.get("iron_hand")

    mgr.trigger_gossip("iron_hand", "修复工具",
                       importance=GossipImportance.HIGH,
                       event_summary="玩家帮铁手修好了炉钳")

    rel_after = zhao.memory.semantic.relationships.get("iron_hand")
    # _deliver_gossip_to_memory 中 affinity_delta=0.02
    if rel_before:
        assert rel_after is not None
        assert rel_after.affinity > rel_before.affinity


# ── 2. 任务编排 / 玩家交互路由 ────────────────────────────

def test_player_interact_returns_reply_and_mood():
    """player_interact 应返回包含 reply 和 mood 的字典。"""
    mgr = _make_manager()
    result = mgr.player_interact("iron_hand", "你好", use_brainary=True)
    assert "reply" in result
    assert "mood" in result
    assert isinstance(result["reply"], str)
    assert len(result["reply"]) > 0


def test_player_interact_unknown_npc():
    """与不存在的 NPC 交互应返回错误提示。"""
    mgr = _make_manager()
    result = mgr.player_interact("nonexistent", "你好")
    assert "没有找到" in result["reply"]


def test_player_interact_logs_interaction():
    """每次交互应记录到 interaction_log。"""
    mgr = _make_manager()
    initial_count = len(mgr.get_interaction_log())
    mgr.player_interact("lily", "住店多少钱", use_brainary=True)
    after_count = len(mgr.get_interaction_log())
    assert after_count == initial_count + 1

    last_log = mgr.get_interaction_log()[-1]
    assert last_log["npc_id"] == "lily"
    assert "住店" in last_log["player_input"]


def test_player_interact_logs_messages():
    """每次交互应生成 PLAYER_DIALOGUE + NPC_RESPONSE 两条结构化消息。"""
    mgr = _make_manager()
    initial_count = len(mgr.get_message_log())
    mgr.player_interact("zhao", "你好", use_brainary=True)
    after_count = len(mgr.get_message_log())
    assert after_count >= initial_count + 2  # 至少 inbound + outbound

    # 检查消息结构
    msgs = mgr.get_message_log()
    has_player_dialogue = any(m["task_type"] == "player_dialogue" for m in msgs)
    has_npc_response = any(m["task_type"] == "npc_response" for m in msgs)
    assert has_player_dialogue, "应有 player_dialogue 类型消息"
    assert has_npc_response, "应有 npc_response 类型消息"


# ── 3. 记忆生命周期 ──────────────────────────────────────

def test_end_all_episodes_persists_memories():
    """end_all_episodes 应把所有活跃 episode 持久化到情景记忆。"""
    mgr = _make_manager()
    # 和两个 NPC 对话（需手动开启 episode，player_interact 不自动开启）
    _begin_episode(mgr, "iron_hand")
    mgr.player_interact("iron_hand", "你好", use_brainary=True)
    _begin_episode(mgr, "lily")
    mgr.player_interact("lily", "你好", use_brainary=True)

    # 对话结束前 episode_id 应存在
    assert mgr.get_agent("iron_hand").memory._episode_id != ""
    assert mgr.get_agent("lily").memory._episode_id != ""

    mgr.end_all_episodes(success=True)

    # 结束后 episode_id 应清空
    assert mgr.get_agent("iron_hand").memory._episode_id == ""
    assert mgr.get_agent("lily").memory._episode_id == ""

    # 情景记忆应有记录
    assert len(mgr.get_agent("iron_hand").memory.episodic) > 0
    assert len(mgr.get_agent("lily").memory.episodic) > 0


def test_episode_generalization_updates_reputation():
    """积累足够 episode 后，泛化应更新信任度。"""
    mgr = _make_manager()
    # 进行多次正向交互（需手动开启 episode）
    for i in range(5):
        _begin_episode(mgr, "iron_hand")
        mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
        mgr.end_all_episodes(success=True)

    # 铁手的信任度应该有所提升（泛化时 delta_trust=0.1 per success）
    iron = mgr.get_agent("iron_hand")
    assert iron.memory.semantic.reputation.trust_level > 0


# ── 4. 可观测记录 ────────────────────────────────────────

def test_get_village_status_structure():
    """get_village_status 返回每个 NPC 的完整状态结构。"""
    mgr = _make_manager()
    mgr.player_interact("iron_hand", "你好", use_brainary=True)

    status = mgr.get_village_status()
    assert len(status) == 4  # 4 个 NPC

    for npc_id, info in status.items():
        assert "name" in info
        assert "role" in info
        assert "title" in info
        assert "mood" in info
        assert "total_interactions" in info
        assert "episodic_count" in info
        assert "reputation_trust" in info
        assert "reputation_kindness" in info
        assert "entity_count" in info


def test_get_village_status_tracks_interactions():
    """交互次数应随 player_interact 递增。"""
    mgr = _make_manager()
    before = mgr.get_village_status()["iron_hand"]["total_interactions"]
    mgr.player_interact("iron_hand", "你好", use_brainary=True)
    after = mgr.get_village_status()["iron_hand"]["total_interactions"]
    assert after == before + 1


def test_message_log_has_structured_fields():
    """结构化消息应包含必要字段：message_id, task_type, from, to, content, status。"""
    mgr = _make_manager()
    mgr.player_interact("lily", "你好", use_brainary=True)
    msgs = mgr.get_message_log()
    assert len(msgs) > 0

    for msg in msgs:
        assert "message_id" in msg
        assert "task_type" in msg
        assert "from" in msg
        assert "to" in msg
        assert "content" in msg
        assert "status" in msg


def test_gossip_spread_logged_in_message_log():
    """gossip 传播应记录 GOSSIP_SPREAD 类型消息。"""
    mgr = _make_manager()
    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
    mgr.end_all_episodes(success=True)

    initial_count = len(mgr.get_message_log())
    mgr.trigger_gossip("iron_hand", "修复工具",
                       importance=GossipImportance.HIGH,
                       event_summary="玩家帮铁手修好了炉钳")
    after_count = len(mgr.get_message_log())
    assert after_count > initial_count, "gossip 传播应产生消息日志"

    msgs = mgr.get_message_log()
    has_gossip = any(m["task_type"] == "gossip_spread" for m in msgs)
    assert has_gossip, "应有 gossip_spread 类型消息"


def test_gossip_logged_in_interaction_log():
    """gossip 传播应记录到 interaction_log，包含 type=gossip。"""
    mgr = _make_manager()
    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
    mgr.end_all_episodes(success=True)

    mgr.trigger_gossip("iron_hand", "修复工具",
                       importance=GossipImportance.HIGH,
                       event_summary="玩家帮铁手修好了炉钳")

    logs = mgr.get_interaction_log()
    gossip_logs = [l for l in logs if l.get("type") == "gossip"]
    assert len(gossip_logs) > 0, "interaction_log 应有 type=gossip 记录"

    g = gossip_logs[-1]
    assert g["sender"] == "铁手"
    assert "修复工具" in g["topic"]
    assert len(g["receivers"]) > 0


# ── 5. 情感分析驱动情绪/信任度 ───────────────────────────

def test_positive_sentiment_increases_trust():
    """正向玩家输入应增加 NPC 信任度。"""
    mgr = _make_manager()
    iron = mgr.get_agent("iron_hand")
    trust_before = iron.memory.semantic.reputation.trust_level

    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)

    trust_after = iron.memory.semantic.reputation.trust_level
    assert trust_after > trust_before, "正向输入应增加信任度"


def test_negative_sentiment_decreases_trust():
    """负向玩家输入应降低 NPC 信任度。"""
    mgr = _make_manager()
    iron = mgr.get_agent("iron_hand")
    trust_before = iron.memory.semantic.reputation.trust_level

    mgr.player_interact("iron_hand", "你太笨了，别废话", use_brainary=True)

    trust_after = iron.memory.semantic.reputation.trust_level
    assert trust_after < trust_before, "负向输入应降低信任度"


def test_help_offer_sets_grateful_mood():
    """帮忙关键词应触发感激情绪。"""
    mgr = _make_manager()
    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
    mood = mgr.get_agent("iron_hand").memory.working.npc_mood.content
    assert mood == "感激"


def test_threat_sets_alert_mood():
    """威胁关键词应触发警惕情绪。"""
    mgr = _make_manager()
    mgr.player_interact("lily", "给我小心点", use_brainary=True)
    mood = mgr.get_agent("lily").memory.working.npc_mood.content
    assert mood == "警惕"


# ── 6. 记忆隔离 ──────────────────────────────────────────

def test_memory_isolation_between_agents():
    """不同 NPC 的记忆互不串读。"""
    mgr = _make_manager()
    # 只和铁手对话（需手动开启 episode）
    _begin_episode(mgr, "iron_hand")
    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
    mgr.end_all_episodes(success=True)

    # 铁手应有情景记忆
    iron_eps = len(mgr.get_agent("iron_hand").memory.episodic)
    assert iron_eps > 0

    # 莉莉不应有铁手的对话记忆
    lily_eps = len(mgr.get_agent("lily").memory.episodic)
    assert lily_eps == 0, "莉莉不应有铁手的情景记忆"

    # 莉莉的工作记忆也不应包含铁手的对话
    lily_conv = mgr.get_agent("lily").memory.working.get_recent_conversation(5)
    assert len(lily_conv) == 0, "莉莉的工作记忆不应有铁手的对话"


def test_gossip_does_not_share_private_episodic():
    """gossip 传播的是事件摘要，不是发送方的私有情景记忆。"""
    mgr = _make_manager()
    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
    mgr.end_all_episodes(success=True)

    mgr.trigger_gossip("iron_hand", "修复工具",
                       importance=GossipImportance.HIGH,
                       event_summary="玩家帮铁手修好了炉钳")

    # 老赵收到了 gossip 的 world_event，但不应有铁手的 episode 记录
    zhao = mgr.get_agent("zhao")
    zhao_world_events = zhao.memory.semantic.world_events
    assert any("铁手" in str(e) for e in zhao_world_events), "老赵应收到 world_event"

    # 但老赵的情景记忆应为空（没有直接和玩家交互过）
    assert len(zhao.memory.episodic) == 0, "老赵不应有铁手的情景记忆"


# ── 7. 其他辅助 ──────────────────────────────────────────

def test_reset_all_clears_state():
    """reset_all 应清空所有 Agent 和日志。"""
    mgr = _make_manager()
    mgr.player_interact("iron_hand", "你好", use_brainary=True)

    assert len(mgr.agents) > 0
    assert len(mgr.get_interaction_log()) > 0

    mgr.reset_all()

    assert len(mgr.agents) == 0
    assert len(mgr.get_interaction_log()) == 0
    assert len(mgr.get_message_log()) == 0
    assert len(mgr.gossip._messages) == 0


def test_get_pending_gossip_empty_in_abstract():
    """抽象模式下不应有 pending gossip。"""
    mgr = _make_manager(sharing_mode="abstract")
    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=True)
    mgr.end_all_episodes(success=True)
    mgr.trigger_gossip("iron_hand", "修复工具",
                       importance=GossipImportance.HIGH,
                       event_summary="玩家帮铁手修好了炉钳")
    pending = mgr.get_pending_gossip()
    assert pending == [], "抽象模式下不应有 pending gossip"


def test_baseline_mode_no_memory_update():
    """baseline 模式不应更新记忆/信任度。"""
    mgr = _make_manager()
    iron = mgr.get_agent("iron_hand")
    trust_before = iron.memory.semantic.reputation.trust_level

    mgr.player_interact("iron_hand", "我来帮你修复工具", use_brainary=False)

    trust_after = iron.memory.semantic.reputation.trust_level
    assert trust_after == trust_before, "baseline 模式不应更新信任度"


if __name__ == "__main__":
    tests = [
        test_trigger_gossip_abstract_immediate,
        test_trigger_gossip_unknown_sender,
        test_trigger_gossip_writes_to_receiver_semantic,
        test_trigger_gossip_realistic_delayed_delivery,
        test_process_pending_gossip_delivers_after_delay,
        test_gossip_updates_relationship_affinity,
        test_player_interact_returns_reply_and_mood,
        test_player_interact_unknown_npc,
        test_player_interact_logs_interaction,
        test_player_interact_logs_messages,
        test_end_all_episodes_persists_memories,
        test_episode_generalization_updates_reputation,
        test_get_village_status_structure,
        test_get_village_status_tracks_interactions,
        test_message_log_has_structured_fields,
        test_gossip_spread_logged_in_message_log,
        test_gossip_logged_in_interaction_log,
        test_positive_sentiment_increases_trust,
        test_negative_sentiment_decreases_trust,
        test_help_offer_sets_grateful_mood,
        test_threat_sets_alert_mood,
        test_memory_isolation_between_agents,
        test_gossip_does_not_share_private_episodic,
        test_reset_all_clears_state,
        test_get_pending_gossip_empty_in_abstract,
        test_baseline_mode_no_memory_update,
    ]
    passed = 0
    failed = 0
    for test in tests:
        try:
            test()
            print(f"  [PASS] {test.__name__}")
            passed += 1
        except Exception as e:
            print(f"  [FAIL] {test.__name__}: {e}")
            failed += 1
    print(f"\n{'='*50}")
    print(f"Total: {passed + failed} | Passed: {passed} | Failed: {failed}")
    if failed > 0:
        sys.exit(1)
