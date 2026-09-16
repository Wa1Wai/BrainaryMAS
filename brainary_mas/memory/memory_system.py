"""
MemorySystem — 三层记忆系统的统一入口

整合 Working - Episodic - Semantic Memory
管理 episode 生命周期和记忆泛化。

参考：Brainary_Robot EmbodiedManipulationMemorySystem
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from brainary_mas.memory.config import MemoryConfig
from brainary_mas.memory.working_memory import WorkingMemory
from brainary_mas.memory.episodic_memory import EpisodeRecord, EpisodicMemory, StepRecord
from brainary_mas.memory.semantic_memory import SemanticMemory


class MemorySystem:
    """三层记忆系统统一入口"""

    def __init__(self, config: Optional[MemoryConfig] = None,
                 npc_name: str = "", npc_role: str = ""):
        self.config = config or MemoryConfig(npc_name=npc_name, npc_role=npc_role)
        store = self.config.get_store_dir() / npc_name
        store.mkdir(parents=True, exist_ok=True)

        self.working = WorkingMemory(self.config)
        self.episodic = EpisodicMemory(
            store_path=store / "episodes.jsonl",
            max_episodes=self.config.episodic_max_episodes,
            decay_rate=self.config.activation_decay_rate,
            access_boost=self.config.activation_access_boost,
            prune_threshold=self.config.activation_prune_threshold,
            min_activation_retrieval=self.config.activation_min_retrieval,
        )
        self.semantic = SemanticMemory(store_path=store / "semantic_kb.json")

        self._episode_id: str = ""
        self._episode_start_time: float = 0.0
        self._episode_scene: str = ""
        self._episodes_since_generalize: int = 0
        self._pending_generalization: List[EpisodeRecord] = []
        self.npc_name = npc_name
        self.npc_role = npc_role

    def begin_episode(self, task_instruction: str = "", scene: str = "") -> str:
        self._episode_id = f"ep_{uuid.uuid4().hex[:8]}"
        self._episode_start_time = time.time()
        self._episode_scene = scene
        self.working.clear_episode()
        self.working.episode_id = self._episode_id
        self.working.set_goal(task_instruction)
        return self._episode_id

    def add_player_action(self, action: str, intent: str = ""):
        self.working.episode_step += 1
        self.working.add_observation("player_action", {"action": action, "intent": intent})

    def add_npc_response(self, response: str):
        self.working.add_utterance(self.npc_name, response)

    def add_conversation_turn(self, player_action: str, npc_response: str,
                              player_intent: str = "", outcome: str = "", importance: float = 0.5):
        self.working.episode_step += 1
        self.working.add_observation("conversation_turn", {
            "player_action": player_action, "player_intent": player_intent,
            "npc_response": npc_response, "outcome": outcome,
        })

    def end_episode(self, success: bool = False) -> str:
        # 空 episode 保护：如果没有对话步骤，不保存
        observations = self.working.get_recent_observations(50)
        has_conversation = any(
            obs.get("type") == "conversation_turn" for obs in observations
        )
        if not has_conversation:
            ep_id = self._episode_id
            self.working.clear_episode()
            self._episode_id = ""
            self._episode_scene = ""
            return ep_id

        snapshot = self.working.snapshot()
        record = EpisodeRecord(
            episode_id=self._episode_id, npc_name=self.npc_name,
            task_instruction=str(snapshot.get("active_goal", "")),
            scene=self._episode_scene,
            success=success, start_time=self._episode_start_time, end_time=time.time(),
        )
        for i, obs in enumerate(observations):
            if obs.get("type") != "conversation_turn":
                continue
            content = obs.get("content", {})
            if isinstance(content, dict):
                record.steps.append(StepRecord(
                    step=i,
                    player_action=content.get("player_action", ""),
                    npc_response=content.get("npc_response", ""),
                    player_intent=content.get("player_intent", ""),
                    outcome=content.get("outcome", ""),
                    importance=0.5,
                ))

        # 生成对话摘要：提取关键对话内容
        if record.steps:
            parts = []
            for s in record.steps[-3:]:  # 最多取最近3轮
                player_text = (s.player_action or "")[:40]
                npc_text = (s.npc_response or "")[:40]
                if player_text or npc_text:
                    parts.append(f"玩家:{player_text}→{self.npc_name}:{npc_text}")
            record.conversation_summary = "；".join(parts)

        self.episodic.save_episode(record)
        self._aggregate_episode_entities(record)
        self._pending_generalization.append(record)
        self._episodes_since_generalize += 1
        if (self.config.auto_consolidate_on_episode_end
                and self._episodes_since_generalize >= self.config.episodic_generalize_every_n):
            self._generalize()
        ep_id = self._episode_id
        self.working.clear_episode()
        self._episode_id = ""
        self._episode_scene = ""
        return ep_id

    def retrieve_relevant_memories(self, query: str, top_k: int = 3) -> Dict[str, Any]:
        episodes = self.episodic.retrieve(query, top_k=top_k)
        # 显式提交访问计数（retrieve 本身不再有副作用）
        if episodes:
            self.episodic.commit_access([ep.episode_id for ep in episodes])
        return {
            "episodes": episodes,
            "reputation": self.semantic.get_reputation_summary(),
            "entity_memories": [
                {"name": entity.canonical_name,
                 "type": entity.entity_type,
                 "summary": entity.summary,
                 "mentions": entity.mention_count,
                 "salience": entity.salience}
                for entity in self.semantic.retrieve_entities(query, top_k=top_k)
            ],
            "world_events": self.semantic.world_events[-3:],
            "current_mood": self.working.npc_mood.content,
        }

    def get_planning_context(self, query: str = "") -> Dict[str, Any]:
        memories = self.retrieve_relevant_memories(query)
        recent_conv = self.working.get_recent_conversation(5)
        return {
            "npc_name": self.npc_name,
            "npc_role": self.npc_role,
            "current_goal": self.working.active_goal.content,
            "current_mood": self.working.npc_mood.content,
            "recent_conversation": recent_conv,
            "episodic_memories": [
                {"summary": ep.conversation_summary or ep.task_instruction[:50],
                 "success": ep.success, "activation": round(ep.activation, 3)}
                for ep in memories.get("episodes", [])
            ],
            "reputation": memories.get("reputation", ""),
            "entity_memories": memories.get("entity_memories", []),
            "world_events": memories.get("world_events", []),
        }

    def _aggregate_episode_entities(self, record: EpisodeRecord):
        """把 episode 片段聚合为每个 NPC 私有的实体语义记忆。"""
        if record.task_instruction:
            self.semantic.aggregate_from_text(
                record.task_instruction,
                source_ref=f"{record.episode_id}:goal",
                save=False,
            )
        self.semantic.observe_entity(
            self.npc_name,
            f"{self.npc_role or 'NPC'}与玩家有过对话",
            entity_type="npc",
            source_ref=f"{record.episode_id}:self",
            salience_delta=0.05,
            save=False,
        )
        for step in record.steps:
            self.semantic.observe_dialogue_turn(
                player_action=step.player_action,
                npc_response=step.npc_response,
                npc_name=self.npc_name,
                npc_role=self.npc_role,
                source_ref=f"{record.episode_id}:step{step.step}",
            )

    def _generalize(self):
        for record in self._pending_generalization:
            if record.abstracted:
                continue
            if record.success:
                self.semantic.update_reputation(delta_trust=0.1, delta_kindness=0.05,
                                                event=f"完成任务: {record.task_instruction}")
            else:
                self.semantic.update_reputation(delta_trust=-0.05,
                                                event=f"未完成任务: {record.task_instruction}")
            task_type = record.scene or "general_conversation"
            self.semantic.add_task_schema(task_type=task_type,
                                          pattern=record.task_instruction[:100] if record.task_instruction else "",
                                          success=record.success)
            record.abstracted = True
        self._pending_generalization.clear()
        self._episodes_since_generalize = 0
        self.episodic.prune()

    def snapshot(self) -> Dict[str, Any]:
        return {"npc_name": self.npc_name, "npc_role": self.npc_role,
                "working": self.working.snapshot(),
                "episodic_count": len(self.episodic),
                "semantic": self.semantic.snapshot(),
                "episodes_since_generalize": self._episodes_since_generalize}
