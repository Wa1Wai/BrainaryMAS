"""
Working Memory — NPC 的"工作记忆"

保存当前对话回合的即时状态，每轮新对话清空。
五个记忆槽位：
  ActiveGoal    - 当前对话目标
  Conversation  - 最近对话历史（滚动缓冲）
  Observation   - 对玩家行为的感知
  NPCMood       - NPC 当前情绪状态
  TaskClock     - 对话轮次计数器

参考：Brainary_Robot working_memory.py
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional


@dataclass
class WorkingMemorySlot:
    """工作记忆槽位"""
    content: Any = None
    timestamp: float = 0.0
    step: int = 0


class WorkingMemory:
    """NPC 的工作记忆 —— 当前对话回合的瞬态记忆"""

    def __init__(self, config):
        self.config = config
        self._conversation: Deque[Dict[str, Any]] = deque(maxlen=config.action_buffer_max)
        self._observations: Deque[Dict[str, Any]] = deque(maxlen=config.observation_history_max)

        self.active_goal = WorkingMemorySlot()
        self.npc_mood = WorkingMemorySlot(content="平静")
        self.task_clock = WorkingMemorySlot(content={"step": 0, "total_steps": 0})

        self.episode_id: str = ""
        self.episode_step: int = 0

    def clear_episode(self):
        """清空当前 episode 的工作记忆"""
        self._conversation.clear()
        self._observations.clear()
        self.active_goal = WorkingMemorySlot()
        self.npc_mood = WorkingMemorySlot(content="平静")
        self.task_clock = WorkingMemorySlot(content={"step": 0, "total_steps": 0})
        self.episode_step = 0
        self.episode_id = ""

    def set_goal(self, goal: str):
        """设置当前对话目标"""
        import time
        self.active_goal = WorkingMemorySlot(
            content=goal,
            timestamp=time.time(),
            step=self.episode_step,
        )

    def add_utterance(self, speaker: str, text: str):
        """记录一句对话"""
        import time
        self._conversation.append({
            "speaker": speaker,
            "text": text,
            "step": self.episode_step,
            "timestamp": time.time(),
        })

    def add_observation(self, obs_type: str, content: Any):
        """记录对玩家行为的观察"""
        import time
        self._observations.append({
            "type": obs_type,
            "content": content,
            "step": self.episode_step,
            "timestamp": time.time(),
        })

    def set_mood(self, mood: str):
        """设置 NPC 情绪"""
        import time
        self.npc_mood = WorkingMemorySlot(
            content=mood,
            timestamp=time.time(),
            step=self.episode_step,
        )

    def get_recent_conversation(self, n: int = 5) -> List[Dict]:
        """获取最近 N 条对话"""
        return list(self._conversation)[-n:]

    def get_recent_observations(self, n: int = 3) -> List[Dict]:
        """获取最近 N 条观察"""
        return list(self._observations)[-n:]

    def snapshot(self) -> Dict[str, Any]:
        """导出快照，用于序列化或规划接口"""
        return {
            "episode_id": self.episode_id,
            "episode_step": self.episode_step,
            "active_goal": self.active_goal.content,
            "mood": self.npc_mood.content,
            "recent_conversation": self.get_recent_conversation(5),
            "recent_observations": self.get_recent_observations(3),
            "task_clock": self.task_clock.content,
        }
