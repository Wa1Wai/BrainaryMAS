"""
GossipProtocol — 多智能体通信协议

NPC 之间的信息分享机制（gossip protocol）。
实现了 Agent 通信的核心特征：信息传递、关系影响、知识扩散。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
import time
from typing import Dict, List, Tuple

from brainary_mas.config.settings import get_gossip_settings


class GossipImportance(Enum):
    LOW = 1      # 日常闲聊
    MEDIUM = 2   # 重要新闻
    HIGH = 3     # 紧急事件
    CRITICAL = 4 # 威胁村庄安全的事件


class SharingMode(Enum):
    """NPC 信息共享模式"""
    ABSTRACT = "abstract"      # 抽象模式：沿社交网络立即传播
    REALISTIC = "realistic"    # 真实模式：近距离旁听 + 远距离延迟传播


class LocationType(Enum):
    """位置类型 — 影响真实传播的速度和范围"""
    MARKETPLACE = "marketplace"    # 集市：人流量大，消息扩散快，听见半径 x1.5
    MEETING_HALL = "meeting_hall"  # 议事厅：半公开，听见半径 x1.2
    OUTDOOR = "outdoor"            # 户外：正常听见半径
    PRIVATE = "private"            # 私人空间（旅店房间等）：听见半径 x0.5
    ISOLATED = "isolated"          # 偏僻位置：听见半径 x0.3，延迟翻倍


class GossipPersonality(Enum):
    """NPC 的八卦性格 — 决定其作为接收者时二次传播的概率"""
    GOSSIPY = "gossipy"        # 大嘴巴：80% 概率二次传播
    NORMAL = "normal"          # 普通人：30% 概率二次传播
    CAUTIOUS = "cautious"      # 谨慎：10% 概率，只传给信任的人
    SILENT = "silent"          # 守口如瓶：不二次传播


@dataclass
class GossipMessage:
    """八卦消息"""
    sender_id: str
    sender_name: str
    content: str
    topic: str
    receiver_id: str = ""
    importance: GossipImportance = GossipImportance.MEDIUM
    truth_level: float = 1.0    # 1.0 = 完全真实，0.0 = 完全失真
    spread_count: int = 0       # 传播次数，越传越失真
    timestamp: float = 0.0


@dataclass
class PendingGossip:
    """真实传播模式下的延迟消息"""
    deliver_at_turn: int
    receiver_id: str
    message: GossipMessage
    reason: str


class GossipProtocol:
    """多智能体八卦通信协议"""

    def __init__(self, sharing_mode: SharingMode | str = SharingMode.ABSTRACT):
        if isinstance(sharing_mode, str):
            sharing_mode = SharingMode(sharing_mode)
        self.sharing_mode = sharing_mode
        self._messages: List[GossipMessage] = []
        self._agent_networks: Dict[str, List[str]] = {}  # agent -> [connected agents]
        self._agent_locations: Dict[str, Tuple[float, float]] = {}
        self._location_types: Dict[str, LocationType] = {}
        self._social_affinities: Dict[Tuple[str, str], float] = {}  # (a,b) -> 0.0~1.0
        self._gossip_personalities: Dict[str, GossipPersonality] = {}
        self._pending: List[PendingGossip] = []
        self.current_turn: int = 0
        # 传播半径与待投递消息过期轮数改为读取 config.yaml 的 gossip 段，
        # 未配置时使用与旧版本一致的内置默认值。
        gossip_cfg = get_gossip_settings()
        self.hearing_radius: float = float(gossip_cfg.get("hearing_radius", 1.6))
        self.max_pending_age: int = int(gossip_cfg.get("max_pending_age", 12))  # 超过此 turn 数的待投递消息自动过期遗忘

    def register_agent(self, agent_id: str, connected_ids: List[str]):
        """注册 Agent 及其社交网络连接"""
        self._agent_networks[agent_id] = connected_ids

    def set_mode(self, sharing_mode: SharingMode | str):
        if isinstance(sharing_mode, str):
            sharing_mode = SharingMode(sharing_mode)
        self.sharing_mode = sharing_mode

    def register_location(self, agent_id: str, x: float, y: float,
                          location_type: LocationType = LocationType.OUTDOOR):
        """注册 Agent 在场景中的抽象坐标，用于真实传播模式"""
        self._agent_locations[agent_id] = (float(x), float(y))
        self._location_types[agent_id] = location_type

    def register_social_affinity(self, a: str, b: str, strength: float):
        """注册两个 Agent 之间的社交亲密度 (0.0=陌生人, 1.0=挚友)
        亲密度越高，延迟越短，二次传播概率越高"""
        strength = max(0.0, min(1.0, float(strength)))
        self._social_affinities[(a, b)] = strength
        self._social_affinities[(b, a)] = strength

    def register_gossip_personality(self, agent_id: str, personality: GossipPersonality):
        """注册 NPC 的八卦性格，决定其接收消息后二次传播的概率"""
        self._gossip_personalities[agent_id] = personality

    def _get_location_multiplier(self, agent_id: str) -> float:
        """位置类型对听见半径的倍数"""
        lt = self._location_types.get(agent_id, LocationType.OUTDOOR)
        return {
            LocationType.MARKETPLACE: 1.5,
            LocationType.MEETING_HALL: 1.2,
            LocationType.OUTDOOR: 1.0,
            LocationType.PRIVATE: 0.5,
            LocationType.ISOLATED: 0.3,
        }[lt]

    def _get_location_delay_penalty(self, agent_id: str) -> int:
        """位置类型对延迟的额外惩罚 turn 数"""
        lt = self._location_types.get(agent_id, LocationType.OUTDOOR)
        return {
            LocationType.MARKETPLACE: 0,
            LocationType.MEETING_HALL: 0,
            LocationType.OUTDOOR: 0,
            LocationType.PRIVATE: 1,
            LocationType.ISOLATED: 2,
        }[lt]

    def _social_affinity(self, a: str, b: str) -> float:
        """返回两个 Agent 之间的社交亲密度，默认 0.3（普通村民）"""
        return self._social_affinities.get((a, b), 0.3)

    def _should_secondhand_spread(self, agent_id: str, affinity: float) -> bool:
        """根据 NPC 八卦性格和与发送者的亲密度，判断是否二次传播"""
        import random
        personality = self._gossip_personalities.get(agent_id, GossipPersonality.NORMAL)
        base_chance = {
            GossipPersonality.GOSSIPY: 0.8,
            GossipPersonality.NORMAL: 0.3,
            GossipPersonality.CAUTIOUS: 0.1,
            GossipPersonality.SILENT: 0.0,
        }[personality]
        # 亲密度对谨慎型 NPC 有加成
        if personality == GossipPersonality.CAUTIOUS:
            base_chance += affinity * 0.3
        return random.random() < base_chance

    def broadcast(self, message: GossipMessage) -> List[str]:
        """广播消息给发送者的社交网络"""
        message.timestamp = message.timestamp or time.time()
        if self.sharing_mode == SharingMode.REALISTIC:
            return self.broadcast_realistic(message)

        receivers = self._agent_networks.get(message.sender_id, [])
        self._messages.append(message)

        propagated = []
        for receiver_id in receivers:
            if self._propagate(message, receiver_id):
                propagated.append(receiver_id)
        return propagated

    def broadcast_realistic(self, message: GossipMessage) -> List[str]:
        """真实传播：近距离立即旁听，远距离按 turn 延迟投递
        增强项：位置类型调整听见半径、社交亲密度缩短延迟、二次传播链"""
        self._messages.append(message)
        immediate_receivers: List[str] = []
        sender_id = message.sender_id
        sender_location = self._agent_locations.get(sender_id)
        sender_loc_type = self._location_types.get(sender_id, LocationType.OUTDOOR)

        for receiver_id in self._agent_networks.get(sender_id, []):
            if receiver_id == sender_id:
                continue
            distance = self.distance(sender_id, receiver_id)
            # 接收者的位置类型决定有效听见半径
            receiver_mult = self._get_location_multiplier(receiver_id)
            effective_radius = self.hearing_radius * receiver_mult

            if sender_location and distance <= effective_radius:
                reason = "nearby_overheard"
                if receiver_mult > 1.0:
                    reason = "marketplace_heard" if receiver_mult >= 1.5 else "hall_heard"
                elif receiver_mult < 0.5:
                    reason = "muffled_heard"
                if self._propagate(message, receiver_id, reason=reason):
                    immediate_receivers.append(receiver_id)
            else:
                affinity = self._social_affinity(sender_id, receiver_id)
                loc_penalty = self._get_location_delay_penalty(receiver_id)
                # 亲密度直接减去延迟 turns，最少 1 turn
                delay = max(1, self._delay_turns(message.importance, distance) + loc_penalty - int(affinity * 2))
                queued_msg = self._copy_for_receiver(message, receiver_id=receiver_id)
                self._pending.append(PendingGossip(
                    deliver_at_turn=self.current_turn + delay,
                    receiver_id=receiver_id,
                    message=queued_msg,
                    reason=f"social_delayed_affinity_{affinity:.1f}",
                ))

        # 立即旁听者也参与二次传播：根据八卦性格决定是否传给更远的社交圈
        for receiver_id in immediate_receivers:
            affinity = self._social_affinity(receiver_id, sender_id)
            if not self._should_secondhand_spread(receiver_id, affinity):
                continue
            second_msg = self._copy_for_receiver(message)
            second_msg.sender_id = receiver_id
            second_msg.sender_name = receiver_id  # gossip 层不知道名字，由 agent_manager 查表替换
            for next_id in self._agent_networks.get(receiver_id, []):
                if next_id == sender_id or next_id == receiver_id or next_id in immediate_receivers:
                    continue
                dist = self.distance(receiver_id, next_id)
                next_mult = self._get_location_multiplier(next_id)
                if dist <= self.hearing_radius * next_mult:
                    # 二次传播仍在听觉范围内，立即送达
                    self._propagate(second_msg, next_id, reason="secondhand_immediate")
                else:
                    delay = max(1, self._delay_turns(message.importance, dist))
                    self._pending.append(PendingGossip(
                        deliver_at_turn=self.current_turn + delay,
                        receiver_id=next_id,
                        message=self._copy_for_receiver(second_msg, receiver_id=next_id),
                        reason="secondhand_gossip",
                    ))

        return immediate_receivers

    def _propagate(self, message: GossipMessage, receiver_id: str,
                   reason: str = "abstract_broadcast") -> bool:
        """将消息传播给特定接收者"""
        new_msg = self._copy_for_receiver(message, receiver_id=receiver_id)
        self._messages.append(new_msg)
        return True

    def _copy_for_receiver(self, message: GossipMessage, receiver_id: str = "") -> GossipMessage:
        return GossipMessage(
            sender_id=message.sender_id,
            sender_name=message.sender_name,
            content=message.content,
            topic=message.topic,
            receiver_id=receiver_id,
            importance=message.importance,
            truth_level=message.truth_level * 0.9,
            spread_count=message.spread_count + 1,
            timestamp=time.time(),
        )

    def advance_turn(self, steps: int = 1) -> List[PendingGossip]:
        """推进场景时间，返回本轮送达的延迟消息，并处理过期遗忘"""
        self.current_turn += max(1, int(steps))
        # 过期遗忘：超过 max_pending_age 的待投递消息被丢弃
        stale = [item for item in self._pending
                 if item.deliver_at_turn + self.max_pending_age <= self.current_turn]
        self._pending = [item for item in self._pending
                         if item.deliver_at_turn + self.max_pending_age > self.current_turn]
        for item in stale:
            self._messages.append(GossipMessage(
                sender_id=item.message.sender_id,
                sender_name=item.message.sender_name,
                content=f"[已遗忘] {item.message.content[:30]}...",
                topic=item.message.topic,
                receiver_id=item.receiver_id,
                importance=GossipImportance.LOW,
                truth_level=0.0,
            ))
        due = [item for item in self._pending if item.deliver_at_turn <= self.current_turn]
        self._pending = [item for item in self._pending if item.deliver_at_turn > self.current_turn]
        for item in due:
            self._messages.append(item.message)
            # 二次传播：接收者收到消息后，根据自己的八卦性格决定是否二次传播
            receiver = item.receiver_id
            sender = item.message.sender_id
            affinity = self._social_affinity(receiver, sender)
            if self._should_secondhand_spread(receiver, affinity):
                second_msg = self._copy_for_receiver(item.message)
                second_msg.sender_id = receiver
                # 使用 receiver 的 ID 作为 sender_name 的回退（gossip 协议层不知道名字，
                # 投递时由 agent_manager 查表替换为真实名字）
                second_msg.sender_name = receiver
                # 二次传播给接收者自己的社交圈（排除原始发送者）
                for next_id in self._agent_networks.get(receiver, []):
                    if next_id == sender or next_id == receiver:
                        continue
                    dist = self.distance(receiver, next_id)
                    delay = max(1, self._delay_turns(item.message.importance, dist))
                    self._pending.append(PendingGossip(
                        deliver_at_turn=self.current_turn + delay,
                        receiver_id=next_id,
                        message=self._copy_for_receiver(second_msg, receiver_id=next_id),
                        reason="secondhand_gossip",
                    ))
        return due

    def distance(self, a: str, b: str) -> float:
        loc_a = self._agent_locations.get(a)
        loc_b = self._agent_locations.get(b)
        if not loc_a or not loc_b:
            return float("inf")
        return math.dist(loc_a, loc_b)

    def _delay_turns(self, importance: GossipImportance, distance: float) -> int:
        base = {
            GossipImportance.CRITICAL: 1,
            GossipImportance.HIGH: 1,
            GossipImportance.MEDIUM: 2,
            GossipImportance.LOW: 3,
        }[importance]
        if distance == float("inf"):
            return base + 1
        return base + max(0, int(distance // 3))

    def get_relevant_gossip(self, agent_id: str, topic: str,
                            max_age: int = 10) -> List[GossipMessage]:
        """获取 Agent 可能听到的相关八卦"""
        relevant = []
        for msg in self._messages:
            if self.sharing_mode == SharingMode.REALISTIC and msg.receiver_id != agent_id:
                continue
            if (msg.topic == topic
                    and len(self._messages) - self._messages.index(msg) <= max_age):
                # 检查是否在社交网络中
                network = self._agent_networks.get(agent_id, [])
                if msg.sender_id in network or msg.sender_id == agent_id:
                    relevant.append(msg)
        return relevant[-5:]  # 最多返回最近5条

    def get_village_gossip_summary(self, agent_id: str) -> str:
        """获取 Agent 从 gossip 中知道的村庄新闻摘要"""
        network = self._agent_networks.get(agent_id, [])
        heard_messages = []
        for msg in self._messages:
            if self.sharing_mode == SharingMode.REALISTIC:
                if msg.receiver_id == agent_id:
                    heard_messages.append(msg)
                continue
            if msg.sender_id in network:
                heard_messages.append(msg)

        if not heard_messages:
            return ""

        # 按重要性分组
        high_importance = [m for m in heard_messages
                          if m.importance in (GossipImportance.HIGH, GossipImportance.CRITICAL)]
        if high_importance:
            top = max(high_importance, key=lambda m: m.importance.value)
            return f"[重要消息] {top.sender_name}说：{self._shorten(top.content)}"

        # 返回最近的消息
        recent = heard_messages[-1]
        return f"[闲聊] {recent.sender_name}提到：{self._shorten(recent.content)}"

    def get_pending_summary(self) -> List[Dict[str, object]]:
        return [
            {
                "receiver_id": item.receiver_id,
                "topic": item.message.topic,
                "deliver_at_turn": item.deliver_at_turn,
                "reason": item.reason,
            }
            for item in self._pending
        ]

    @staticmethod
    def _shorten(text: str, limit: int = 50) -> str:
        text = str(text).strip()
        if len(text) <= limit:
            return text
        return text[:limit].rstrip() + "..."

    def reset(self):
        """重置所有消息"""
        self._messages.clear()
        self._agent_networks.clear()
        self._agent_locations.clear()
        self._location_types.clear()
        self._social_affinities.clear()
        self._gossip_personalities.clear()
        self._pending.clear()
        self.current_turn = 0
