"""
mood_constants.py -- 统一的情绪映射表

集中管理 NPC 情绪相关的所有映射，消除散落在各模块中的重复定义。
"""
from __future__ import annotations

# 英文情绪键 → 中文情绪标签
MOOD_CN: dict[str, str] = {
    "平静": "平静", "neutral": "平静", "happy": "高兴", "angry": "生气",
    "sad": "低落", "curious": "好奇", "wary": "警惕", "grateful": "感激",
    "anxious": "着急",
}

# 中文情绪 → 提示词文本（用于 LLM prompt 中的情绪引导）
MOOD_HINTS: dict[str, str] = {
    "高兴": "你现在心情不错，说话带笑。",
    "感激": "你刚被人帮过，语气里带着感激。",
    "着急": "你正着急着呢，说话会快一些、带点急躁。",
    "警惕": "你对眼前的人有点警惕，话不多，会多打量。",
    "生气": "你正生着气，语气冲，但不至于翻脸。",
    "好奇": "你对这个陌生人很好奇，会多问两句。",
    "低落": "你心情不太好，说话有气无力的。",
}

# 中文情绪 → emoji 图标（前端显示用）
MOOD_ICONS: dict[str, str] = {
    "平静": "\U0001F60C", "高兴": "\U0001F604", "感激": "\U0001F917", "着急": "\U0001F630",
    "警惕": "\U0001F610", "生气": "\U0001F620", "好奇": "\U0001F914", "低落": "\U0001F614",
    "neutral": "\U0001F60C",
}

# 前端情绪颜色映射
MOOD_COLORS: dict[str, str] = {
    "高兴": "var(--green)", "生气": "var(--red)",
    "警惕": "var(--orange)", "低落": "var(--muted)",
    "平静": "var(--accent2)",
}


def mood_to_cn(mood: str) -> str:
    """将任意情绪字符串统一映射为中文标签。"""
    return MOOD_CN.get(mood, mood)


def mood_to_hint(mood: str) -> str:
    """根据中文情绪标签返回提示词文本，平静返回空字符串。"""
    if mood == "平静" or mood == "neutral":
        return ""
    cn = mood_to_cn(mood)
    hint = MOOD_HINTS.get(cn, "")
    if hint:
        return f"当前情绪：{cn}。{hint}"
    return ""
