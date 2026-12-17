"""
NPCAgent — 游戏 NPC 智能体

每个 NPC 是一个独立的 Agent，拥有自己的 Brainary 三层记忆系统。
感知 -> 记忆检索 -> 决策 -> 对话生成 的完整 Agent 循环。
"""
from __future__ import annotations

import difflib
import time
from enum import Enum
from typing import Any, Dict, List, Optional

from brainary_mas.memory.memory_system import MemorySystem
from brainary_mas.memory.config import MemoryConfig


class NPCRole(Enum):
    """NPC 角色类型"""
    ELDER = "elder"
    INNKEEPER = "innkeeper"
    MERCHANT = "merchant"
    BLACKSMITH = "blacksmith"
    GUARD = "guard"
    VILLAGER = "villager"
    MYSTERIOUS = "mysterious"


ROLE_PROFILES = {
    NPCRole.ELDER: {"title": "长老", "personality": "睿智、公正、谨慎", "greeting": "年轻人，欢迎来到我们的村庄。"},
    NPCRole.INNKEEPER: {"title": "旅店老板", "personality": "热情、八卦、消息灵通", "greeting": "欢迎光临！住店还是吃饭？"},
    NPCRole.MERCHANT: {"title": "商人", "personality": "精明、健谈、看人下菜", "greeting": "来看看我的货，都是好东西！"},
    NPCRole.BLACKSMITH: {"title": "铁匠", "personality": "直爽、豪迈、记恩", "greeting": "需要打造点什么？"},
    NPCRole.GUARD: {"title": "守卫", "personality": "警惕、忠诚、严肃", "greeting": "站住，报上名来。"},
    NPCRole.VILLAGER: {"title": "村民", "personality": "朴实、好奇、爱传话", "greeting": "你好啊，你是新来的吗？"},
    NPCRole.MYSTERIOUS: {"title": "神秘人", "personality": "神秘、深不可测", "greeting": "你终于来了……我等你很久了。"},
}


class NPCAgent:
    """NPC 智能体 —— 拥有三层记忆的独立 Agent"""

    def __init__(self, npc_id: str, name: str, role: NPCRole,
                 memory: Optional[MemorySystem] = None,
                 store_dir: str = "",
                 use_llm: bool = False):
        self.use_llm = use_llm
        self.llm_client = None
        if use_llm:
            try:
                from brainary_mas.utils.llm_client import LLMClient
                self.llm_client = LLMClient()
                if not self.llm_client.check_available():
                    print(f"  [警告] {name}: Ollama服务或模型不可用，将使用模板回应")
                    self.llm_client = None
                    self.use_llm = False
            except Exception as e:
                print(f"  [警告] {name}: LLM加载失败: {e}")
                self.use_llm = False
        self.npc_id = npc_id
        self.name = name
        self.role = role
        self.profile = ROLE_PROFILES[role]
        self.memory = memory or MemorySystem(npc_name=name, npc_role=self.profile["title"],
                                              config=(MemoryConfig(store_dir=store_dir) if store_dir else None))
        self.is_active: bool = True
        self.last_interaction_time: float = 0.0
        self.total_interactions: int = 0
        self._fixed_dialogue: Dict[str, str] = {}
        self._quest_state: Dict[str, Any] = {}  # 当前任务状态（由场景注入）

    def set_fixed_dialogue(self, trigger: str, response: str):
        self._fixed_dialogue[trigger.lower()] = response

    def set_quest_state(self, state: Dict[str, Any]):
        """设置当前任务状态，用于 LLM 上下文感知"""
        self._quest_state = state or {}

    def perceive(self, player_action: str, player_intent: str = "") -> Dict[str, Any]:
        self.memory.add_player_action(player_action, player_intent)
        self.total_interactions += 1
        self.last_interaction_time = time.time()
        return {"action": player_action, "intent": player_intent,
                "npc": self.name, "timestamp": self.last_interaction_time}

    def decide(self, query: str = "") -> Dict[str, Any]:
        return self.memory.get_planning_context(query)

    def respond_brainary(self, player_input: str) -> str:
        """Brainary 模式：基于三层记忆生成回应"""
        context = self.memory.get_planning_context(player_input)
        # 注入任务状态到上下文，让 LLM 感知当前任务进度
        if self._quest_state:
            context["quest_state"] = self._quest_state
        
        if self.use_llm and self.llm_client:
            llm_response = self.llm_client.generate_response(
                npc_name=self.name,
                npc_role=self.profile["title"],
                personality=self.profile["personality"],
                player_input=player_input,
                context=context,
            )
            if llm_response:
                return llm_response
        
        return self._generate_response(player_input, context)

    def respond_baseline(self, player_input: str) -> str:
        """Baseline 模式：无记忆，固定回应"""
        for trigger, response in self._fixed_dialogue.items():
            if trigger in player_input.lower():
                return response
        import random
        defaults_by_role = {
            NPCRole.BLACKSMITH: ["工具和武器都能修，但先说清楚你要什么。", "铁匠铺今天很忙，有事直说。"],
            NPCRole.INNKEEPER: ["住店、吃饭、打听消息都行，先说你要哪样。", "老橡树旅店开着门，客人先进来歇歇。"],
            NPCRole.MERCHANT: ["药水、干粮、绳索都有，想买什么？", "看货可以，价钱按牌子上来。"],
            NPCRole.ELDER: ["村里的事要慢慢说，你先讲重点。", "如果是任务，先去村口看看情况。"],
        }
        defaults = defaults_by_role.get(self.role, ["你好，有事就说吧。"])
        return random.choice(defaults)

    def _generate_response(self, player_input: str, context: Dict[str, Any]) -> str:
        """基于记忆上下文生成 NPC 回应"""
        npc_name = self.name
        title = self.profile["title"]
        personality = self.profile["personality"]
        reputation = context.get("reputation", "")
        memories = context.get("episodic_memories", [])
        recent_conv = context.get("recent_conversation", [])
        has_memory = len(memories) > 0
        has_recent_talk = len(recent_conv) > 0
        text = player_input.strip()

        # ── 个人记忆优先于通用世界知识 ──────────────────────────────────
        # 确定性知识层回答的是"世界事实"（地点、价格、菜单），情景记忆回答的是
        # "玩家自己的事"。玩家明确在问自己的事时，个人事实应优先，否则会出现
        # "我妹妹在哪里工作"被回答成村庄地理这类记忆被遮蔽的情况。
        if has_memory and self._is_personal_question(text):
            for episode in memories:
                recall = self._recall_line(episode.get("summary", ""), player_input)
                if recall:
                    return f"我记得你，{recall}。这回有啥事？"

        try:
            from brainary_mas.utils.llm_client import DialoguePolicy
            intent, slot = DialoguePolicy.classify(player_input, context)
            deterministic = DialoguePolicy.deterministic_reply(
                npc_name, title, player_input, context, intent, slot
            )
            if deterministic:
                return deterministic
        except Exception:
            pass

        if text in ("你好", "您好", "嗨", "hello", "Hello") and not has_memory:
            return self._get_first_meeting_line(npc_name, title, personality)
        if self.role == NPCRole.BLACKSMITH and any(k in text for k in ("帮你修复", "修复工具", "帮你修", "帮忙修", "帮忙", "帮你")):
            # Don't trigger quest dialogue if player is asking about rewards/payment
            if not any(k in text for k in ("报酬", "奖励", "赏", "好处", "回报", "谢礼")):
                return "你愿意帮忙？那太好了。炉钳裂得厉害，缺一捆绳索和一瓶松油。你去集市找老赵拿，回来交给我。"
        if self.role == NPCRole.MERCHANT and any(k in text for k in ("买东西", "看看货", "买点")):
            if context.get("world_events"):
                return "听说你刚帮过铁手。来，我给你按熟人价算。"
            return "看货可以。药水、干粮、绳索都有，你想买哪样？"

        if "信任" in reputation and "信任度0" not in reputation:
            if "帮助" in player_input or "帮忙" in player_input:
                return "你上次帮了我大忙，这次该我还你了。说吧，要我做什么？"
            return "你来了正好，我这正缺个靠谱的人。"

        elif "不信任" in reputation or "不友善" in reputation:
            if "交易" in player_input or "买" in player_input:
                return "上次那笔账还没算清呢。先钱后货。"
            return "你这趟来，最好是真有正事。"

        elif has_memory:
            ep = memories[0]
            recall = self._recall_line(ep.get("summary", ""), player_input)
            if ep.get("success"):
                if recall:
                    return f"我记得你，{recall}。这回有啥事？"
                return "我记得你，上次的事办得不错。这回有啥事？"
            else:
                return "我记得你来过。上次事没办成，这回想重新试试？"

        elif has_recent_talk:
            if text in ("好", "行", "可以", "要") or any(k in text for k in ("我要住", "我要买", "住店", "买东西")):
                return "行，那我给你安排。你再说清楚要哪一种。"
            return "这事我明白了。你想先从哪儿问起？"

        else:
            return self._get_first_meeting_line(npc_name, title, personality)

    @staticmethod
    def _is_personal_question(text: str) -> bool:
        """判断玩家是否在询问自己的事：含"我"且带疑问语气。

        用于让个人记忆优先于通用世界知识层。"我要买绳索"这类祈使句不含疑问
        标记，不会被误判。
        """
        if "我" not in text:
            return False
        if "？" in text or "?" in text:
            return True
        markers = ("吗", "呢", "什么", "哪里", "哪儿", "怎么", "多少",
                   "谁", "哪", "几", "何时", "还记得", "记得")
        return any(marker in text for marker in markers)

    @staticmethod
    def _recall_line(summary: str, current_input: str = "") -> str:
        """把内部摘要转成对玩家说的自然语言，失败时返回空串。

        情景记忆的摘要形如 ``玩家:我叫阿泽→莉莉:我记住了。``，早期实现直接截取
        前 15 个字符拼进回复，玩家会看到"上次玩家:我叫阿泽，来自北境雪原。干得不错"
        这种内部格式，且句子被硬截断。这里只取玩家原话并包成自然表达。

        以下情况返回空串，由调用方改用通用话术：
        * 摘要不是对话摘要（例如只有任务描述）；
        * 解析出的玩家原话是疑问句，或与玩家当前这句话高度重复——把玩家刚问的
          问题复述成"你上次说过"是明显的答非所问。
        """
        text = (summary or "").strip()
        if not text or ("玩家:" not in text and "玩家：" not in text):
            return ""

        first = text.split("；")[0]
        player_part = first.split("玩家:", 1)[1] if "玩家:" in first else first.split("玩家：", 1)[1]
        if "→" in player_part:
            player_part = player_part.split("→", 1)[0]
        player_part = player_part.strip().strip("。！？!?")

        if not player_part:
            return ""
        if player_part.endswith(("吗", "呢")) or "？" in player_part or "?" in player_part:
            return ""
        if current_input:
            current = current_input.strip().strip("。！？!?")
            if difflib.SequenceMatcher(None, player_part, current).ratio() > 0.6:
                return ""

        if len(player_part) > 40:
            player_part = player_part[:40].rstrip("，、, ") + "…"
        return f"你上次说过「{player_part}」"

    def _get_first_meeting_line(self, npc_name: str, title: str, personality: str) -> str:
        """首次见面的开场白"""
        lines = {
            NPCRole.ELDER: "嗯，生面孔啊，打哪儿来的？",
            NPCRole.INNKEEPER: "哟，来客人了！住店还是先吃点东西？",
            NPCRole.MERCHANT: "新面孔！来来来，我这有好东西。",
            NPCRole.BLACKSMITH: "哟，新来的？武器坏了包在我身上。",
            NPCRole.MYSTERIOUS: "你总算来了，我等你很久了。",
        }
        return lines.get(self.role, "你好啊。")

    def gossip_with(self, other_npc: "NPCAgent", topic: str) -> str:
        """与其他 NPC 交换信息"""
        memories = self.memory.episodic.retrieve(topic, top_k=2)
        if len(memories) == 0:
            return ""
        for ep in memories:
            other_npc.memory.semantic.add_world_event(f"从{self.name}听说: {ep.task_instruction[:50]}")
        self.memory.semantic.add_relationship(other_npc.npc_id, affinity_delta=0.05,
                                              memory=f"分享了关于{topic}的信息")
        return f"{self.name}对{other_npc.name}说了些关于{topic}的事。"

    def get_status(self) -> Dict[str, Any]:
        return {
            "id": self.npc_id, "name": self.name, "role": self.role.value,
            "title": self.profile["title"], "personality": self.profile["personality"],
            "total_interactions": self.total_interactions, "is_active": self.is_active,
            "memory_snapshot": self.memory.snapshot(),
        }
