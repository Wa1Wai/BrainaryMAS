"""
Lightweight role skill registry inspired by GOD's executable skill metadata.

BrainaryMAS does not need GOD's full runtime, but it benefits from describing
what each NPC is responsible for in structured data. The registry is used for
capability boundaries and natural handoffs.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Set


@dataclass(frozen=True)
class AgentSkill:
    skill_id: str
    name: str
    owner_role: str
    intents: Set[str]
    keywords: Set[str]
    shared: bool = False
    handoff_target: str = ""
    handoff_name: str = ""


SHARED_SKILLS: List[AgentSkill] = [
    AgentSkill(
        skill_id="social.reply",
        name="日常回应",
        owner_role="all",
        intents={"greeting", "identity", "memory_recall", "weather", "date", "location", "chat"},
        keywords=set(),
        shared=True,
    ),
]


ROLE_SKILLS: Dict[str, List[AgentSkill]] = {
    "铁匠": [
        AgentSkill(
            skill_id="equipment.craft",
            name="装备打造",
            owner_role="铁匠",
            intents={"equipment_catalog", "craft_order", "equipment_price", "money_problem"},
            keywords={"武器", "装备", "打造", "修理", "刀盾", "长剑", "圆盾", "钢", "铁", "精金"},
            handoff_target="iron_hand",
            handoff_name="铁手",
        ),
        AgentSkill(
            skill_id="quest.blacksmith",
            name="铁匠委托",
            owner_role="铁匠",
            intents={"quest"},
            keywords={"铁匠任务", "矿洞", "修复工具"},
        ),
    ],
    "旅店老板": [
        AgentSkill(
            skill_id="lodging.manage",
            name="住宿服务",
            owner_role="旅店老板",
            intents={"room_price", "room_price_list", "room_type", "lodging_policy", "service", "dining"},
            keywords={"住店", "住宿", "房间", "房型", "单人间", "双人间", "家庭房", "套房", "免费住",
                      "吃的", "吃饭", "菜单", "点菜", "饿", "有什么菜", "饭菜", "食物", "喝"},
            handoff_target="lily",
            handoff_name="莉莉",
        ),
        AgentSkill(
            skill_id="gossip.share",
            name="消息打听",
            owner_role="旅店老板",
            intents={"quest"},
            keywords={"消息", "传闻", "听说"},
        ),
    ],
    "商人": [
        AgentSkill(
            skill_id="trade.goods",
            name="商品交易",
            owner_role="商人",
            intents={"trade"},
            keywords={"买", "卖", "货", "药水", "干粮", "绳索", "补给", "折扣"},
            handoff_target="zhao",
            handoff_name="老赵",
        ),
    ],
    "长老": [
        AgentSkill(
            skill_id="village.quest",
            name="村庄委托",
            owner_role="长老",
            intents={"quest"},
            keywords={"任务", "委托", "村庄", "迷雾森林", "规矩", "长老"},
            handoff_target="marcus",
            handoff_name="马库斯",
        ),
    ],
}


def role_skills(role: str) -> List[AgentSkill]:
    return [*SHARED_SKILLS, *ROLE_SKILLS.get(role, [])]


def _iter_non_shared() -> Iterable[AgentSkill]:
    for skills in ROLE_SKILLS.values():
        yield from skills


def find_matching_skill(intent: str, player_input: str) -> Optional[AgentSkill]:
    """Find the best matching skill for a given intent and input.

    Priority: keyword match > intent-only match.
    This prevents a skill that merely shares an intent (e.g. 'quest')
    from shadowing a skill whose keywords directly match the input
    (e.g. '任务' → village.quest).
    """
    text = player_input.strip()
    # First pass: prefer keyword matches (more specific)
    for skill in _iter_non_shared():
        if any(keyword in text for keyword in skill.keywords):
            return skill
    # Second pass: fall back to intent-only match
    for skill in _iter_non_shared():
        if intent in skill.intents:
            return skill
    return None


def role_supports(role: str, intent: str, player_input: str) -> bool:
    text = player_input.strip()
    for skill in role_skills(role):
        if intent in skill.intents or any(keyword in text for keyword in skill.keywords):
            return True
    return False


def boundary_handoff_reply(npc_role: str, player_input: str, intent: str) -> Optional[str]:
    """Return a short handoff reply when the player asks the wrong specialist."""
    skill = find_matching_skill(intent, player_input)
    if not skill or skill.owner_role == npc_role:
        return None
    if intent in {"weather", "date", "location", "greeting", "identity", "memory_recall", "quest"}:
        return None  # quest: 所有 NPC 均可直接告知铁匠需要帮忙，无需转引长老
    if role_supports(npc_role, intent, player_input):
        return None
    target = skill.handoff_name or skill.owner_role
    if skill.owner_role == "旅店老板":
        return f"住宿和房价这事你问{target}更准。她管老橡树旅店。"
    if skill.owner_role == "铁匠":
        return f"打造和修理得找{target}。他在村口铁匠铺，手艺稳。"
    if skill.owner_role == "商人":
        return f"买补给你去找{target}。药水、干粮和绳索都在他摊上。"
    if skill.owner_role == "长老":
        return f"村里的正经委托要问{target}。他在议事厅。"
    return f"这事更适合问{target}。"
