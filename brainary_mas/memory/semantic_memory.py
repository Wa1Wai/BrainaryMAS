"""
Semantic Memory — NPC 的"语义记忆"（长期知识）

跨 episode 泛化后的抽象知识：
  ReputationKB    - 玩家声誉
  RelationshipKB  - NPC 关系网络
  TaskSchemaKB    - 对话任务模板
  WorldEventKB    - 世界事件

参考：Brainary_Robot semantic_memory.py
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Tuple


@dataclass
class ReputationEntry:
    player_name: str = "Player"
    trust_level: float = 0.0
    kindness_score: float = 0.0
    reliability_score: float = 0.0
    key_events: List[str] = field(default_factory=list)
    last_interaction: str = ""
    interaction_count: int = 0


@dataclass
class RelationshipEntry:
    npc_id: str
    affinity: float = 0.0
    last_interaction: str = ""
    shared_memories: List[str] = field(default_factory=list)


@dataclass
class TaskSchema:
    task_type: str
    dialogue_patterns: List[str] = field(default_factory=list)
    success_rate: float = 0.0
    total_attempts: int = 0
    successful_attempts: int = 0


@dataclass
class EntityMemory:
    """UnWeaver-inspired 聚合实体记忆"""
    entity_id: str
    canonical_name: str
    entity_type: str = "unknown"
    aliases: List[str] = field(default_factory=list)
    descriptions: List[str] = field(default_factory=list)
    summary: str = ""
    source_refs: List[str] = field(default_factory=list)
    mention_count: int = 0
    last_seen: str = ""
    salience: float = 0.0


class SemanticMemory:
    """NPC 的语义记忆"""

    ENTITY_ALIASES: Dict[str, Tuple[str, str, Tuple[str, ...]]] = {
        "玩家": ("player", "玩家", ("玩家", "旅行者", "冒险者", "客人", "新客人", "小伙子", "你")),
        "铁手": ("npc", "铁手", ("铁手", "铁匠", "村口铁匠")),
        "莉莉": ("npc", "莉莉", ("莉莉", "旅店老板", "老板娘", "老橡树旅店老板")),
        "老赵": ("npc", "老赵", ("老赵", "商人", "摊主", "集市商人")),
        "马库斯": ("npc", "马库斯", ("马库斯", "长老", "村长", "村里长老")),
        "遗忘之村": ("place", "遗忘之村", ("遗忘之村", "村子", "村庄", "这里")),
        "迷雾森林": ("place", "迷雾森林", ("迷雾森林", "林子", "森林")),
        "老橡树旅店": ("place", "老橡树旅店", ("老橡树旅店", "旅店", "客栈")),
        "铁匠铺": ("place", "铁匠铺", ("铁匠铺", "铺子")),
        "集市": ("place", "集市", ("集市", "市场", "摊位")),
        "刀盾": ("item", "刀盾", ("刀盾", "铁刀盾", "钢刀盾", "精金刀盾")),
        "长剑": ("item", "长剑", ("长剑", "剑", "铁长剑", "钢长剑")),
        "房间": ("item", "房间", ("房间", "单人间", "双人间", "家庭房", "套房")),
        "修复工具": ("event", "修复工具", ("修复工具", "修工具", "帮忙修", "帮你修")),
        "任务": ("event", "任务", ("任务", "委托", "活儿", "帮忙")),
    }

    def __init__(self, store_path: Path):
        self.store_path = store_path
        self.reputation: ReputationEntry = ReputationEntry()
        self.relationships: Dict[str, RelationshipEntry] = {}
        self.task_schemas: Dict[str, TaskSchema] = {}
        self.world_events: List[str] = []
        self.entities: Dict[str, EntityMemory] = {}
        self._load()

    def update_reputation(self, delta_trust: float = 0.0, delta_kindness: float = 0.0,
                          delta_reliability: float = 0.0, event: str = ""):
        self.reputation.trust_level = max(-1.0, min(1.0, self.reputation.trust_level + delta_trust))
        self.reputation.kindness_score = max(-1.0, min(1.0, self.reputation.kindness_score + delta_kindness))
        self.reputation.reliability_score = max(-1.0, min(1.0, self.reputation.reliability_score + delta_reliability))
        self.reputation.interaction_count += 1
        if event:
            self.reputation.key_events.append(event)
            self.reputation.last_interaction = event
        self._save()

    def add_relationship(self, npc_id: str, affinity_delta: float = 0.0, memory: str = ""):
        if npc_id not in self.relationships:
            self.relationships[npc_id] = RelationshipEntry(npc_id=npc_id)
        rel = self.relationships[npc_id]
        rel.affinity = max(-1.0, min(1.0, rel.affinity + affinity_delta))
        if memory:
            rel.shared_memories.append(memory)
        self._save()

    def add_task_schema(self, task_type: str, pattern: str = "", success: bool = False):
        if task_type not in self.task_schemas:
            self.task_schemas[task_type] = TaskSchema(task_type=task_type)
        schema = self.task_schemas[task_type]
        schema.total_attempts += 1
        if success:
            schema.successful_attempts += 1
        schema.success_rate = schema.successful_attempts / max(schema.total_attempts, 1)
        if pattern and pattern not in schema.dialogue_patterns:
            schema.dialogue_patterns.append(pattern)
        self._save()

    def add_world_event(self, event: str):
        if event not in self.world_events:
            self.world_events.append(event)
        self.aggregate_from_text(event, source_ref=f"world_event:{len(self.world_events)}", save=False)
        self._save()

    def observe_dialogue_turn(self, player_action: str, npc_response: str,
                              npc_name: str, npc_role: str = "",
                              source_ref: str = ""):
        """把一个对话回合拆成实体描述并聚合到语义记忆。"""
        player_action = self._clean_text(player_action)
        npc_response = self._clean_text(npc_response)
        if player_action:
            self.observe_entity(
                "玩家",
                f"玩家说过：{player_action}",
                entity_type="player",
                source_ref=source_ref,
                salience_delta=0.2,
                save=False,
            )
        if npc_name and npc_response:
            self.observe_entity(
                npc_name,
                f"{npc_role or 'NPC'}回应过：{npc_response}",
                entity_type="npc",
                source_ref=source_ref,
                salience_delta=0.1,
                save=False,
            )
        self.aggregate_from_text(
            " ".join(part for part in (player_action, npc_response) if part),
            source_ref=source_ref,
            save=False,
        )
        self._save()

    def aggregate_from_text(self, text: str, source_ref: str = "", save: bool = True) -> List[str]:
        """
        纯 Python 的实体聚合入口。

        这里不是完整 UnWeaver 实现，而是借鉴其核心思想：从片段中识别实体，
        将同一实体跨片段的描述合并为稳定的 SemanticMemory 条目。
        """
        text = self._clean_text(text)
        if not text:
            return []
        touched: List[str] = []
        for name, entity_type in self._extract_known_entities(text):
            desc = self._description_for_entity(name, text)
            entity_id = self.observe_entity(
                name,
                desc,
                entity_type=entity_type,
                source_ref=source_ref,
                salience_delta=0.05,
                save=False,
            )
            touched.append(entity_id)
        if save and touched:
            self._save()
        return touched

    def observe_entity(self, name: str, description: str, entity_type: str = "unknown",
                       source_ref: str = "", salience_delta: float = 0.1,
                       save: bool = True) -> str:
        """观察到一个实体描述，自动规范化并合并到已有实体。"""
        canonical_name, inferred_type, aliases = self._canonicalize_entity(name, entity_type)
        entity_type = entity_type if entity_type and entity_type != "unknown" else inferred_type
        entity_id = self._entity_id(canonical_name, entity_type)
        if entity_id not in self.entities:
            self.entities[entity_id] = EntityMemory(
                entity_id=entity_id,
                canonical_name=canonical_name,
                entity_type=entity_type,
                aliases=list(aliases),
            )
        entity = self.entities[entity_id]
        for alias in aliases:
            if alias not in entity.aliases:
                entity.aliases.append(alias)

        description = self._clean_description(description)
        if description and description not in entity.descriptions:
            entity.descriptions.append(description)
            entity.descriptions = entity.descriptions[-8:]
        if source_ref and source_ref not in entity.source_refs:
            entity.source_refs.append(source_ref)
            entity.source_refs = entity.source_refs[-12:]
        entity.mention_count += 1
        entity.last_seen = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
        entity.salience = round(min(1.0, entity.salience + salience_delta), 3)
        entity.summary = self._summarize_entity(entity)
        if save:
            self._save()
        return entity_id

    def retrieve_entities(self, query: str, top_k: int = 3) -> List[EntityMemory]:
        """按实体名称、别名、描述和显著性检索聚合实体。"""
        query_norm = self._normalize(query)
        query_terms = self._query_terms(query)
        scored: List[Tuple[float, EntityMemory]] = []
        for entity in self.entities.values():
            haystack = self._normalize(" ".join(
                [entity.canonical_name, entity.summary, " ".join(entity.aliases), " ".join(entity.descriptions)]
            ))
            score = 0.0
            if query_norm and entity.canonical_name and self._normalize(entity.canonical_name) in query_norm:
                score += 4.0
            for alias in entity.aliases:
                alias_norm = self._normalize(alias)
                if alias_norm and (alias_norm in query_norm or alias_norm in haystack):
                    if alias_norm in query_norm:
                        score += 2.0
            score += sum(0.6 for term in query_terms if term and term in haystack)
            score += min(entity.salience, 1.0) * 0.7
            score += min(entity.mention_count, 10) * 0.05
            if score > 0:
                scored.append((score, entity))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [entity for _, entity in scored[:top_k]]

    def get_entity_summary(self, query: str = "", top_k: int = 3) -> str:
        entities = self.retrieve_entities(query, top_k=top_k) if query else list(self.entities.values())[-top_k:]
        lines = []
        for entity in entities:
            if entity.summary:
                lines.append(f"{entity.canonical_name}：{entity.summary}")
        return "\n".join(lines)

    def get_reputation_summary(self) -> str:
        r = self.reputation
        if r.interaction_count == 0:
            return "尚无过往交互记录。"
        trust_desc = "信任" if r.trust_level > 0.3 else "中立" if r.trust_level > -0.3 else "不信任"
        kind_desc = "友善" if r.kindness_score > 0.3 else "中立" if r.kindness_score > -0.3 else "不友善"
        summary = f"玩家 {r.player_name}：{trust_desc}({r.trust_level:.2f})，{kind_desc}({r.kindness_score:.2f})\n"
        if r.key_events:
            summary += "关键事件：\n" + "\n".join(f"  - {e}" for e in r.key_events[-5:])
        return summary

    def snapshot(self) -> Dict[str, Any]:
        return {
            "reputation": asdict(self.reputation),
            "relationships": {k: asdict(v) for k, v in self.relationships.items()},
            "task_schemas": {k: asdict(v) for k, v in self.task_schemas.items()},
            "world_events": self.world_events[-10:],
            "entities": {k: asdict(v) for k, v in self.entities.items()},
        }

    def _save(self):
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "reputation": asdict(self.reputation),
            "relationships": {k: asdict(v) for k, v in self.relationships.items()},
            "task_schemas": {k: asdict(v) for k, v in self.task_schemas.items()},
            "world_events": self.world_events,
            "entities": {k: asdict(v) for k, v in self.entities.items()},
        }
        tmp_path = self.store_path.with_suffix(".tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, self.store_path)

    def _load(self):
        if self.store_path.exists():
            with open(self.store_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                self.reputation = ReputationEntry(**data.get("reputation", {}))
                for k, v in data.get("relationships", {}).items():
                    self.relationships[k] = RelationshipEntry(**v)
                for k, v in data.get("task_schemas", {}).items():
                    self.task_schemas[k] = TaskSchema(**v)
                self.world_events = data.get("world_events", [])
                for k, v in data.get("entities", {}).items():
                    self.entities[k] = EntityMemory(**v)

    @classmethod
    def _clean_text(cls, text: str) -> str:
        return re.sub(r"\s+", " ", str(text or "")).strip()

    @classmethod
    def _clean_description(cls, description: str) -> str:
        text = cls._clean_text(description)
        text = re.sub(r"^[：:，,。.!！?？\s]+", "", text)
        return text[:90]

    @classmethod
    def _normalize(cls, text: str) -> str:
        text = str(text or "").lower()
        text = re.sub(r"\s+", "", text)
        return re.sub(r"[，。！？；：、“”‘’\"'（）()\[\]{}<>《》·,.!?;:\-_/\\|]", "", text)

    @classmethod
    def _canonicalize_entity(cls, name: str, entity_type: str = "unknown") -> Tuple[str, str, Tuple[str, ...]]:
        raw = cls._clean_text(name)
        norm = cls._normalize(raw)
        for _, (known_type, canonical, aliases) in cls.ENTITY_ALIASES.items():
            if norm == cls._normalize(canonical) or any(norm == cls._normalize(alias) for alias in aliases):
                return canonical, entity_type if entity_type and entity_type != "unknown" else known_type, aliases
        return raw, entity_type or "unknown", (raw,)

    @classmethod
    def _entity_id(cls, canonical_name: str, entity_type: str) -> str:
        normalized = cls._normalize(canonical_name) or "unknown"
        return f"{entity_type}:{normalized}"

    @classmethod
    def _extract_known_entities(cls, text: str) -> List[Tuple[str, str]]:
        found: List[Tuple[str, str]] = []
        used = set()
        for _, (entity_type, canonical, aliases) in cls.ENTITY_ALIASES.items():
            if canonical == "玩家":
                aliases = tuple(alias for alias in aliases if alias != "你")
            if any(alias and alias in text for alias in aliases):
                key = (canonical, entity_type)
                if key not in used:
                    found.append(key)
                    used.add(key)
        return found

    @classmethod
    def _description_for_entity(cls, name: str, text: str) -> str:
        sentences = re.split(r"[。！？!?；;]", text)
        matched = [s.strip() for s in sentences if s.strip() and name in s]
        if not matched:
            matched = [s.strip() for s in sentences if s.strip()]
        snippet = matched[0] if matched else text
        return snippet[:90]

    @classmethod
    def _summarize_entity(cls, entity: EntityMemory) -> str:
        if not entity.descriptions:
            return ""
        unique = []
        for desc in entity.descriptions:
            if desc not in unique:
                unique.append(desc)
        selected = unique[-4:]
        return "；".join(selected)[:220]

    @classmethod
    def _query_terms(cls, query: str) -> List[str]:
        normalized = cls._normalize(query)
        terms = set()
        for token in re.findall(r"[a-z0-9]+", normalized):
            if len(token) >= 2:
                terms.add(token)
        chinese = re.findall(r"[\u4e00-\u9fff]", normalized)
        stop_chars = set("的了呢吗啊呀吧我你他她它是在有和就都很也这那")
        chars = [ch for ch in chinese if ch not in stop_chars]
        terms.update(chars)
        for i in range(max(0, len(chinese) - 1)):
            gram = "".join(chinese[i:i + 2])
            if not any(ch in stop_chars for ch in gram):
                terms.add(gram)
        return list(terms)
