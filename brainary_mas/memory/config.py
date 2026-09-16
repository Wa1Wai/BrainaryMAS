"""
MemorySystemConfig — 三层记忆系统配置

参考 Brainary_Robot MemorySystemConfig，适配 NPC 对话场景。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional


@dataclass
class MemoryConfig:
    # ── Working Memory ──
    action_buffer_max: int = 32          # 对话回合缓冲上限
    observation_history_max: int = 16    # 观测历史上限
    episode_max_steps: int = 50          # 单次最长对话轮次

    # ── Episodic Memory ──
    episodic_max_episodes: int = 1000    # 最大存储的 episode 数
    episodic_generalize_every_n: int = 5 # 每 N 个 episode 泛化一次到语义记忆

    # ── Semantic Memory ──
    semantic_object_cap: int = 512       # 知识条目上限
    semantic_location_cap: int = 256

    # ── Persistence ──
    store_dir: Optional[str] = None

    # ── Consolidation ──
    auto_consolidate_on_episode_end: bool = True

    # ── NPC metadata ──
    npc_name: str = ""
    npc_role: str = ""

    # ── ACT-R activation decay ──
    activation_decay_rate: float = 0.5       # d in exp(-d * age)
    activation_access_boost: float = 0.3     # log1p(access_count) coefficient
    activation_prune_threshold: float = 0.05 # 低于此值且已泛化的可剪枝
    activation_min_retrieval: float = 0.0    # 检索门槛

    def get_store_dir(self) -> Path:
        if self.store_dir:
            return Path(self.store_dir)
        return Path.cwd() / ".brainary_store"
