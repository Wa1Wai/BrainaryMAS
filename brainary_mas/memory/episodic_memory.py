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
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from brainary_mas.config.settings import get_model_settings
from brainary_mas.memory.vector_store import EmbeddingClient, cosine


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

    # 中文检索用的停用字与切分规则，与 SemanticMemory._query_terms 保持一致，
    # 避免情景层与语义层对同一查询给出不一致的相关性判断。
    _STOP_CHARS = set("的了呢吗啊呀吧我你他她它是在有和就都很也这那")
    _TOKEN_RE = re.compile(r"[a-z0-9]+")
    _CJK_RE = re.compile(r"[\u4e00-\u9fff]")

    def __init__(self, store_path: Path, max_episodes: int = 1000,
                 decay_rate: float = 0.05, access_boost: float = 0.3,
                 prune_threshold: float = 0.005, min_activation_retrieval: float = 0.0):
        self.store_path = store_path
        self.max_episodes = max_episodes
        self.decay_rate = decay_rate
        self.access_boost = access_boost
        self.prune_threshold = prune_threshold
        self.min_activation_retrieval = min_activation_retrieval
        self._episodes: Dict[str, EpisodeRecord] = {}
        self._episode_counter: int = 0
        self._meta_path = store_path.with_suffix(".meta.json")

        # ── 语义检索（可选）──────────────────────────────────────────────
        # embedding 模型不可用时保持纯 n-gram 检索，行为与旧版本完全一致。
        model_cfg = get_model_settings()
        self.semantic_threshold = float(model_cfg.get("semantic_threshold", 0.6))
        self._vector_path = store_path.with_suffix(".vectors.json")
        self._vectors: Dict[str, List[float]] = {}
        # None = 尚未探测；False = 已探测不可用；EmbeddingClient = 可用
        self._embedding_client: Any = None

        self._load()
        self._load_vectors()

    @classmethod
    def _query_terms(cls, query: str) -> List[str]:
        """把查询切成可匹配的词项。

        中文没有空格分隔，早期实现用 ``query.split()`` 会把整句当成一个词项，
        在 episode 文本里几乎不可能命中，match_score 恒为 0，检索随之退化为
        纯激活度排序（与查询内容无关）。这里改为与语义层一致的切分：
        英文/数字按词切分，中文取去停用字的单字与双字 gram。
        """
        normalized = (query or "").lower()
        terms = set()
        for token in cls._TOKEN_RE.findall(normalized):
            if len(token) >= 2:
                terms.add(token)
        chinese = cls._CJK_RE.findall(normalized)
        terms.update(ch for ch in chinese if ch not in cls._STOP_CHARS)
        for i in range(max(0, len(chinese) - 1)):
            gram = "".join(chinese[i:i + 2])
            if not any(ch in cls._STOP_CHARS for ch in gram):
                terms.add(gram)
        return list(terms)

    @staticmethod
    def _episode_text(record: EpisodeRecord) -> str:
        """参与相关性匹配的文本：任务目标 + 对话摘要 + 每一步的原始对话。

        早期实现只匹配 ``task_instruction`` 与 ``conversation_summary``，
        而摘要对每轮对话做了 40 字截断，玩家在对话中给出的事实容易整段丢失。
        """
        parts = [record.task_instruction or "", record.conversation_summary or ""]
        for step in record.steps:
            parts.append(step.player_action or "")
            parts.append(step.npc_response or "")
        return " ".join(parts).lower()

    @staticmethod
    def _episode_embed_text(record: EpisodeRecord) -> str:
        """用于计算语义向量的文本：只取玩家说过的话。

        完整 episode 文本包含任务描述（"与玩家的一次对话"）和 NPC 的模板回复
        （"嗯。"），这些噪声会明显稀释语义相似度——实测同一查询对完整文本的
        余弦相似度为 0.597（低于阈值 0.6），只取玩家原话则是 0.687，同时无关
        episode 的相似度从 0.468 降到 0.433，区分度更好。

        记忆检索要回答的是"玩家说过什么"，因此向量只覆盖玩家原话；没有玩家
        原话时回退到完整文本。
        """
        parts = [step.player_action for step in record.steps if step.player_action]
        text = " ".join(parts).strip()
        return text or EpisodicMemory._episode_text(record)

    # ── 语义向量（可选能力）────────────────────────────────────────────────

    @property
    def _embedder(self) -> Optional[EmbeddingClient]:
        """惰性获取 embedding 客户端；探测过不可用后不再重复请求。"""
        if self._embedding_client is None:
            client = EmbeddingClient()
            self._embedding_client = client if client.available() else False
        return self._embedding_client or None

    def semantic_enabled(self) -> bool:
        """当前是否有可用的语义检索能力。"""
        return self._embedder is not None

    def _ensure_vector(self, record: EpisodeRecord) -> Optional[List[float]]:
        """取（或补算）某条 episode 的向量；语义检索不可用时返回 None。"""
        cached = self._vectors.get(record.episode_id)
        if cached is not None:
            return cached

        client = self._embedder
        if client is None:
            return None

        vector = client.embed(self._episode_embed_text(record))
        if vector is not None:
            self._vectors[record.episode_id] = vector
            self._save_vectors()
        return vector

    def _save_vectors(self) -> None:
        try:
            with open(self._vector_path, "w", encoding="utf-8") as f:
                json.dump(self._vectors, f)
        except OSError:
            pass

    def _load_vectors(self) -> None:
        if not self._vector_path.exists():
            return
        try:
            data = json.loads(self._vector_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            self._vectors = {
                key: [float(x) for x in value]
                for key, value in data.items()
                if isinstance(value, list)
            }

    @classmethod
    def _query_terms(cls, query: str) -> List[str]:
        """把查询切成可匹配的词项。

        中文没有空格分隔，早期实现用 ``query.split()`` 会把整句当成一个词项，
        在 episode 文本里几乎不可能命中，match_score 恒为 0，检索随之退化为
        纯激活度排序（与查询内容无关）。这里改为与语义层一致的切分：
        英文/数字按词切分，中文取去停用字的单字与双字 gram。
        """
        normalized = (query or "").lower()
        terms = set()
        for token in cls._TOKEN_RE.findall(normalized):
            if len(token) >= 2:
                terms.add(token)
        chinese = cls._CJK_RE.findall(normalized)
        terms.update(ch for ch in chinese if ch not in cls._STOP_CHARS)
        for i in range(max(0, len(chinese) - 1)):
            gram = "".join(chinese[i:i + 2])
            if not any(ch in cls._STOP_CHARS for ch in gram):
                terms.add(gram)
        return list(terms)

    @staticmethod
    def _episode_text(record: EpisodeRecord) -> str:
        """参与相关性匹配的文本：任务目标 + 对话摘要 + 每一步的原始对话。

        早期实现只匹配 ``task_instruction`` 与 ``conversation_summary``，
        而摘要对每轮对话做了 40 字截断，玩家在对话中给出的事实容易整段丢失。
        """
        parts = [record.task_instruction or "", record.conversation_summary or ""]
        for step in record.steps:
            parts.append(step.player_action or "")
            parts.append(step.npc_response or "")
        return " ".join(parts).lower()

    def save_episode(self, record: EpisodeRecord) -> str:
        record.creation_episode = self._episode_counter
        self._episode_counter += 1
        record.activation = record.importance_score
        self._episodes[record.episode_id] = record
        self._save()
        # 写入时顺手算好向量，避免首次检索时集中补算；语义不可用时是空操作
        self._ensure_vector(record)
        return record.episode_id

    def retrieve(self, query: str, top_k: int = 3) -> List[EpisodeRecord]:
        """检索相关 episode（纯读操作，无副作用）。

        不修改 access_count，不写盘。
        如需更新访问计数，请在调用方使用完毕后调用 :meth:`commit_access`。

        打分采用分层策略（修复前为 ``0.6 * activation + 0.4 * match_score``）：

        * 命中层（match_score > 0）：``1.0 + match_score + 0.25 * activation``
        * 未命中层（match_score == 0）：``0.25 * activation``

        旧公式把相关性与激活度线性相加，新写入的无关 episode 凭借更高的激活度
        就能压过更早但真正相关的记录——探针评估（experiments/eval_memory_probes.py）
        在 10 条干扰会话下 recall@3 只有 0.125，检索实际退化为"最近优先"。
        分层后任何命中的记录都排在未命中记录之前，激活度退回到它应有的角色：
        在同等相关度下决定先后，并作为无命中时的兜底排序。

        语义补救：字符 n-gram 无法处理同义表达（事实"点一份炖肉" vs 提问"喜欢
        吃什么"）。当 n-gram 完全未命中、且本地 embedding 模型可用时，用查询与
        episode 向量的余弦相似度补上命中；模型不可用时行为与纯 n-gram 完全一致。
        """
        query_terms = self._query_terms(query)
        scored: List[tuple[float, EpisodeRecord]] = []
        current_ep = self._episode_counter

        # 仅在需要时计算查询向量，避免无谓的 embedding 请求
        client = self._embedder if query_terms else None
        query_vector = client.embed(query) if client is not None else None

        for ep_id, record in self._episodes.items():
            ep_text = self._episode_text(record)
            if query_terms:
                matched = sum(1 for term in query_terms if term in ep_text)
                match_score = matched / len(query_terms)
            else:
                match_score = 0.0

            if match_score == 0.0 and query_vector is not None:
                vector = self._ensure_vector(record)
                if vector is not None:
                    similarity = cosine(query_vector, vector)
                    if similarity >= self.semantic_threshold:
                        match_score = similarity

            age = current_ep - record.creation_episode
            activation = (record.importance_score * math.exp(-self.decay_rate * age)
                          + math.log1p(record.access_count) * self.access_boost)
            if match_score > 0:
                total = 1.0 + match_score + 0.25 * activation
            else:
                total = 0.25 * activation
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

    def prune(self, keep_recent: int = 20) -> int:
        """剪枝：删除已泛化且激活度低于阈值的旧记录，返回删除条数。

        ``keep_recent`` 保护最近写入的 N 条记录。激活度的职责是决定检索排序，
        而不是把近期对话直接从长期记忆里抹掉——早期参数组合
        （decay_rate=0.5 + prune_threshold=0.05）会把保留窗口压到约 5 个 episode，
        每泛化一次就清空更早的记忆，跨会话记忆实际不成立。
        """
        current_ep = self._episode_counter
        protected = {
            record.episode_id
            for record in sorted(self._episodes.values(),
                                 key=lambda r: r.creation_episode,
                                 reverse=True)[:keep_recent]
        }
        to_remove = []
        for ep_id, record in self._episodes.items():
            if ep_id in protected:
                continue
            if record.abstracted:
                age = current_ep - record.creation_episode
                activation = record.importance_score * math.exp(-self.decay_rate * age)
                if activation < self.prune_threshold:
                    to_remove.append(ep_id)
        for ep_id in to_remove:
            del self._episodes[ep_id]
            self._vectors.pop(ep_id, None)
        if to_remove:
            self._save()
            self._save_vectors()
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
