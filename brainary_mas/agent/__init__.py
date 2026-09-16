"""多智能体 NPC 系统"""

from brainary_mas.agent.npc_agent import NPCAgent, NPCRole
from brainary_mas.agent.gossip_protocol import GossipMessage, GossipProtocol
from brainary_mas.agent.agent_manager import AgentManager

__all__ = [
    "NPCAgent", "NPCRole",
    "GossipMessage", "GossipProtocol",
    "AgentManager",
]

