"""
AgentManager — 多智能体管理器

管理所有 NPC Agent 的创建、通信、和全局状态协调。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from brainary_mas.agent.npc_agent import NPCAgent, NPCRole
from brainary_mas.agent.gossip_protocol import (
    GossipProtocol,
    GossipImportance,
    GossipMessage,
    SharingMode,
)
from brainary_mas.agent.message_protocol import AgentMessage, MessageStatus, TaskType


# ── Player sentiment analysis for mood & trust updates ──
POSITIVE_KEYWORDS = (
    "谢谢", "感谢", "帮忙", "帮你", "帮您", "帮忙修", "我来帮", "愿意帮",
    "好的", "行", "可以", "没问题", "包在我身上", "交给我",
    "你好", "您好", "辛苦了", "多谢",
)
NEGATIVE_KEYWORDS = (
    "滚", "笨", "蠢", "丑", "讨厌", "烦", "吵", "别废话",
    "不帮", "不想帮", "凭什么", "懒得", "没空", "没兴趣",
    "骗子", "黑心", "奸商", "坑人", "太贵", "抢钱",
)
GRATITUDE_KEYWORDS = (
    "谢谢", "感谢", "多谢", "辛苦了", "劳烦", "费心",
)
HELP_OFFER_KEYWORDS = (
    "帮忙", "帮你", "帮您", "我来帮", "愿意帮", "帮忙修",
    "交给我", "包在我", "我来修", "帮你修", "帮你拿",
)
THREAT_KEYWORDS = (
    "威胁", "打你", "揍你", "别逼我", "给我小心点",
)


def _analyze_player_sentiment(player_input: str) -> str:
    """Analyze player input sentiment. Returns: positive / negative / neutral."""
    text = player_input.strip()
    if any(k in text for k in NEGATIVE_KEYWORDS):
        return "negative"
    if any(k in text for k in POSITIVE_KEYWORDS):
        return "positive"
    return "neutral"


def _update_npc_mood(agent: NPCAgent, player_input: str, sentiment: str):
    """Update NPC mood based on player input sentiment."""
    current = agent.memory.working.npc_mood.content
    text = player_input.strip()

    if any(k in text for k in HELP_OFFER_KEYWORDS):
        agent.memory.working.set_mood("感激")
        return
    if any(k in text for k in GRATITUDE_KEYWORDS):
        agent.memory.working.set_mood("高兴")
        return
    if any(k in text for k in THREAT_KEYWORDS):
        agent.memory.working.set_mood("警惕")
        return
    if sentiment == "negative":
        agent.memory.working.set_mood("警惕")
        return
    if sentiment == "positive" and current == "警惕":
        agent.memory.working.set_mood("平静")
        return


class AgentManager:
    """多智能体管理器"""

    def __init__(self, sharing_mode: SharingMode | str = SharingMode.ABSTRACT):
        self.agents: Dict[str, NPCAgent] = {}
        self.gossip = GossipProtocol(sharing_mode=sharing_mode)
        self._interaction_log: List[Dict[str, Any]] = []
        self._message_log: List[Dict[str, Any]] = []

    def add_agent(self, npc_id: str, name: str, role: NPCRole,
                  connections: Optional[List[str]] = None,
                  location: Optional[tuple[float, float]] = None,
                  store_dir: str = "",
                  use_llm: bool = False) -> NPCAgent:
        """添加一个新的 NPC Agent"""
        agent = NPCAgent(npc_id=npc_id, name=name, role=role, store_dir=store_dir, use_llm=use_llm)
        self.agents[npc_id] = agent

        # 注册社交网络
        self.gossip.register_agent(npc_id, connections or [])
        if location:
            self.gossip.register_location(npc_id, location[0], location[1])
        return agent

    def get_agent(self, npc_id: str) -> Optional[NPCAgent]:
        return self.agents.get(npc_id)

    def get_all_agents(self) -> List[NPCAgent]:
        return list(self.agents.values())

    def player_interact(self, npc_id: str, player_input: str,
                        use_brainary: bool = True,
                        use_llm: bool = None,
                        response_override: Optional[str] = None) -> Dict[str, Any]:
        """玩家与指定 NPC 交互。返回包含 reply 和 mood 的字典。"""
        agent = self.agents.get(npc_id)
        if not agent:
            return {"reply": "没有找到这个 NPC。", "mood": ""}

        if not agent.is_active:
            return {"reply": f"{agent.name}现在不想说话。", "mood": ""}

        inbound = AgentMessage(
            task_type=TaskType.PLAYER_DIALOGUE,
            from_agent="player",
            to_agent=npc_id,
            content={"text": player_input, "use_brainary": use_brainary},
        ).mark_done()
        self._message_log.append(inbound.to_dict())

        # Agent 决策与回应
        if use_llm is not None:
            agent.use_llm = use_llm
        if use_brainary:
            # Agent 感知，并把玩家输入放进工作记忆，供 LLM 查看最近上下文。
            agent.perceive(player_input)
            # 先记下玩家说的话（让LLM能看到对话历史）
            agent.memory.working.add_utterance("玩家", player_input)
            # 情感分析：实时更新 NPC 情绪和信任度
            sentiment = _analyze_player_sentiment(player_input)
            _update_npc_mood(agent, player_input, sentiment)
            if use_brainary:
                if sentiment == "positive":
                    agent.memory.semantic.update_reputation(
                        delta_trust=0.03, delta_kindness=0.05,
                        event=f"玩家表现友善: {player_input[:30]}",
                    )
                elif sentiment == "negative":
                    agent.memory.semantic.update_reputation(
                        delta_trust=-0.05, delta_kindness=-0.03,
                        event=f"玩家表现不友善: {player_input[:30]}",
                    )
                else:
                    agent.memory.semantic.update_reputation(
                        delta_trust=0.01,
                        event=f"普通交互: {player_input[:30]}",
                    )
            response = response_override or agent.respond_brainary(player_input)
        else:
            agent.perceive(player_input)
            response = response_override or agent.respond_baseline(player_input)

        agent.memory.add_npc_response(response)
        if use_brainary:
            agent.memory.add_conversation_turn(
                player_action=player_input,
                npc_response=response,
                player_intent="dialogue",
                outcome="success",
            )

        outbound = AgentMessage(
            task_type=TaskType.NPC_RESPONSE,
            from_agent=npc_id,
            to_agent="player",
            content={"text": response},
            status=MessageStatus.DONE,
        )
        self._message_log.append(outbound.to_dict())

        # 记录交互
        self._interaction_log.append({
            "npc_id": npc_id,
            "npc_name": agent.name,
            "player_input": player_input,
            "response": response,
            "use_brainary": use_brainary,
            "episode_id": agent.memory._episode_id,
        })

        if use_brainary:
            self.process_pending_gossip()

        mood = agent.memory.working.npc_mood.content
        return {"reply": response, "mood": mood}

    def trigger_gossip(self, sender_id: str, topic: str,
                       importance: GossipImportance = GossipImportance.MEDIUM,
                       event_summary: str = ""):
        """触发 NPC 向社交网络传播信息"""
        sender = self.agents.get(sender_id)
        if not sender:
            return []

        # 检索 sender 关于这个话题的记忆
        memories = sender.memory.episodic.retrieve(topic, top_k=1)
        if not memories and not event_summary:
            return []
        summary = event_summary or memories[0].task_instruction

        # 创建八卦消息
        message = GossipMessage(
            sender_id=sender_id,
            sender_name=sender.name,
            content=f"关于{topic}的事: {summary}",
            topic=topic,
            importance=importance,
        )

        # 广播
        receivers = self.gossip.broadcast(message)

        # 接收者更新语义记忆
        for receiver_id in receivers:
            receiver = self.agents.get(receiver_id)
            if receiver:
                self._deliver_gossip_to_memory(
                    receiver_id=receiver_id,
                    sender_id=sender_id,
                    sender_name=sender.name,
                    topic=topic,
                    content=message.content,
                    importance=importance,
                    delivery_reason=(
                        "nearby_overheard"
                        if self.gossip.sharing_mode == SharingMode.REALISTIC
                        else "abstract_broadcast"
                    ),
                )

        self._interaction_log.append({
            "type": "gossip",
            "sender": sender.name,
            "topic": topic,
            "receivers": [self.agents.get(rid).name for rid in receivers if self.agents.get(rid)],
        })

        return receivers

    def process_pending_gossip(self) -> List[Dict[str, Any]]:
        """推进真实传播时间，把到期 gossip 写入接收者语义记忆"""
        due_items = self.gossip.advance_turn()
        delivered = []
        for item in due_items:
            msg = item.message
            receiver = self.agents.get(item.receiver_id)
            if not receiver:
                continue
            # 优先使用 agent 真实名字，回退到消息中的 sender_name
            sender = self.agents.get(msg.sender_id)
            sender_name = sender.name if sender else (msg.sender_name or msg.sender_id)
            self._deliver_gossip_to_memory(
                receiver_id=item.receiver_id,
                sender_id=msg.sender_id,
                sender_name=sender_name,
                topic=msg.topic,
                content=msg.content,
                importance=msg.importance,
                delivery_reason=item.reason,
            )
            delivered.append({
                "receiver_id": item.receiver_id,
                "receiver_name": receiver.name,
                "topic": msg.topic,
                "reason": item.reason,
            })
        return delivered

    def _deliver_gossip_to_memory(self, receiver_id: str, sender_id: str,
                                  sender_name: str, topic: str, content: str,
                                  importance: GossipImportance,
                                  delivery_reason: str):
        receiver = self.agents.get(receiver_id)
        if not receiver:
            return
        receiver.memory.semantic.add_world_event(
            f"从{sender_name}听说: {content[:50]}"
        )
        receiver.memory.semantic.add_relationship(
            sender_id, affinity_delta=0.02
        )
        self._message_log.append(AgentMessage(
            task_type=TaskType.GOSSIP_SPREAD,
            from_agent=sender_id,
            to_agent=receiver_id,
            content={
                "topic": topic,
                "summary": content,
                "importance": importance.name.lower(),
                "delivery_reason": delivery_reason,
                "sharing_mode": self.gossip.sharing_mode.value,
            },
            status=MessageStatus.DONE,
        ).to_dict())

    def end_all_episodes(self, success: bool = True):
        """结束所有 Agent 的当前 episode"""
        for agent in self.agents.values():
            if agent.memory._episode_id:
                agent.memory.end_episode(success=success)

    def get_village_status(self) -> Dict[str, Any]:
        """获取整个村庄的状态"""
        status = {}
        for npc_id, agent in self.agents.items():
            mem = agent.memory
            status[npc_id] = {
                "name": agent.name,
                "role": agent.role.value,
                "title": agent.profile["title"],
                "mood": mem.working.npc_mood.content,
                "total_interactions": agent.total_interactions,
                "episodic_count": len(mem.episodic),
                "reputation_trust": round(mem.semantic.reputation.trust_level, 2),
                "reputation_kindness": round(mem.semantic.reputation.kindness_score, 2),
                "entity_count": len(mem.semantic.entities),
            }
        return status

    def get_interaction_log(self) -> List[Dict[str, Any]]:
        return self._interaction_log

    def get_message_log(self) -> List[Dict[str, Any]]:
        return self._message_log

    def get_pending_gossip(self) -> List[Dict[str, object]]:
        return self.gossip.get_pending_summary()

    def get_gossip_summary(self, npc_id: str) -> str:
        return self.gossip.get_village_gossip_summary(npc_id)

    def reset_all(self):
        """重置所有 Agent 和通信"""
        self.agents.clear()
        self.gossip.reset()
        self._interaction_log.clear()
        self._message_log.clear()
