"""
quest_system.py - Minimal quest state machine for guided multi-agent gameplay.

The quest layer is intentionally deterministic. It gives the demo a clear
playable path while the NPC agents still keep their own dialogue and memory.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Any


@dataclass(frozen=True)
class QuestStep:
    step_id: str
    title: str
    npc_id: str
    npc_name: str
    instruction: str
    trigger_keywords: Tuple[str, ...]
    reply: str
    next_hint: str
    # 货币/背包集成：该步骤需要的物品（用于交付检测）
    require_items: Tuple[str, ...] = ()
    # 该步骤完成时给予玩家的物品
    give_items: Tuple[str, ...] = ()
    # 该步骤完成时消耗的金币
    cost_gold: int = 0
    # 该步骤完成时奖励的金币
    reward_gold: int = 0
    # 检测物品：如果玩家已拥有这些物品，自动跳过此步骤（用于购买步骤）
    check_items: Tuple[str, ...] = ()


@dataclass
class QuestLine:
    quest_id: str
    title: str
    steps: List[QuestStep]
    keywords: Tuple[str, ...] = ()
    current_index: int = 0
    completed: bool = False
    history: List[str] = field(default_factory=list)

    def current_step(self) -> Optional[QuestStep]:
        if self.completed or self.current_index >= len(self.steps):
            return None
        return self.steps[self.current_index]


@dataclass
class QuestTurn:
    reply: str
    quest_id: str = ""
    step_id: str = ""
    progressed: bool = False
    notice: str = ""
    # 货币/背包变动信息（返回给场景层处理）
    gold_change: int = 0
    items_gained: List[str] = None
    items_consumed: List[str] = None
    # 是否因背包已有物品而跳过购买步骤
    skipped: bool = False
    # 是否为阻塞型回复（金币不足/缺少物品等，必须展示给玩家）
    blocking: bool = False


class QuestSystem:
    """A deterministic guide for a short, demonstrable multi-agent quest."""

    PROGRESS_QUERIES = ("任务进度", "当前任务", "下一步", "目标", "我要做什么", "现在做什么")

    def __init__(self):
        self._lock = __import__("threading").Lock()
        main = QuestLine(
            quest_id="repair_tools",
            title="修好铁匠的炉钳",
            keywords=("任务", "委托", "修复", "炉钳", "绳索", "松油", "材料", "铁手"),
            steps=[
                QuestStep(
                    step_id="ask_blacksmith",
                    title="确认需求",
                    npc_id="iron_hand",
                    npc_name="铁手",
                    instruction="找铁手说明要帮忙修复工具。",
                    trigger_keywords=("修复工具", "帮你", "帮忙", "工具", "炉钳", "铁匠", "修"),
                    reply="来得正好。炉钳裂得厉害，缺一捆绳索和一瓶松油。你去集市找老赵拿，回来交给我。",
                    next_hint='去找老赵，说"我要买绳索和松油"。',
                ),
                QuestStep(
                    step_id="buy_supplies",
                    title="取得补给",
                    npc_id="zhao",
                    npc_name="老赵",
                    instruction="找老赵购买绳索和松油。",
                    trigger_keywords=("绳索", "松油", "补给", "铁手", "买", "材料", "要什么"),
                    reply="铁手要的东西我有。绳索5金币，松油5金币，你要买就说一声，或者点右上角商店看看。",
                    next_hint='回去找铁手，说"我带来了绳索和松油"。',
                    check_items=("绳索", "松油"),
                ),
                QuestStep(
                    step_id="return_supplies",
                    title="交付材料",
                    npc_id="iron_hand",
                    npc_name="铁手",
                    instruction="把绳索和松油交给铁手。",
                    trigger_keywords=("带来了", "拿来了", "绳索", "松油", "给你", "材料"),
                    reply="齐了。炉钳能修好，这回算你帮了大忙。这20金币是你的辛苦费。以后打造普通装备，我给你便宜些。",
                    next_hint="主线已完成。可以输入 status 查看 NPC 记忆变化，或去找老赵看看他是否听说了这件事。",
                    require_items=("绳索", "松油"),
                    reward_gold=20,
                ),
            ],
        )
        self.quest_lines: Dict[str, QuestLine] = {
            main.quest_id: main,
        }
        self.main = main
        self._last_notice = ""

    def handle_dialogue(self, npc_id: str, player_input: str,
                        player_state: Optional[Dict[str, Any]] = None) -> Optional[QuestTurn]:
        """处理对话，推进任务进度。

        :param player_state: 玩家状态字典，可包含:
            - ``gold``: 当前金币余额
            - ``inventory``: Dict[str, int] 物品名 -> 数量
        """
        text = player_input.strip()
        if not text:
            return None

        player_state = player_state or {}
        inventory: Dict[str, int] = player_state.get("inventory", {})
        gold: int = player_state.get("gold", 0)

        if any(query in text for query in self.PROGRESS_QUERIES):
            if self.main.completed:
                return QuestTurn(
                    reply=self._completed_reply(npc_id),
                    notice=self.hint(),
                    blocking=True,
                )
            return QuestTurn(reply=self.status_line(), notice=self.hint())

        for line in self.quest_lines.values():
            step = line.current_step()
            if step and npc_id == step.npc_id and self._matches_step(step, text):
                return self._try_progress(line, step, inventory, gold)

        for line in self.quest_lines.values():
            if line.completed and self._line_relevant(line, text):
                return QuestTurn(
                    reply=self._completed_reply(npc_id),
                    quest_id=line.quest_id,
                    notice=self.hint(),
                    blocking=True,
                )

        relevant_lines = [line for line in self.quest_lines.values() if self._line_relevant(line, text)]
        for line in relevant_lines:
            step = line.current_step()
            if step and npc_id != step.npc_id:
                # 检测代办请求：玩家让当前NPC去叫另一个NPC
                for s in line.steps:
                    if s.npc_id != npc_id and self._is_proxy_request(text, s.npc_name):
                        return QuestTurn(
                            reply=f"这事你得自己去找{s.npc_name}。我这边走不开，你直接去问{s.npc_name}吧。",
                            quest_id=line.quest_id,
                            step_id=step.step_id,
                            notice=self.hint(line.quest_id),
                        )
                # 当NPC在此任务线中有自己的步骤且输入匹配 > 让NPC自然回复
                if any(s.npc_id == npc_id and self._matches_step(s, text) for s in line.steps):
                    return None
                return QuestTurn(
                    reply=f"这一步得找{step.npc_name}。{step.instruction}",
                    quest_id=line.quest_id,
                    step_id=step.step_id,
                    notice=self.hint(line.quest_id),
                )

        return None

    def _try_progress(self, line: QuestLine, step: QuestStep,
                      inventory: Dict[str, int], gold: int) -> Optional[QuestTurn]:
        """尝试推进任务，包含背包/金币检测。"""
        # ── 交付检测：需要消耗物品 ──
        if step.require_items:
            missing = [item for item in step.require_items if inventory.get(item, 0) <= 0]
            if missing:
                missing_str = "、".join(missing)
                return QuestTurn(
                    reply=f"你还缺{missing_str}。去找老赵买齐了再来。",
                    quest_id=line.quest_id,
                    step_id=step.step_id,
                    notice=self.hint(line.quest_id),
                    blocking=True,
                )

        # ── 购买检测步骤：玩家已拥有所需物品则自动跳过 ──
        if step.check_items:
            already_has = all(inventory.get(item, 0) > 0 for item in step.check_items)
            if already_has:
                # 玩家已经买过物品，自动跳过此步骤
                turn = self._progress(line, step)
                if turn:
                    turn.reply = f"你已经有{('、'.join(step.check_items))}了，不用再买。直接拿去给铁手吧。"
                    turn.skipped = True
                    turn.gold_change = 0
                    turn.items_gained = []
                return turn
            # 玩家还没买齐物品，给出明确的购买引导（blocking 确保玩家看到购买方式）
            missing = [item for item in step.check_items if inventory.get(item, 0) <= 0]
            missing_str = "、".join(missing)
            return QuestTurn(
                reply=f"铁手要的{missing_str}我这都有。你可以点右上角商店直接买，或者跟我说买{missing_str}。",
                quest_id=line.quest_id,
                step_id=step.step_id,
                notice=f"💡 可点击右上角商店按钮购买{missing_str}，或对老赵说「买{missing_str}」。",
                blocking=True,
            )

        # ── 旧版购买步骤兼容：如果步骤仍有 cost_gold + give_items ──
        if step.give_items and step.cost_gold > 0:
            already_has = all(inventory.get(item, 0) > 0 for item in step.give_items)
            if already_has:
                turn = self._progress(line, step)
                if turn:
                    turn.reply = f"你已经有{('、'.join(step.give_items))}了，不用再买。直接拿去给铁手吧。"
                    turn.skipped = True
                    turn.gold_change = 0
                    turn.items_gained = []
                return turn
            if gold < step.cost_gold:
                return QuestTurn(
                    reply=f"这得{step.cost_gold}金币，你身上只有{gold}金币。钱不够的话，可以去找莉莉或老赵打零工赚点金币，攒够了再来。",
                    quest_id=line.quest_id,
                    step_id=step.step_id,
                    notice=self.hint(line.quest_id),
                    blocking=True,
                )

        return self._progress(line, step)

    @staticmethod
    def _completed_reply(npc_id: str) -> str:
        """任务完成后，根据NPC身份返回自然的回复（覆盖旧的任务引导对话）。"""
        replies = {
            "iron_hand": "炉钳已经修好了，多亏你帮忙。以后要打造装备随时来找我，给你算便宜。",
            "zhao": "听说铁手的炉钳修好了，你帮了大忙啊。还要看看别的吗？",
            "lily": "听说了，你帮铁手修好了炉钳，真能干。来喝杯茶歇歇？",
            "marcus": "铁手的炉钳修好了，村里的事就得靠大家互相帮忙。做得好。",
        }
        return replies.get(npc_id, "那件事已经办妥了，多谢。")

    @staticmethod
    def _is_proxy_request(text: str, target_name: str) -> bool:
        """检测玩家是否在让当前NPC帮忙找另一个NPC（代办请求）"""
        proxy_patterns = ["帮我把", "帮我去", "帮我叫", "帮我找", "帮我问",
                          "你能帮我把", "你去把", "你去叫", "你帮叫",
                          "能不能帮", "帮我喊", "帮我通知", "叫他过来", "把她叫来"]
        if not any(p in text for p in proxy_patterns):
            return False
        return target_name in text

    def hint(self, quest_id: str = "") -> str:
        line = self.quest_lines.get(quest_id) if quest_id else self._first_incomplete_line()
        if line is None:
            return "所有任务线已完成。可以查看 status，观察 NPC 独立记忆和信息传播结果。"
        step = line.current_step()
        if step is None:
            return f"{line.title}已完成。"
        return f"{line.title}：{step.instruction}"

    def status_line(self) -> str:
        parts = []
        for line in self.quest_lines.values():
            step = line.current_step()
            done = len(line.history)
            total = len(line.steps)
            if step is None:
                parts.append(f"{line.title}：已完成 {done}/{total}")
            else:
                parts.append(f"{line.title}：进度 {done}/{total}，下一步：{step.instruction}")
        return "\n".join(parts)

    def report(self) -> str:
        lines = ["任务线"]
        for line in self.quest_lines.values():
            lines.append(f"  [{line.title}] {'已完成' if line.completed else '进行中'}")
            step = line.current_step()
            if step is not None:
                lines.append(f"    当前目标: {step.instruction}")
            if line.history:
                lines.append("    已完成步骤:")
                for item in line.history:
                    lines.append(f"      - {item}")
        return "\n".join(lines)

    def consume_notice(self) -> str:
        notice = self._last_notice
        self._last_notice = ""
        return notice

    def set_notice(self, notice: str):
        self._last_notice = notice

    def serialize_state(self) -> dict:
        """Serialize quest state for saving."""
        return {
            qid: {
                "current_index": line.current_index,
                "completed": line.completed,
                "history": list(line.history),
            }
            for qid, line in self.quest_lines.items()
        }

    def deserialize_state(self, data: dict):
        """Restore quest state from saved data."""
        for qid, state in data.items():
            if qid in self.quest_lines:
                line = self.quest_lines[qid]
                line.current_index = state.get("current_index", 0)
                line.completed = state.get("completed", False)
                line.history = list(state.get("history", []))

    def get_quest_details(self) -> list:
        """Get structured quest details for frontend display."""
        result = []
        for line in self.quest_lines.values():
            steps_info = []
            for i, step in enumerate(line.steps):
                steps_info.append({
                    "index": i,
                    "step_id": step.step_id,
                    "title": step.title,
                    "npc_id": step.npc_id,
                    "npc_name": step.npc_name,
                    "instruction": step.instruction,
                    "next_hint": step.next_hint,
                    "status": "completed" if i < line.current_index else ("active" if i == line.current_index else "locked"),
                })
            result.append({
                "quest_id": line.quest_id,
                "title": line.title,
                "current_index": line.current_index,
                "total_steps": len(line.steps),
                "completed": line.completed,
                "steps": steps_info,
            })
        return result

    def _progress(self, line: QuestLine, step: QuestStep) -> Optional[QuestTurn]:
        with self._lock:
            if line.completed or line.current_index >= len(line.steps):
                return None  # Already completed by another call
            line.history.append(f"{step.title}: {step.instruction}")
            line.current_index += 1
            if line.current_index >= len(line.steps):
                line.completed = True
        notice = self.hint(line.quest_id)
        return QuestTurn(
            reply=step.reply,
            quest_id=line.quest_id,
            step_id=step.step_id,
            progressed=True,
            notice=notice,
            gold_change=step.reward_gold - step.cost_gold,
            items_gained=list(step.give_items) if step.give_items else None,
            items_consumed=list(step.require_items) if step.require_items else None,
        )

    def _first_incomplete_line(self) -> Optional[QuestLine]:
        for line in self.quest_lines.values():
            if not line.completed:
                return line
        return None

    @classmethod
    def _matches_step(cls, step: QuestStep, text: str) -> bool:
        return any(keyword in text for keyword in step.trigger_keywords)

    @classmethod
    def _line_relevant(cls, line: QuestLine, text: str) -> bool:
        step = line.current_step()
        step_keywords = step.trigger_keywords if step else ()
        return any(keyword in text for keyword in (*line.keywords, *step_keywords))
