"""
Structured message protocol for BrainaryMAS agents.

This keeps multi-agent communication observable without introducing network
transport. Messages are plain Python objects that can be logged, tested, and
shown in course reports.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict


class TaskType(Enum):
    """Supported local message task types."""

    PLAYER_DIALOGUE = "player_dialogue"
    NPC_RESPONSE = "npc_response"
    GOSSIP_SPREAD = "gossip_spread"


class MessageStatus(Enum):
    """Lifecycle status for an in-memory agent message."""

    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AgentMessage:
    """A structured message exchanged inside the local multi-agent system."""

    task_type: TaskType
    from_agent: str
    to_agent: str
    content: Dict[str, Any]
    status: MessageStatus = MessageStatus.PENDING
    message_id: str = field(default_factory=lambda: f"msg_{uuid.uuid4().hex[:8]}")
    created_at: float = field(default_factory=time.time)

    def mark_done(self) -> "AgentMessage":
        self.status = MessageStatus.DONE
        return self

    def mark_failed(self, reason: str) -> "AgentMessage":
        self.status = MessageStatus.FAILED
        self.content = {**self.content, "error": reason}
        return self

    def to_dict(self) -> Dict[str, Any]:
        return {
            "message_id": self.message_id,
            "task_type": self.task_type.value,
            "from": self.from_agent,
            "to": self.to_agent,
            "content": self.content,
            "status": self.status.value,
            "created_at": self.created_at,
        }
