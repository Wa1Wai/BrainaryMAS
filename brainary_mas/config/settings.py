"""settings.py — 加载根目录 config.yaml，提供带默认值的配置访问。

背景：README 一直写着"编辑 config.yaml 调整模型、NPC 角色、Gossip 参数"，但代码
从未读取该文件，改配置不会生效。这里把确实可配置的段落接入：

已接入
  - ``model``：LLMClient 的模型名、base_url、timeout、max_tokens、temperature、top_p
  - ``gossip.hearing_radius`` / ``gossip.max_pending_age``：GossipProtocol 的传播半径与过期轮数

尚未接入（仍由代码内置，改 config.yaml 无效）
  - ``npcs`` / ``village`` / ``prices`` / ``social_affinities``：NPC 与场景在
    ``brainary_mas/demo/scenario.py`` 中硬编码
  - ``gossip.personality_spread_chances`` / ``location_multipliers`` / ``importance_delays``：
    传播概率与延迟由 GossipPersonality 枚举与协议内部逻辑决定

配置文件缺失或解析失败时回退到内置默认值，不影响任何现有行为。
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "config.yaml"

DEFAULT_SETTINGS: Dict[str, Any] = {
    "model": {
        "provider": "ollama",
        "name": "qwen2.5:7b",
        "base_url": "http://localhost:11434",
        "timeout": 60,
        "max_tokens": 256,
        "temperature": 0.35,
        "top_p": 0.85,
        # 语义检索用的 embedding 模型。对话模型（如 qwen2.5:7b）不支持 embedding，
        # 必须单独拉取向量模型；未安装时自动回退到字符 n-gram 检索。
        "embedding_name": "bge-m3",
        "embedding_timeout": 30,
        # 余弦相似度达到该阈值才算语义命中（仅在 n-gram 完全未命中时启用）
        "semantic_threshold": 0.6,
    },
    "gossip": {
        "hearing_radius": 1.6,
        "max_pending_age": 12,
    },
}

_cache: Optional[Dict[str, Any]] = None


def _merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """递归合并：override 覆盖 base，base 中缺失的键保留默认值。"""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def load_settings(reload: bool = False) -> Dict[str, Any]:
    """读取并缓存配置。``reload=True`` 时强制重新读取文件。"""
    global _cache
    if _cache is not None and not reload:
        return _cache

    raw: Dict[str, Any] = {}
    if CONFIG_PATH.exists():
        try:
            import yaml
            loaded = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except Exception:
            # 配置写坏了不应让程序无法启动，退回默认值即可
            raw = {}

    _cache = _merge(DEFAULT_SETTINGS, raw)
    return _cache


def get_model_settings() -> Dict[str, Any]:
    return load_settings()["model"]


def get_gossip_settings() -> Dict[str, Any]:
    return load_settings()["gossip"]
