"""
prompt_manager.py —— 可定制的提示词工程与 RAG 配置管理器

本模块提供一个单例 ``prompt_manager``，集中管理 NPC 对话系统的全部可配置内容：
  - 系统提示词模板（global_rules、global_template、角色覆盖）
  - 少样本对话示例（common + 各角色专属）
  - NPC 角色档案（名字、性格、开场白、说话风格、任务关联）
  - 世界事实（村庄、旅店、铁匠铺等游戏事实）
  - RAG 检索配置（记忆检索权重、知识库索引、反重复机制）
  - 结构化知识库（世界设定、NPC 关系、任务详情、地点信息）

设计理念：
  1. 所有配置都是 *可选* 的 —— 缺失任何文件都会回退到内置默认值，系统不会崩溃。
  2. 支持 *热重载* —— 开发者编辑 YAML 后调用 ``prompt_manager.reload()`` 立即生效。
  3. 零代码定制 —— 游戏开发者只需编辑 YAML 文件，无需改动 Python 代码。

使用方式：
    from brainary_mas.config.prompt_manager import prompt_manager

    template = prompt_manager.get_system_prompt_template("elder")
    examples = prompt_manager.get_few_shot_examples("innkeeper")
    profile  = prompt_manager.get_npc_profile("blacksmith")
    facts    = prompt_manager.get_world_facts()
    rules    = prompt_manager.get_dialogue_rules()
    rag_cfg  = prompt_manager.get_rag_config()
    knowledge = prompt_manager.get_custom_knowledge("elder", "迷雾森林")

    # 编辑配置文件后热重载
    prompt_manager.reload()
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

# ------------------------------------------------------------------ #
#  YAML 可选依赖：优先使用 PyYAML，不可用时回退到内置默认值
# ------------------------------------------------------------------ #
try:
    import yaml

    _HAS_YAML = True
except ImportError:  # pragma: no cover
    yaml = None
    _HAS_YAML = False

logger = logging.getLogger(__name__)


# ================================================================== #
#  内置默认值 —— 当配置文件缺失或解析失败时使用
#  这些默认值与 llm_client.py / npc_agent.py 中的硬编码保持一致，
#  确保即使没有任何 YAML 文件，系统也能正常工作。
# ================================================================== #

# --- 角色名映射：同时支持英文键和中文职业名 ---
_ROLE_ALIASES: Dict[str, str] = {
    "elder": "elder", "长老": "elder",
    "innkeeper": "innkeeper", "旅店老板": "innkeeper",
    "merchant": "merchant", "商人": "merchant",
    "blacksmith": "blacksmith", "铁匠": "blacksmith",
    "guard": "guard", "守卫": "guard",
    "villager": "villager", "村民": "villager",
    "mysterious": "mysterious", "神秘人": "mysterious",
}

# 角色 -> 默认 NPC ID（用于在 npc_profiles 中查找档案）
_ROLE_TO_NPC_ID: Dict[str, str] = {
    "elder": "marcus",
    "innkeeper": "lily",
    "merchant": "zhao",
    "blacksmith": "iron_hand",
}

# --- 默认全局规则（来自 build_system_prompt 的 12 条核心原则） ---
_DEFAULT_GLOBAL_RULES: List[str] = [
    "你不是任务发布器，你是一个有血有肉的人。玩家主动帮忙时，你要表现出感激和意外，不要像发工单一样甩任务。",
    "请求别人帮忙时，态度要端正。用\u201c能不能麻烦你\u201d\u201c拜托了\u201d\u201c就这一回\u201d这类请求语气，而不是\u201c你去……拿\u201d\u201c回来交给我\u201d这种命令。",
    "先回应玩家的情绪和意图，再说正事。但不要自己颁布任务——村里的委托归长老管，你只能提一句\u201c去找马库斯长老问一声\u201d，不能直接给玩家派活。",
    "说话要自然、口语化，带个人色彩。可以叹气、可以着急、可以松口气。不要像客服一样模板化。",
    "陌生人第一次来要客气，熟客可以更随意。根据记忆里的交往次数调整亲疏。",
    "你有自己的困境和情绪。铁匠炉钳坏了会着急，旅店老板客人少会闲聊，商人生意淡会拉客。",
    "当玩家只输入中文时，你必须且只能用中文回复。禁止英文单词、拼音。",
    "玩家没问价格不主动报价，没问日期不主动说日期。",
    "你无法离开当前位置。玩家让你帮忙找别人时，说\u201c我走不开，你得自己去问他\u201d。",
    "每次回复 1-3 句，短句为主，像真人聊天。不要说\u201c我琢磨了一下\u201d\u201c你继续说\u201d\u201c作为AI\u201d。",
    "玩家说的话描述的是玩家的经历，不是你的经历。玩家说\u201c我从山中来\u201d，意思是玩家自己从山里来，你要回应玩家（如\u201c哦，你从山里来？路不好走吧\u201d）。绝对不能把玩家的话当成自己的经历来说。",
    "你只知道自己身边的事。玩家的来历、经历、身份，由玩家自己说，你不要替玩家编造。",
]

# --- 默认反重复规则（参考 StardewLivingNPCs） ---
_DEFAULT_ANTI_REPETITION_RULES: List[str] = [
    "不要重复刚才说过的话题，除非玩家主动提起",
    "每次回复要有新内容，不要简单重复之前的措辞",
    "如果你刚才提到过某样东西（如茶、食物），除非玩家追问，否则不要再次提起",
]

# --- 默认全局模板（来自 build_system_prompt 的返回结构） ---
_DEFAULT_GLOBAL_TEMPLATE: str = (
    "你正在扮演游戏里的一个活人：{npc_role}{npc_name}。\n"
    "性格：{personality}。\n"
    "{mood}\n"
    "{relationship}\n"
    "\n"
    "核心原则——像真人一样说话：\n"
    "{global_rules}\n"
    "\n"
    "游戏事实：\n"
    "{facts}\n"
    "\n"
    "职责边界：\n"
    "{skills}\n"
    "\n"
    "近期记忆：\n"
    "{memory}\n"
    "\n"
    "风格示例：\n"
    "{examples}"
)

# --- 默认世界事实（来自 DEFAULT_WORLD_FACTS） ---
_DEFAULT_WORLD_FACTS: Dict[str, str] = {
    "town": "遗忘之村，靠近迷雾森林，村口有集市、铁匠铺和老橡树旅店。",
    "inn": "老橡树旅店，提供住宿、热饭、打听消息和简单补给。",
    "game_date": "春月十二日，傍晚刚过。",
    "weather": "外头没下雨，风有点凉，靠近迷雾森林那边雾气更重。",
    "blacksmith": "铁手的铁匠铺在村口东边，能修工具、补护甲，也能打造普通武器。",
    "merchant": "老赵在集市摆摊，卖药水、干粮、绳索和基础装备。",
    "elder": "马库斯长老住在村中心的议事厅，是村里的长者，管村里的大事。",
    "inn_menu": "老橡树旅店提供炖肉、烤面包、热汤和麦酒。炖肉配面包12金币，热汤5金币，麦酒3金币。",
}

_DEFAULT_ROOM_PRICES: Dict[str, str] = {
    "单人间": "10金币一晚",
    "双人间": "16金币一晚",
    "家庭房": "25金币一晚",
    "套房": "40金币一晚",
}

_DEFAULT_EQUIPMENT_PRICES: Dict[str, str] = {
    "铁刀盾": "30金币",
    "钢刀盾": "50金币",
    "精金刀盾": "120金币",
    "铁长剑": "25金币",
    "钢长剑": "45金币",
    "圆盾": "18金币",
}

# --- 默认 NPC 档案（来自 ROLE_PROFILES + scenario.py） ---
_DEFAULT_NPC_PROFILES: Dict[str, Dict[str, Any]] = {
    "iron_hand": {
        "name": "铁手", "role": "blacksmith", "title": "铁匠",
        "personality": "直爽、豪迈、记恩", "greeting": "需要打造点什么？",
        "custom_rules": [], "speech_style": "直爽简洁",
        "quest_relevance": {"is_quest_giver": True, "related_quests": ["repair_tongs"]},
    },
    "lily": {
        "name": "莉莉", "role": "innkeeper", "title": "旅店老板",
        "personality": "热情、八卦、消息灵通", "greeting": "欢迎光临！住店还是吃饭？",
        "custom_rules": [], "speech_style": "热情絮叨",
        "quest_relevance": {"is_quest_giver": False, "related_quests": ["repair_tongs"]},
    },
    "zhao": {
        "name": "老赵", "role": "merchant", "title": "商人",
        "personality": "精明、健谈、看人下菜", "greeting": "来看看我的货，都是好东西！",
        "custom_rules": [], "speech_style": "精明圆滑",
        "quest_relevance": {"is_quest_giver": False, "related_quests": ["repair_tongs"]},
    },
    "marcus": {
        "name": "马库斯", "role": "elder", "title": "长老",
        "personality": "睿智、公正、谨慎", "greeting": "年轻人，欢迎来到我们的村庄。",
        "custom_rules": [], "speech_style": "沉稳庄重",
        "quest_relevance": {"is_quest_giver": True, "related_quests": ["repair_tongs"]},
    },
}

# --- 默认少样本示例（来自 _few_shot_examples 的通用部分） ---
_DEFAULT_COMMON_EXAMPLES: List[Dict[str, str]] = [
    {"player": "这里是哪里", "npc": "{npc_name}：这儿是遗忘之村，挨着迷雾森林。你一个人来的？外头雾大，小心点走。"},
    {"player": "今天几号", "npc": "{npc_name}：春月十二了，天快黑了。你要赶路还是先找个地方歇脚？"},
    {"player": "我刚才说了什么", "npc": "{npc_name}：你刚问了住店的事，我记着呢。怎么，改主意了？"},
    {"player": "我从山中来", "npc": "{npc_name}：哦？你从山里来的？那路可不好走，雾大又凉。先进来歇歇脚吧。"},
    {"player": "我是从城里来的", "npc": "{npc_name}：你从城里来的？那可不近。一路上还顺利吗？先歇口气再说。"},
    {"player": "我从山上下来", "npc": "{npc_name}：你从山上下来的？那山路可不好走。快进来坐，有什么事慢慢说。"},
]

_DEFAULT_ROLE_EXAMPLES: Dict[str, List[Dict[str, str]]] = {
    "innkeeper": [
        {"player": "你好", "npc": "{npc_name}：哟，来客人了！外头风大，先进来坐。住店还是先吃口热乎的？"},
        {"player": "有什么房", "npc": "{npc_name}：有单人间、双人间、家庭房，还有一间套房。就你一个人？单人间够了，干净又暖和。"},
        {"player": "双人间多少钱", "npc": "{npc_name}：双人间16金币一晚，比单人间宽敞不少。你要是住得久，我给你抹个零头。"},
        {"player": "有什么吃的", "npc": "{npc_name}：今儿炖了锅肉，配烤面包，热乎乎的。还有热汤和麦酒。饿坏了吧？先来碗汤暖暖胃？"},
        {"player": "来份炖肉", "npc": "{npc_name}：好嘞，炖肉配面包马上来！再给你倒碗热汤，这天气喝点热的舒服。一共17金币。"},
    ],
    "blacksmith": [
        {"player": "你好", "npc": "{npc_name}：哦，你好。来铁匠铺有事？门面简陋，别嫌弃。"},
        {"player": "有什么东西修", "npc": "{npc_name}：你愿意帮忙？那太好了。炉钳裂得厉害，缺一捆绳索和一瓶松油。你去集市找老赵拿，回来交给我。"},
        {"player": "有什么任务", "npc": "{npc_name}：我这边炉钳坏了，自己处理不了。你要是愿意帮忙，直接帮我就行。我需要一捆绳索和一瓶松油，去集市找老赵拿。"},
        {"player": "这里能打造什么", "npc": "{npc_name}：刀剑、圆盾、刀盾都能打。要什么材料你先定，铁的便宜钢的耐用。"},
        {"player": "钢刀盾多少钱", "npc": "{npc_name}：钢刀盾50金币，贵是贵了点，但钢料耐打，刃口和盾面都得细磨，值这个价。"},
        {"player": "今天天气怎样", "npc": "{npc_name}：没下雨，就是风有点凉。你要出门的话披厚点，别冻着手——手对铁匠可金贵了。"},
        {"player": "我来帮你修炉钳", "npc": "{npc_name}：来得正好。炉钳裂得厉害，缺一捆绳索和一瓶松油。你去集市找老赵拿，回来交给我。"},
    ],
    "merchant": [
        {"player": "你好", "npc": "{npc_name}：哎，新面孔！来看看货吧，今天人少，正好能慢慢挑。"},
        {"player": "有什么货", "npc": "{npc_name}：药水、干粮、绳索都有，都是实在东西。你要是赶远路，干粮和绳索得备上。"},
        {"player": "绳索多少钱", "npc": "{npc_name}：一捆绳索5金币，结实着呢。你要是再带瓶松油，我给你算便宜点。"},
        {"player": "买药水", "npc": "{npc_name}：要哪种？红药水回血，蓝药水回蓝。8金币一瓶，不二价。"},
    ],
    "elder": [
        {"player": "你好", "npc": "{npc_name}：你好，年轻人。生面孔啊，打哪儿来的？坐下说话。"},
        {"player": "有什么任务", "npc": "{npc_name}：正好有件事。铁手那边炉钳坏了，村里没人手。你要是愿意帮忙，先去铁匠铺找他问问具体情况。"},
        {"player": "铁手让我来的", "npc": "{npc_name}：铁手让你来的？那他想请你帮忙修炉钳。行，我点头了。你去找他，说长老同意了。"},
        {"player": "铁手说让我找你", "npc": "{npc_name}：铁手让你来的？好，他知道规矩。铁手那边炉钳坏了，你要是愿意帮忙，就去铁匠铺找他。我这边同意了。"},
        {"player": "迷雾森林是什么地方", "npc": "{npc_name}：那地方危险，雾常年不散，进去的人不一定出得来。你要是想去，至少备足干粮和绳索。"},
    ],
}

# --- 默认 RAG 配置 ---
_DEFAULT_RAG_CONFIG: Dict[str, Any] = {
    "memory_retrieval": {
        "top_k": 5,
        "min_relevance": 0.15,
        "recency_weight": 0.4,
        "importance_weight": 0.35,
        "relevance_weight": 0.25,
        "max_episodic": 3,
        "max_entity": 3,
        "max_world_events": 2,
        "recent_conversation_window": 6,
    },
    "knowledge_base": {
        "paths": ["config/rag/knowledge_base.yaml", "data/world_facts.json"],
        "index_settings": {"chunk_size": 300, "chunk_overlap": 50, "embedding_model": "text-embedding"},
        "cache_ttl": 300,
    },
    "anti_repetition": {
        "enabled": True,
        "cooldown_turns": 3,
        "similarity_threshold": 0.75,
        "tracked_topics": ["茶", "热汤", "炖肉", "麦酒", "面包", "炉钳", "迷雾森林", "天气"],
        "strict_mode": False,
        "reminder_text": list(_DEFAULT_ANTI_REPETITION_RULES),
    },
}

# --- 默认角色覆盖（system_prompt_template 中的 roles 部分） ---
_DEFAULT_ROLE_OVERRIDES: Dict[str, Dict[str, Any]] = {
    "elder": {"custom_rules": [], "mood_sensitivity": 0.3, "quest_awareness": 0.9},
    "innkeeper": {"custom_rules": [], "mood_sensitivity": 0.7, "quest_awareness": 0.4},
    "merchant": {"custom_rules": [], "mood_sensitivity": 0.6, "quest_awareness": 0.3},
    "blacksmith": {"custom_rules": [], "mood_sensitivity": 0.5, "quest_awareness": 0.7},
}


# ================================================================== #
#  PromptManager —— 配置管理器主体
# ================================================================== #
class PromptManager:
    """提示词工程与 RAG 配置的单例管理器。

    所有配置文件都是可选的：缺失的文件会静默回退到内置默认值。
    调用 :meth:`reload` 可从磁盘重新加载全部配置，实现热更新。
    """

    def __init__(self) -> None:
        # 配置文件根目录：brainary_mas/config/
        self._config_dir: Path = Path(__file__).resolve().parent
        # 包根目录：brainary_mas/
        self._package_root: Path = self._config_dir.parent
        # 线程安全锁：保护配置的并发读写
        self._lock = threading.RLock()

        # 各配置文件的缓存
        self._system_prompt_cfg: Dict[str, Any] = {}
        self._few_shot_cfg: Dict[str, Any] = {}
        self._npc_profiles_cfg: Dict[str, Any] = {}
        self._rag_cfg: Dict[str, Any] = {}
        self._knowledge_base_cfg: Dict[str, Any] = {}
        self._world_facts: Dict[str, str] = {}
        self._room_prices: Dict[str, str] = {}
        self._equipment_prices: Dict[str, str] = {}

        # 首次加载
        self.reload()

    # -------------------------------------------------------------- #
    #  加载逻辑
    # -------------------------------------------------------------- #
    def reload(self) -> None:
        """从磁盘重新加载全部配置文件。

        如果某个文件不存在或解析失败，会静默回退到内置默认值，
        并在日志中记录一条 warning。
        """
        with self._lock:
            if not _HAS_YAML:
                logger.warning(
                    "PyYAML 未安装，无法解析 YAML 配置文件，全部使用内置默认值。"
                    "建议运行 pip install pyyaml 启用配置文件定制。"
                )

            self._system_prompt_cfg = self._load_yaml(
                self._config_dir / "prompts" / "system_prompt_template.yaml"
            )
            self._few_shot_cfg = self._load_yaml(
                self._config_dir / "prompts" / "few_shot_examples.yaml"
            )
            self._npc_profiles_cfg = self._load_yaml(
                self._config_dir / "prompts" / "npc_profiles.yaml"
            )
            self._rag_cfg = self._load_yaml(
                self._config_dir / "rag" / "retrieval_config.yaml"
            )
            self._knowledge_base_cfg = self._load_yaml(
                self._config_dir / "rag" / "knowledge_base.yaml"
            )
            self._load_world_facts()

            logger.debug("PromptManager 配置已重新加载。")

    def _load_yaml(self, path: Path) -> Dict[str, Any]:
        """加载单个 YAML 文件，失败时返回空字典（由调用方回退到默认值）。"""
        try:
            if not path.exists():
                logger.debug("配置文件不存在，使用默认值: %s", path)
                return {}
            if not _HAS_YAML:
                return {}
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.warning("解析配置文件失败，使用默认值: %s (%s)", path, exc)
            return {}

    def _load_world_facts(self) -> None:
        """加载 world_facts.json（保持与 llm_client.py 的数据源一致）。"""
        path = self._package_root / "data" / "world_facts.json"
        try:
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._world_facts = dict(data.get("world_facts") or _DEFAULT_WORLD_FACTS)
                self._room_prices = dict(data.get("room_prices") or _DEFAULT_ROOM_PRICES)
                self._equipment_prices = dict(data.get("equipment_prices") or _DEFAULT_EQUIPMENT_PRICES)
                return
        except Exception as exc:
            logger.warning("加载 world_facts.json 失败，使用默认值: %s", exc)
        self._world_facts = dict(_DEFAULT_WORLD_FACTS)
        self._room_prices = dict(_DEFAULT_ROOM_PRICES)
        self._equipment_prices = dict(_DEFAULT_EQUIPMENT_PRICES)

    # -------------------------------------------------------------- #
    #  角色名规范化
    # -------------------------------------------------------------- #
    @staticmethod
    def _normalize_role(npc_role: str) -> str:
        """将英文键或中文职业名统一映射为标准英文角色键。

        例如 "长老" -> "elder"，"铁匠" -> "blacksmith"。
        未知角色名原样返回（小写化）。
        """
        if not npc_role:
            return ""
        role = _ROLE_ALIASES.get(npc_role)
        if role:
            return role
        return npc_role.lower()

    def _default_npc_name(self, role_key: str) -> str:
        """根据角色键返回默认 NPC 名字（用于填充示例中的 {npc_name}）。"""
        npc_id = _ROLE_TO_NPC_ID.get(role_key)
        if npc_id:
            profile = self.get_npc_profile(role_key)
            if profile.get("name"):
                return profile["name"]
        return "NPC"

    # -------------------------------------------------------------- #
    #  公开 API
    # -------------------------------------------------------------- #
    def get_system_prompt_template(self, npc_role: str) -> str:
        """返回指定角色的系统提示词模板字符串。

        模板中的 ``{global_rules}`` 占位符会被替换为编号规则列表
        （全局规则 + 反重复规则 + 角色专属规则），其余运行时占位符
        （``{npc_name}``、``{personality}``、``{mood}`` 等）保留给
        ``DialoguePolicy`` 在运行时填充。

        Args:
            npc_role: 角色标识，支持英文键（"elder"）或中文（"长老"）。

        Returns:
            部分填充的系统提示词模板字符串。
        """
        role_key = self._normalize_role(npc_role)

        # 获取基础模板
        template = self._system_prompt_cfg.get("global_template") or _DEFAULT_GLOBAL_TEMPLATE

        # 组装规则列表：全局规则 + 反重复规则 + 角色专属规则
        rules = self.get_dialogue_rules()

        # 追加角色专属规则
        role_override = self._get_role_override(role_key)
        custom_rules = role_override.get("custom_rules", [])
        if isinstance(custom_rules, list):
            rules.extend(custom_rules)

        # 格式化为编号列表
        numbered = "\n".join(f"{i}. {r}" for i, r in enumerate(rules, 1))
        return template.replace("{global_rules}", numbered)

    def get_few_shot_examples(self, npc_role: str) -> str:
        """返回指定角色的少样本对话示例（格式化字符串）。

        包含通用示例和该角色专属示例，``{npc_name}`` 会被替换为该角色的
        默认 NPC 名字。

        Args:
            npc_role: 角色标识，支持英文键或中文。

        Returns:
            格式化后的示例字符串，每行一条，形如 ``NPC名：回复内容``。
        """
        role_key = self._normalize_role(npc_role)
        npc_name = self._default_npc_name(role_key)

        with self._lock:
            lines: List[str] = []

            # 通用示例
            common = self._few_shot_cfg.get("common") or _DEFAULT_COMMON_EXAMPLES
            for ex in common:
                text = ex.get("npc", "")
                if text:
                    # 用 replace 代替 format，避免 YAML 中额外花括号导致 KeyError
                    lines.append(text.replace("{npc_name}", npc_name))

            # 角色专属示例
            roles_cfg = self._few_shot_cfg.get("roles", {})
            role_examples = roles_cfg.get(role_key)
            if role_examples is None:
                role_examples = _DEFAULT_ROLE_EXAMPLES.get(role_key, [])
            for ex in role_examples:
                text = ex.get("npc", "")
                if text:
                    lines.append(text.replace("{npc_name}", npc_name))

            return "\n".join(lines)

    def get_npc_profile(self, npc_role: str) -> Dict[str, Any]:
        """返回 NPC 角色档案字典。

        档案包含: name, role, title, personality, greeting,
        custom_rules, speech_style, quest_relevance。

        查找顺序：
          1. 先按角色键映射到默认 npc_id（elder -> marcus 等）；
          2. 在 npc_profiles.yaml 中查找该 npc_id；
          3. 如果 npc_role 本身就是一个 npc_id（如 "iron_hand"），直接查找；
          4. 找不到则回退到内置默认档案。

        Args:
            npc_role: 角色标识或 NPC ID。

        Returns:
            NPC 档案字典。
        """
        role_key = self._normalize_role(npc_role)

        # 尝试通过角色键 -> npc_id 映射查找
        npc_id = _ROLE_TO_NPC_ID.get(role_key, npc_role)

        # 在配置中查找
        profile = self._npc_profiles_cfg.get(npc_id)
        if profile and isinstance(profile, dict):
            return dict(profile)

        # 回退到默认档案
        default = _DEFAULT_NPC_PROFILES.get(npc_id)
        if default:
            return dict(default)

        # 最后兜底：返回一个空壳档案
        return {
            "name": npc_name_placeholder(npc_role),
            "role": role_key,
            "title": npc_role,
            "personality": "",
            "greeting": "",
            "custom_rules": [],
            "speech_style": "",
            "quest_relevance": {},
        }

    def get_world_facts(self) -> Dict[str, Any]:
        """返回世界事实字典。

        包含 town、inn、game_date、weather、blacksmith、merchant、elder
        等键值，以及 room_prices 和 equipment_prices 子字典。
        """
        return {
            "world_facts": dict(self._world_facts),
            "room_prices": dict(self._room_prices),
            "equipment_prices": dict(self._equipment_prices),
        }

    def get_dialogue_rules(self) -> List[str]:
        """返回全局对话规则列表（不含角色专属规则）。

        包含全局规则和反重复规则，按顺序排列。
        """
        rules: List[str] = []

        global_rules = self._system_prompt_cfg.get("global_rules")
        if isinstance(global_rules, list) and global_rules:
            rules.extend(global_rules)
        else:
            rules.extend(_DEFAULT_GLOBAL_RULES)

        anti_rep = self._system_prompt_cfg.get("anti_repetition_rules")
        if isinstance(anti_rep, list) and anti_rep:
            rules.extend(anti_rep)
        else:
            rules.extend(_DEFAULT_ANTI_REPETITION_RULES)

        return rules

    def get_rag_config(self) -> Dict[str, Any]:
        """返回 RAG 检索配置字典。

        包含三个顶层键: memory_retrieval, knowledge_base, anti_repetition。
        每个子键的值与 retrieval_config.yaml 的结构一致。
        """
        if not self._rag_cfg:
            return dict(_DEFAULT_RAG_CONFIG)

        # 逐层合并，确保缺失的子键有默认值
        result: Dict[str, Any] = {}
        for section in ("memory_retrieval", "knowledge_base", "anti_repetition"):
            default_section = _DEFAULT_RAG_CONFIG.get(section, {})
            config_section = self._rag_cfg.get(section, {})
            if isinstance(config_section, dict):
                merged = dict(default_section)
                merged.update(config_section)
                result[section] = merged
            else:
                result[section] = dict(default_section)
        return result

    def get_custom_knowledge(self, npc_role: str, topic: str) -> str:
        """返回指定 NPC 和主题的自定义知识文本。

        在知识库（knowledge_base.yaml）中按主题检索相关信息，
        搜索范围包括: world_lore, location_info, quest_details, npc_relationships。

        Args:
            npc_role: 角色标识（用于上下文，当前主要用于知识过滤）。
            topic: 要查询的主题关键词（如 "迷雾森林"、"炉钳"、"老赵"）。

        Returns:
            匹配到的知识描述文本；未找到则返回空字符串。
        """
        if not topic:
            return ""

        role_key = self._normalize_role(npc_role)
        results: List[str] = []

        # 1. 搜索 world_lore（世界设定）
        world_lore = self._knowledge_base_cfg.get("world_lore", {})
        if isinstance(world_lore, dict):
            for key, val in world_lore.items():
                if topic in key or key in topic:
                    desc = self._extract_description(val)
                    if desc:
                        results.append(desc)

        # 2. 搜索 location_info（地点信息）
        location_info = self._knowledge_base_cfg.get("location_info", {})
        if isinstance(location_info, dict):
            for key, val in location_info.items():
                if topic in key or key in topic:
                    desc = self._extract_description(val)
                    if desc:
                        results.append(desc)

        # 3. 搜索 quest_details（任务详情）
        quest_details = self._knowledge_base_cfg.get("quest_details", {})
        if isinstance(quest_details, dict):
            for key, val in quest_details.items():
                if topic in key or key in topic or (
                    isinstance(val, dict) and topic in str(val)
                ):
                    desc = self._extract_description(val)
                    if desc:
                        results.append(desc)

        # 4. 搜索 npc_relationships（NPC 关系）
        npc_rel = self._knowledge_base_cfg.get("npc_relationships", {})
        if isinstance(npc_rel, dict):
            for key, val in npc_rel.items():
                if isinstance(val, dict):
                    # 检查是否涉及当前 NPC 或主题
                    desc = val.get("description", "")
                    names = [val.get("npc_a_name", ""), val.get("npc_b_name", "")]
                    if topic in str(val) or any(topic in n for n in names if n):
                        if desc:
                            results.append(desc)

        return "\n".join(results)

    # -------------------------------------------------------------- #
    #  内部辅助方法
    # -------------------------------------------------------------- #
    def _get_role_override(self, role_key: str) -> Dict[str, Any]:
        """获取角色的个性化覆盖配置。"""
        roles_cfg = self._system_prompt_cfg.get("roles", {})
        override = roles_cfg.get(role_key)
        if isinstance(override, dict):
            return override
        return _DEFAULT_ROLE_OVERRIDES.get(role_key, {})

    @staticmethod
    def _extract_description(val: Any) -> str:
        """从知识库条目中提取描述文本。

        支持多种结构:
          - 字符串: 直接返回
          - 字典: 优先取 description / title 字段
          - 其他: 转为字符串
        """
        if isinstance(val, str):
            return val
        if isinstance(val, dict):
            desc = val.get("description") or val.get("title") or ""
            if desc:
                return str(desc)
            # 拼接其他文本字段
            parts = []
            for k, v in val.items():
                if isinstance(v, str) and v:
                    parts.append(f"{k}: {v}")
            return "; ".join(parts)
        return str(val) if val else ""


def npc_name_placeholder(npc_role: str) -> str:
    """根据角色标识生成一个兜底 NPC 名字。"""
    role_key = PromptManager._normalize_role(npc_role)
    npc_id = _ROLE_TO_NPC_ID.get(role_key)
    if npc_id:
        default = _DEFAULT_NPC_PROFILES.get(npc_id, {})
        return default.get("name", npc_role)
    return npc_role


# ================================================================== #
#  单例实例 —— 模块级全局单例
# ================================================================== #
prompt_manager = PromptManager()
