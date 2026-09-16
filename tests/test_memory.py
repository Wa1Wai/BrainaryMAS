"""
test_memory.py — 三层记忆系统单元测试
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pathlib import Path
from brainary_mas.memory.config import MemoryConfig
from brainary_mas.memory.working_memory import WorkingMemory, WorkingMemorySlot
from brainary_mas.memory.episodic_memory import EpisodicMemory, EpisodeRecord, StepRecord
from brainary_mas.memory.semantic_memory import SemanticMemory
from brainary_mas.memory.memory_system import MemorySystem


def test_working_memory():
    """测试工作记忆的基本功能"""
    config = MemoryConfig()
    wm = WorkingMemory(config)

    assert wm.npc_mood.content == "平静"
    assert wm.episode_step == 0

    wm.set_goal("与长老对话")
    assert wm.active_goal.content == "与长老对话"

    wm.add_utterance("玩家", "你好")
    wm.add_utterance("NPC", "欢迎你")

    conv = wm.get_recent_conversation(5)
    assert len(conv) == 2
    assert conv[0]["speaker"] == "玩家"
    assert conv[1]["speaker"] == "NPC"

    wm.clear_episode()
    assert wm.npc_mood.content == "平静"
    assert wm.episode_step == 0

    print("  [PASS] test_working_memory")


def test_episodic_memory():
    """测试情景记忆的存储和检索"""
    with tempfile.TemporaryDirectory() as tmpdir:
        store_path = Path(tmpdir) / "episodes.jsonl"
        em = EpisodicMemory(
            store_path=store_path,
            max_episodes=100,
            decay_rate=0.5,
            access_boost=0.3,
        )

        # 保存测试记录
        record = EpisodeRecord(
            episode_id="test_001",
            npc_name="铁手",
            task_instruction="帮助铁匠修复工具",
            success=True,
            importance_score=0.8,
        )
        record.steps.append(StepRecord(
            step=0,
            player_action="我来帮你",
            npc_response="谢谢你",
            outcome="success",
            importance=0.8,
        ))
        em.save_episode(record)
        assert len(em) == 1

        # 保存第二条
        record2 = EpisodeRecord(
            episode_id="test_002",
            npc_name="铁手",
            task_instruction="偷铁匠的工具",
            success=False,
            importance_score=0.3,
        )
        em.save_episode(record2)
        assert len(em) == 2

        # 检索
        results = em.retrieve("帮助", top_k=2)
        assert len(results) == 2
        assert results[0].episode_id == "test_001"  # 重要性更高的应该排前面

        # 剪枝
        record2.abstracted = True
        pruned = em.prune()
        assert pruned >= 0

        print("  [PASS] test_episodic_memory")


def test_semantic_memory():
    """测试语义记忆的知识积累"""
    with tempfile.TemporaryDirectory() as tmpdir:
        store_path = Path(tmpdir) / "semantic_kb.json"
        sm = SemanticMemory(store_path=store_path)

        # 初始状态
        assert sm.reputation.interaction_count == 0
        assert "尚无过往交互记录" in sm.get_reputation_summary()

        # 更新声誉
        sm.update_reputation(
            delta_trust=0.3,
            delta_kindness=0.2,
            event="帮助了铁匠"
        )
        assert sm.reputation.trust_level == 0.3
        assert sm.reputation.kindness_score == 0.2
        assert sm.reputation.interaction_count == 1

        # 添加任务模板
        sm.add_task_schema(
            task_type="repair",
            pattern="帮助修复工具",
            success=True
        )
        sm.add_task_schema(
            task_type="repair",
            pattern="帮助修复武器",
            success=True
        )
        assert sm.task_schemas["repair"].total_attempts == 2
        assert sm.task_schemas["repair"].success_rate == 1.0

        # 添加关系
        sm.add_relationship(
            npc_id="lily",
            affinity_delta=0.1,
            memory="从莉莉那里听到了消息"
        )
        assert sm.relationships["lily"].affinity == 0.1

        # UnWeaver-inspired 实体聚合：同一实体的跨片段描述会合并
        player_id = sm.observe_entity("旅行者", "旅行者帮铁匠修复了工具", entity_type="player")
        same_player_id = sm.observe_entity("玩家", "玩家后来询问了钢刀盾价格", entity_type="player")
        assert player_id == same_player_id
        assert sm.entities[player_id].mention_count == 2
        assert "钢刀盾" in sm.entities[player_id].summary

        sm.aggregate_from_text("莉莉听说玩家在铁匠铺问过钢刀盾", source_ref="test:chunk")
        results = sm.retrieve_entities("钢刀盾价格", top_k=3)
        assert any(entity.canonical_name in ("玩家", "刀盾") for entity in results)

        # 持久化后仍能保留实体聚合结果
        reloaded = SemanticMemory(store_path=store_path)
        assert player_id in reloaded.entities
        assert "修复" in reloaded.entities[player_id].summary

        print("  [PASS] test_semantic_memory")


def test_memory_system_lifecycle():
    """测试三层记忆系统的完整生命周期"""
    with tempfile.TemporaryDirectory() as tmpdir:
        config = MemoryConfig(store_dir=tmpdir)
        ms = MemorySystem(config=config, npc_name="铁手", npc_role="铁匠")

        # 开始 episode
        ep_id = ms.begin_episode(task_instruction="与玩家对话")
        assert ep_id.startswith("ep_")

        # 记录对话
        ms.add_conversation_turn(
            player_action="你好",
            npc_response="欢迎你！",
            player_intent="greeting",
            outcome="success",
        )
        ms.add_conversation_turn(
            player_action="我来帮你",
            npc_response="谢谢你！",
            player_intent="help",
            outcome="success",
        )

        # 获取规划上下文
        ctx = ms.get_planning_context("帮助")
        assert "npc_name" in ctx
        assert ctx["npc_name"] == "铁手"
        assert ctx["npc_role"] == "铁匠"

        # 结束 episode
        ms.end_episode(success=True)

        # 验证记忆系统状态
        snapshot = ms.snapshot()
        assert snapshot["npc_name"] == "铁手"
        assert snapshot["episodic_count"] >= 1
        assert len(snapshot["semantic"]["entities"]) >= 2

        ctx_after = ms.get_planning_context("玩家帮助修复工具")
        entity_names = [item["name"] for item in ctx_after["entity_memories"]]
        assert "玩家" in entity_names or "修复工具" in entity_names

        print("  [PASS] test_memory_system_lifecycle")


def test_multi_agent_gossip():
    """测试多智能体信息的 gossip 通信"""
    from brainary_mas.agent.npc_agent import NPCAgent, NPCRole
    from brainary_mas.agent.gossip_protocol import GossipProtocol, GossipMessage, GossipImportance

    gossip = GossipProtocol()
    gossip.register_agent("iron_hand", ["lily", "zhao"])
    gossip.register_agent("lily", ["iron_hand", "zhao", "marcus"])
    gossip.register_agent("zhao", ["lily", "iron_hand"])
    gossip.register_agent("marcus", ["lily"])

    # 发送消息
    msg = GossipMessage(
        sender_id="iron_hand",
        sender_name="铁手",
        content="那个玩家帮了我一个大忙",
        topic="玩家行为",
        importance=GossipImportance.HIGH,
    )
    receivers = gossip.broadcast(msg)
    assert len(receivers) > 0

    # 获取八卦
    gossip_summary = gossip.get_village_gossip_summary("lily")
    assert "铁手" in gossip_summary

    print("  [PASS] test_multi_agent_gossip")


def test_realistic_gossip_delivery():
    """测试真实信息共享：近距离旁听 + 远距离延迟"""
    from brainary_mas.agent.gossip_protocol import (
        GossipProtocol,
        GossipMessage,
        GossipImportance,
        SharingMode,
    )

    gossip = GossipProtocol(sharing_mode=SharingMode.REALISTIC)
    gossip.register_agent("a", ["b", "c"])
    gossip.register_agent("b", ["a"])
    gossip.register_agent("c", ["a"])
    gossip.register_location("a", 0, 0)
    gossip.register_location("b", 1, 0)
    gossip.register_location("c", 8, 0)

    receivers = gossip.broadcast(GossipMessage(
        sender_id="a",
        sender_name="A",
        content="事件E发生了",
        topic="事件E",
        importance=GossipImportance.MEDIUM,
    ))

    assert receivers == ["b"]
    assert "A" in gossip.get_village_gossip_summary("b")
    assert gossip.get_village_gossip_summary("c") == ""

    gossip.advance_turn(10)
    assert "A" in gossip.get_village_gossip_summary("c")

    print("  [PASS] test_realistic_gossip_delivery")


def test_agent_message_protocol():
    """测试结构化 Agent 消息协议"""
    from brainary_mas.agent.message_protocol import AgentMessage, MessageStatus, TaskType

    msg = AgentMessage(
        task_type=TaskType.GOSSIP_SPREAD,
        from_agent="iron_hand",
        to_agent="zhao",
        content={"topic": "修复工具", "summary": "玩家帮助铁手修复工具"},
    ).mark_done()

    data = msg.to_dict()
    assert data["task_type"] == "gossip_spread"
    assert data["from"] == "iron_hand"
    assert data["to"] == "zhao"
    assert data["status"] == MessageStatus.DONE.value
    assert data["content"]["topic"] == "修复工具"

    print("  [PASS] test_agent_message_protocol")


def test_skill_registry_handoff():
    """测试 NPC 能力边界和自然转引"""
    from brainary_mas.agent.skill_registry import boundary_handoff_reply, role_supports

    assert role_supports("旅店老板", "room_price", "单人间多少钱")
    reply = boundary_handoff_reply("铁匠", "单人间多少钱", "room_price")
    assert reply is not None
    assert "莉莉" in reply

    reply2 = boundary_handoff_reply("旅店老板", "钢刀盾多少钱", "equipment_price")
    assert reply2 is not None
    assert "铁手" in reply2

    print("  [PASS] test_skill_registry_handoff")


if __name__ == "__main__":
    print("BrainaryMAS 测试套件")
    print("=" * 50)
    test_working_memory()
    test_episodic_memory()
    test_semantic_memory()
    test_memory_system_lifecycle()
    test_multi_agent_gossip()
    test_realistic_gossip_delivery()
    test_agent_message_protocol()
    test_skill_registry_handoff()
    print()
    print("所有测试通过！")
