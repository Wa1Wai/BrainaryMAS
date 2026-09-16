"""
Episodic Memory — NPC 的"情景记忆"

持久化记录 NPC 与玩家过去的完整对话历史，支持按激活度检索。
激活度模型（ACT-R Base-Level Learning）：
  activation = initial_score * exp(-decay_rate * age) + log1p(access_count) * access_boost

参考：Brainary_Robot episodic_memory.py
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List


@dataclass
class StepRecord:
    """单步对话记录"""
    step: int
    player_action: str
    npc_response: str
    player_intent: str = ""
    outcome: str = ""
    importance: float = 0.5
    timestamp: float = 0.0


@dataclass
class EpisodeRecord:
    """完整的 Episode 记录（一次完整的对话交互）"""
    episode_id: str
    npc_name: str
    player_name: str = "Player"
    task_instruction: str = ""
    scene: str = ""
    steps: List[StepRecord] = field(default_factory=list)
    conversation_summary: str = ""
    success: bool = False
    importance_score: float = 0.5
    start_time: float = 0.0
    end_time: float = 0.0
    creation_episode: int = 0
    activation: float = 0.5
    access_count: int = 0
    abstracted: bool = False


class EpisodicMemory:
    """持久化的情景记忆系统"""

    def __init__(self, store_path: Path, max_episodes: int = 1000,
                 decay_rate: float = 0.5, access_boost: float = 0.3,
                 prune_threshold: float = 0.05, min_activation_retrieval: float = 0.0):
        self.store_path = store_path
        self.max_episodes = max_episodes
        self.decay_rate = decay_rate
        self.access_boost = access_boost
        self.prune_threshold = prune_threshold
        self.min_activation_retrieval = min_activation_retrieval
        self._episodes: Dict[str, EpisodeRecord] = {}
        self._episode_counter: int = 0
        self._meta_path = store_path.with_suffix(".meta.json")
        self._load()

    def save_episode(self, record: EpisodeRecord) -> str:
        record.creation_episode = self._episode_counter
        self._episode_counter += 1
        record.activation = record.importance_score
        self._episodes[record.episode_id] = record
        self._save()
        return record.episode_id

    def retrieve(self, query: str, top_k: int = 3) -> List[EpisodeRecord]:
        """检索相关 episode（纯读操作，无副作用）。

        不修改 access_count，不写盘。
        如需更新访问计数，请在调用方使用完毕后调用 :meth:`commit_access`。
        """
        query_lower = query.lower()
        query_words = set(query_lower.split())
        scored: List[tuple[float, EpisodeRecord]] = []
        current_ep = self._episode_counter

        for ep_id, record in self._episodes.items():
            ep_text = (record.task_instruction + " " + record.conversation_summary).lower()
            match_score = sum(1 for w in query_words if w in ep_text) / max(len(query_words), 1)
            age = current_ep - record.creation_episode
            activation = (record.importance_score * math.exp(-self.decay_rate * age)
                          + math.log1p(record.access_count) * self.access_boost)
            total = 0.6 * activation + 0.4 * match_score
            if total >= self.min_activation_retrieval:
                scored.append((total, record))

        scored.sort(key=lambda x: x[0], reverse=True)
        results = [r for _, r in scored[:top_k]]
        # 更新返回的 episode 的临时激活度字段（不写盘）
        for r in results:
            age = current_ep - r.creation_episode
            r.activation = (r.importance_score * math.exp(-self.decay_rate * age)
                            + math.log1p(r.access_count) * self.access_boost)
        return results

    def commit_access(self, episode_ids: List[str]) -> None:
        """显式提交访问计数增量并持久化。

        应在 :meth:`retrieve` 返回结果被实际使用后调用。
        """
        changed = False
        for ep_id in episode_ids:
            record = self._episodes.get(ep_id)
            if record:
                record.access_count += 1
                changed = True
        if changed:
            self._save_meta()

    def get_all_episodes(self) -> List[EpisodeRecord]:
        return list(self._episodes.values())

    def get_recent_episodes(self, n: int = 5) -> List[EpisodeRecord]:
        episodes = sorted(self._episodes.values(), key=lambda r: r.creation_episode, reverse=True)
        return episodes[:n]

    def prune(self) -> int:
        current_ep = self._episode_counter
        to_remove = []
        for ep_id, record in self._episodes.items():
            if record.abstracted:
                age = current_ep - record.creation_episode
                activation = record.importance_score * math.exp(-self.decay_rate * age)
                if activation < self.prune_threshold:
                    to_remove.append(ep_id)
        for ep_id in to_remove:
            del self._episodes[ep_id]
        if to_remove:
            self._save()
        return len(to_remove)

    def _save(self):
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.store_path, "w", encoding="utf-8") as f:
            for record in self._episodes.values():
                d = asdict(record)
                d["steps"] = [asdict(s) for s in record.steps]
                f.write(json.dumps(d, ensure_ascii=False) + "\n")
        self._save_meta()

    def _save_meta(self):
        meta = {"episode_counter": self._episode_counter, "last_updated": time.time()}
        with open(self._meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f)

    def _load(self):
        if self.store_path.exists():
            with open(self.store_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    data["steps"] = [StepRecord(**s) for s in data.get("steps", [])]
                    record = EpisodeRecord(**data)
                    self._episodes[record.episode_id] = record
        if self._meta_path.exists():
            with open(self._meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
                self._episode_counter = meta.get("episode_counter", len(self._episodes))

    def __len__(self) -> int:
        return len(self._episodes)
