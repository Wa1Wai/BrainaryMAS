"""
llm_client.py - Ollama LLM client for NPC dialogue.

The 7B model works best when it gets a short Chinese prompt, a few examples,
recent turns, and a small fact layer for game-world details.
"""
from __future__ import annotations

import difflib
import json
import re
import time
import urllib.request
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from brainary_mas.agent.skill_registry import boundary_handoff_reply, role_skills
from brainary_mas.config.mood_constants import mood_to_hint
from brainary_mas.config.settings import get_model_settings


RECOMMENDED_MODELS = [
    ("qwen2.5:7b", "本地 qwen2.5，中文对话质量和速度均衡", "~4.7GB"),
]


DEFAULT_ROOM_PRICES = {
    "单人间": "10金币一晚",
    "双人间": "16金币一晚",
    "家庭房": "25金币一晚",
    "套房": "40金币一晚",
}

DEFAULT_WORLD_FACTS = {
    "town": "遗忘之村，靠近迷雾森林，村口有集市、铁匠铺和老橡树旅店。",
    "inn": "老橡树旅店，提供住宿、热饭、打听消息和简单补给。",
    "game_date": "春月十二日，傍晚刚过。",
    "weather": "外头没下雨，风有点凉，靠近迷雾森林那边雾气更重。",
    "blacksmith": "铁手的铁匠铺在村口东边，能修工具、补护甲，也能打造普通武器。",
    "merchant": "老赵在集市摆摊，卖药水、干粮、绳索和基础装备。",
    "elder": "马库斯长老住在村中心的议事厅，是村里的长者，管村里的大事。",
    "inn_menu": "老橡树旅店提供炖肉、烤面包、热汤和麦酒。炖肉配面包12金币，热汤5金币，麦酒3金币。",
}

DEFAULT_EQUIPMENT_PRICES = {
    "铁刀盾": "30金币",
    "钢刀盾": "50金币",
    "精金刀盾": "120金币",
    "铁长剑": "25金币",
    "钢长剑": "45金币",
    "圆盾": "18金币",
}


def _load_world_config() -> Tuple[Dict[str, str], Dict[str, str], Dict[str, str]]:
    config_path = Path(__file__).resolve().parents[1] / "data" / "world_facts.json"
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        room_prices = data.get("room_prices") or DEFAULT_ROOM_PRICES
        world_facts = data.get("world_facts") or DEFAULT_WORLD_FACTS
        equipment_prices = data.get("equipment_prices") or DEFAULT_EQUIPMENT_PRICES
        return dict(room_prices), dict(world_facts), dict(equipment_prices)
    except Exception:
        return dict(DEFAULT_ROOM_PRICES), dict(DEFAULT_WORLD_FACTS), dict(DEFAULT_EQUIPMENT_PRICES)


ROOM_PRICES, WORLD_FACTS, EQUIPMENT_PRICES = _load_world_config()

BAD_PHRASES = [
    "我琢磨了一下",
    "你继续说",
    "嗯，我在听",
    "我听着呢",
    "作为AI",
    "作为 AI",
    "我可以帮你查",
    "让我看看有什么",
]


class ResponseCache:
    """Small cache for repeated NPC turns."""

    def __init__(self, max_size: int = 120, ttl_seconds: int = 1800,
                 similarity_threshold: float = 0.94):
        self._cache: OrderedDict[str, Dict[str, Any]] = OrderedDict()
        self.max_size = max_size
        self.ttl_seconds = ttl_seconds
        self.similarity_threshold = similarity_threshold

    def get(self, cache_key: str) -> Optional[str]:
        now = time.time()
        if cache_key in self._cache:
            entry = self._cache[cache_key]
            if now - entry["time"] < self.ttl_seconds:
                self._cache.move_to_end(cache_key)
                return entry["response"]
            del self._cache[cache_key]

        for cached_key in list(self._cache.keys()):
            entry = self._cache[cached_key]
            if now - entry["time"] >= self.ttl_seconds:
                del self._cache[cached_key]
                continue
            ratio = difflib.SequenceMatcher(None, cache_key, cached_key).ratio()
            if ratio >= self.similarity_threshold:
                self._cache.move_to_end(cached_key)
                entry["access_count"] += 1
                return entry["response"]
        return None

    def put(self, cache_key: str, response: str):
        while len(self._cache) >= self.max_size:
            self._cache.popitem(last=False)
        self._cache[cache_key] = {
            "response": response,
            "time": time.time(),
            "access_count": 0,
        }

    def stats(self) -> Dict[str, Any]:
        now = time.time()
        entries = list(self._cache.values())
        active = sum(1 for e in entries if now - e["time"] < self.ttl_seconds)
        return {
            "total_entries": len(self._cache),
            "active_entries": active,
            "total_accesses": sum(e.get("access_count", 0) for e in entries),
        }


class DialoguePolicy:
    """Intent routing and prompt building for Chinese NPC dialogue."""

    QUESTION_HINTS = (
        "哪里", "哪儿", "这是哪", "这里是", "什么城镇", "什么地方",
        "什么", "多少", "几号", "日期", "今天", "有哪些", "有啥",
        "有没有", "能不能", "可以吗", "怎么", "如何", "谁", "为什么",
    )
    PRICE_HINTS = ("多少钱", "多少金币", "价格", "费用", "一晚", "一个晚上", "怎么收费", "收多少")
    REWARD_HINTS = ("报酬", "奖励", "赏", "好处", "回报", "谢礼", "有什么好处", "给我什么", "能得到什么")

    @classmethod
    def classify(cls, player_input: str, context: Dict[str, Any]) -> Tuple[str, str]:
        text = player_input.strip()
        room = cls._room_name(text)
        prev = cls._previous_player_message(context, text)

        if text in ("你好", "您好", "嗨", "哈喽", "早", "晚上好"):
            return "greeting", ""
        if any(k in text for k in ("我刚才说了什么", "刚才我说什么", "记得我刚才")):
            return "memory_recall", ""
        if any(k in text for k in ("你是谁", "你叫什么", "介绍一下你自己", "你是什么人")):
            return "identity", ""
        if cls._is_origin_statement(text):
            return "origin", cls._extract_origin(text)
        if cls._is_weather_query(text):
            return "weather", ""
        if cls._is_date_query(text) or (text in ("查一下", "查查", "帮我查一下") and cls._is_date_query(prev)):
            return "date", ""
        if cls._is_location_query(text):
            return "location", ""
        if cls._is_world_lore_query(text):
            return "world_lore", cls._extract_lore_topic(text)
        if cls._is_money_problem(text):
            return "money_problem", ""
        if cls._is_blacksmith_price_query(text, prev):
            return "equipment_price", cls._blacksmith_item(text, prev)
        if cls._is_blacksmith_order(text):
            return "craft_order", cls._blacksmith_item(text, prev)
        if cls._is_blacksmith_catalog_query(text):
            return "equipment_catalog", ""
        if room and any(k in text for k in cls.PRICE_HINTS):
            return "room_price", room
        if any(k in text for k in ("住店", "住宿", "房间", "房型", "有什么房", "哪些房")):
            if any(k in text for k in cls.PRICE_HINTS) and not room:
                return "room_price_list", ""
            return "room_type", ""
        if any(k in text for k in ("免费住", "白住", "免单", "赊账", "七天无理由")):
            return "lodging_policy", ""
        if any(k in text for k in ("服务", "提供什么服务")):
            return "service", ""
        if cls._is_trade_query(text):
            return "trade", ""
        if cls._is_reward_query(text):
            return "reward", ""
        if cls._is_referral(text):
            return "quest", ""
        if any(k in text for k in ("任务", "委托", "有什么活", "需要帮忙", "帮忙", "帮你修", "帮你")):
            return "quest", ""
        if cls._is_dining_query(text):
            return "dining", ""
        if cls.is_question(text):
            return "question", ""
        return "chat", ""

    @classmethod
    def deterministic_reply(cls, npc_name: str, npc_role: str, player_input: str,
                            context: Dict[str, Any], intent: str, slot: str) -> Optional[str]:
        if intent == "greeting":
            return cls._greeting_reply(npc_role)

        if intent == "memory_recall":
            turns = cls._recent_player_messages(context, exclude=player_input)
            if not turns:
                return "你刚进来，还没跟我说几句呢。"
            recent = "、".join(turns[-3:])
            return f"你刚才说过：{recent}。"

        if intent == "identity":
            return cls._identity_reply(npc_name, npc_role)

        if intent == "origin":
            return cls._origin_reply(npc_role, slot)

        if intent == "weather":
            return cls._weather_reply(npc_role)

        if intent == "date":
            return f"今天是{WORLD_FACTS['game_date']}你要赶路的话，最好别太晚出村。"

        if intent == "location":
            if npc_role == "旅店老板":
                return "这里是老橡树旅店，外头就是遗忘之村的集市。"
            return "这里是遗忘之村，靠着迷雾森林。你要找路，先去村口集市。"

        if intent == "world_lore" and slot:
            lore_replies = {
                "迷雾森林": "那地方危险，雾常年不散，进去的人不一定出得来。你要是想去，至少备足干粮和绳索。",
                "森林": "那片森林雾气重，进去容易迷路。不是万不得已，别往那边走。",
                "矿洞": "村东边的铁矿洞，铁手偶尔从那里进料。最近好像不太平。",
                "议事厅": "那是村里议事的地方，我就在那儿办公。有大事都到那儿商量。",
            }
            if slot in lore_replies and npc_role == "长老":
                return lore_replies[slot]
            # 其他 NPC 也知道一些基本的
            if slot in lore_replies:
                return lore_replies[slot] + "具体的你可以去问马库斯长老，他知道的最多。"

        handoff = boundary_handoff_reply(npc_role, player_input, intent)
        if handoff:
            return handoff

        if intent == "room_price":
            price = ROOM_PRICES.get(slot)
            if price:
                return f"{slot}{price}。要住的话，我给你留一间。"

        if intent == "room_price_list":
            prices = "，".join(f"{room}{price}" for room, price in ROOM_PRICES.items())
            return f"房价我给你说清楚，{prices}。"

        if intent == "room_type":
            rooms = "、".join(ROOM_PRICES.keys())
            return f"有{rooms}。一个人住单人间就够，想舒服点可以看套房。"

        if intent == "service" and npc_role == "旅店老板":
            return "住店、吃饭、补给、打听消息都行。你先说要办哪样。"

        if intent == "dining" and npc_role == "旅店老板":
            # 先检测否定语境：玩家说"不用别的了""不要别的"等
            if any(k in player_input for k in ("不用别的", "不要别的", "没别的", "不吃别的", "不要了", "不用了")):
                return "好嘞，那就不多说了。马上给你弄好。"
            # 具体点餐由场景层购买系统处理，这里只处理菜单查询和推荐
            if any(k in player_input for k in ("还有什么", "还有啥", "别的有什么", "其他的呢", "另外呢")):
                return "还有烤面包抹蜂蜜，或者来杯麦酒暖暖身子？你说了算。"
            if any(k in player_input for k in ("菜单", "看看", "有什么菜", "能吃", "吃的", "吃饭")):
                menu = WORLD_FACTS.get("inn_menu", "炖肉配面包、热汤和麦酒")
                return f"有{menu}你可以点右上角商店按钮直接点餐，或者跟我说要什么。"
            return "老橡树旅店能提供热乎的饭菜，你可以点右上角商店看看菜单，或者直接跟我说。"

        if intent == "lodging_policy" and npc_role == "旅店老板":
            if "七天无理由" in player_input:
                return "七天无理由我听过，可咱这是旅店，不是杂货铺。房钱按晚算，有事可以商量。"
            return "免费住七天不行，店也要过日子。你要是真缺钱，可以帮我跑个腿换折扣。"

        if intent == "trade" and npc_role == "商人":
            if context.get("world_events"):
                return "听说你刚帮过铁手。来，我给你按熟人价算。药水、干粮、绳索都能便宜点。你可以点右上角商店按钮直接买。"
            return "药水、干粮、绳索和松油都有。你可以点右上角商店按钮直接买，或者跟我说要什么，我给你报实价。"

        if npc_role == "铁匠":
            if intent == "equipment_catalog":
                return "新货不算多，但能打长剑、圆盾和刀盾。要耐用就用钢，想省钱就用铁。"
            if intent == "craft_order":
                item = slot or "刀盾"
                return f"行，{item}能做。你要铁的、钢的，还是精金的？先定材料，我再给你算价。"
            if intent == "equipment_price":
                item = slot or "钢刀盾"
                price = EQUIPMENT_PRICES.get(item, "要看材料和尺寸")
                if item in EQUIPMENT_PRICES:
                    return f"{item}是{price}。至于为什么这么贵？钢料耐打，刃口和盾面都得细磨。"
                return "得看你选什么材料。铁的便宜，钢的耐用，精金的最贵。"
            if intent == "money_problem":
                return "那别硬撑。你要是缺钱，可以帮我去矿洞跑一趟，工钱抵一部分。或者去找莉莉、老赵打打零工，攒够了再来。"

        if intent == "money_problem":
            if npc_role == "旅店老板":
                return "缺钱？正好我这边忙不过来，你帮我打扫打扫旅店，给你5金币。或者去找老赵，他那边的货也搬不完。"
            if npc_role == "商人":
                return "手头紧？我刚进了一批货，你帮我搬到摊位上，给你6金币。凑够了再来买东西也不迟。"
            if npc_role == "长老":
                return "年轻人缺钱不要紧。我这有封信要送到村口驿站，你跑一趟，给你8金币。勤快些，日子会好起来的。"

        if intent == "quest":
            if npc_role == "铁匠":
                return "我这儿炉钳坏了，自己一时半会儿处理不了。你要是愿意帮忙，直接帮我就行。我缺一捆绳索和一瓶松油，去集市找老赵拿。"
            if npc_role == "旅店老板":
                return "我听说铁手那边炉钳坏了，正缺人手。你要是想帮忙，直接去铁匠铺找他。"
            if npc_role == "商人":
                return "铁手那边好像需要人帮忙。你要是感兴趣，直接去铁匠铺找他问问。"
            if npc_role == "长老":
                return "村里的事大家各管各的。铁手那边炉钳坏了，你要是想帮忙，直接去铁匠铺找他就是。"

        if intent == "reward":
            return cls._reward_reply(npc_role, context)
        return None

    @classmethod
    def _identity_reply(cls, npc_name: str, npc_role: str) -> str:
        replies = {
            "旅店老板": f"我是{npc_name}，老橡树旅店的老板。住店吃饭、打听消息，都可以找我。",
            "铁匠": f"我是{npc_name}，村口铁匠。修工具、补护甲、打普通武器都归我。",
            "商人": f"我是{npc_name}，集市上的商人。药水、干粮和基础装备我这儿都有。",
            "长老": f"我是{npc_name}，遗忘之村的长老。村里的规矩和大事由我把关，小事大家自己解决。",
        }
        return replies.get(npc_role, f"我是{npc_name}，遗忘之村的人。")

    @classmethod
    def _greeting_reply(cls, npc_role: str) -> str:
        replies = {
            "旅店老板": "哟，来客人了！外头风大，快进来坐。住店还是先吃口热乎的？",
            "铁匠": "哦，你好。来铁匠铺有事？门面简陋，别见外。",
            "商人": "哎，新面孔！来看看货吧，今天人少，正好慢慢挑。",
            "长老": "你好，年轻人。生面孔啊，打哪儿来的？坐下说话。",
        }
        return replies.get(npc_role, "你好，有事就说吧。")

    @classmethod
    def _reward_reply(cls, npc_role: str, context: Dict[str, Any]) -> str:
        """各 NPC 对报酬问题的回应"""
        reputation = context.get("reputation", "")
        has_helped = "信任" in reputation and "信任度0" not in reputation
        world_events = context.get("world_events", [])
        quest_done = any("修复" in str(e) or "炉钳" in str(e) for e in world_events) if world_events else False

        if npc_role == "铁匠":
            if quest_done or has_helped:
                return "你帮了我大忙，这个人情我记着。以后打造普通装备，我给你算成本价。再来活儿也先想着你。"
            return "报酬的事好说。你先帮我把活儿干了，我不会亏待你。材料齐了，修好炉钳，以后打造装备给你优惠。"
        if npc_role == "旅店老板":
            if has_helped:
                return "你帮了村里不少忙，住店我给你打八折。吃饭也算我请的，别客气。"
            return "你帮我跑腿的话，住店吃饭都好商量。先说说你愿意帮什么忙？"
        if npc_role == "商人":
            if has_helped:
                return "你帮过铁手，我听说了。来，以后买东西都给你按熟人价算，算是谢你的。"
            return "你帮我送货的话，药水干粮都给你打折。先说说你想要什么？"
        if npc_role == "长老":
            if has_helped:
                return "你为村里出了力，长老们都看在眼里。以后村里有事，先找你商量。报酬方面不会亏待。"
            return "你先把手头的活儿干完。村里不会亏待出力的人，到时候自有安排。"
        return "你帮了忙，我自然不会亏待你。先说说你想要什么？"

    @classmethod
    def _weather_reply(cls, npc_role: str) -> str:
        weather = WORLD_FACTS.get("weather", "外头没下雨，风有点凉。")
        if npc_role == "铁匠":
            return f"{weather}你要出门就披件厚衣服，别冻着手。"
        if npc_role == "旅店老板":
            return f"{weather}赶路的人不多，今晚住店会清静些。"
        if npc_role == "商人":
            return f"{weather}这种天赶集的人少，买东西倒不用挤。"
        if npc_role == "长老":
            return f"{weather}村外雾重，天黑后最好别进林子。"
        return weather

    @classmethod
    def build_system_prompt(cls, npc_name: str, npc_role: str, personality: str,
                            context: Dict[str, Any], intent: str, slot: str) -> str:
        facts = cls._relevant_facts(npc_role, intent, slot)
        memory = cls._memory_lines(context)
        examples = cls._few_shot_examples(npc_name, npc_role)
        skills = cls._skill_lines(npc_role)
        mood = cls._mood_hint(context, npc_role)
        relationship = cls._relationship_hint(context)
        anti_repeat = cls._anti_repetition_hint(context)
        quest_state = cls._quest_state_hint(context, npc_role)

        # 尝试从配置管理器加载自定义规则
        custom_rules = cls._load_custom_rules(npc_role)

        return f"""你正在扮演游戏里的一个活人：{npc_role}{npc_name}。
性格：{personality}。
{mood}
{relationship}
{quest_state}
{anti_repeat}

核心原则——像真人一样说话：
{custom_rules}

游戏事实：
{facts}

职责边界：
{skills}

近期记忆：
{memory}

风格示例：
{examples}"""

    @classmethod
    def build_user_prompt(cls, npc_name: str, player_input: str,
                          context: Dict[str, Any]) -> str:
        recent = cls._recent_conversation_text(context, exclude_current=player_input)
        if recent:
            return f"最近对话：\n{recent}\n\n玩家现在说：{player_input}\n{npc_name}："
        return f"玩家现在说：{player_input}\n{npc_name}："

    @classmethod
    def cache_key(cls, npc_name: str, intent: str, slot: str, player_input: str) -> str:
        normalized = re.sub(r"\s+", "", player_input.strip())
        return f"{npc_name}|{intent}|{slot}|{normalized}"

    @classmethod
    def is_question(cls, text: str) -> bool:
        return text.endswith(("?", "？", "吗", "呢")) or any(k in text for k in cls.QUESTION_HINTS)

    @classmethod
    def _room_name(cls, text: str) -> str:
        aliases = {
            "单人": "单人间",
            "单人间": "单人间",
            "双人": "双人间",
            "双人间": "双人间",
            "家庭": "家庭房",
            "家庭房": "家庭房",
            "套房": "套房",
        }
        for key, value in aliases.items():
            if key in text:
                return value
        return ""

    @classmethod
    def _is_date_query(cls, text: str) -> bool:
        return any(k in text for k in ("今天几号", "今天的日期", "现在的日期", "具体日期", "日期", "几号"))

    @classmethod
    def _is_weather_query(cls, text: str) -> bool:
        return any(k in text for k in ("天气", "下雨", "晴", "冷不冷", "热不热", "风大", "气温"))

    @classmethod
    def _is_location_query(cls, text: str) -> bool:
        # 不把"XX是什么地方"当作位置查询（那是知识查询）
        if "是什么地方" in text or "是个什么地方" in text:
            return False
        return any(k in text for k in ("这里是哪里", "这是哪里", "这是哪", "这里是哪", "什么城镇", "什么地方", "在哪"))

    @classmethod
    def _is_origin_statement(cls, text: str) -> bool:
        """检测玩家描述自己的来历，如'我从山中来''我是从城里来的''我从山上下来'。
        这是玩家在说自己从哪来，不是NPC的经历。"""
        # 排除问句（如"你从哪来""他从哪里来"）
        if any(q in text for q in ("你从", "您从", "他从", "她从", "它从")):
            return False
        # 排除NPC视角的陈述（如"我从山上来"是NPC说的，不是玩家）
        # 但"我从山中来"是玩家说的，需要正确识别
        head_patterns = (
            "我从", "我是从", "我刚从", "我从那", "刚从",
        )
        tail_patterns = ("来", "过来的", "来的", "过来", "下来", "上来", "回来")
        has_head = any(p in text for p in head_patterns)
        has_tail = any(t in text for t in tail_patterns)
        # 必须同时有"我"和"从"且以"来"结尾的表述
        return has_head and has_tail

    @classmethod
    def _extract_origin(cls, text: str) -> str:
        """从"我从XX来"中提取XX"""
        import re
        # 匹配多种模式，注意"从"是必须的，避免只匹配"我"
        for pattern in (
            r"我是从(.+?)(?:下来的?|上来的?|回来的?|过来的|来的|过来|来)",
            r"我刚从(.+?)(?:下来的?|上来的?|回来的?|过来的|来的|过来|来)",
            r"我从(.+?)(?:下来的?|上来的?|回来的?|过来的|来的|过来|来)",
        ):
            m = re.search(pattern, text)
            if m:
                origin = m.group(1).strip()
                if len(origin) >= 1:
                    return origin
        return ""

    @classmethod
    def _origin_reply(cls, npc_role: str, slot: str) -> str:
        """玩家说自己从某处来时，NPC应回应玩家而不是抢话。
        关键：NPC不能把玩家的话当成自己的经历来说。"""
        origin = slot or "外头"
        replies = {
            "长老": f"哦？你从{origin}来的？那路可不好走。先进来坐下，有什么事慢慢说。",
            "旅店老板": f"你从{origin}来的？一路辛苦了。快进来歇歇脚，先喝口热的暖暖身子。",
            "铁匠": f"你从{origin}来？那可不近。来铁匠铺有事？先歇口气再说不迟。",
            "商人": f"你从{origin}来的？新面孔啊。走这么远的路，需不需要补给？",
        }
        return replies.get(npc_role, f"你从{origin}来的？那可不近。先进来歇歇。")

    @classmethod
    def _is_referral(cls, text: str) -> bool:
        """检测玩家提到其他NPC的转介，如'铁手让我来的''铁匠说找你'。
        这类输入应路由到quest意图，让NPC给出任务相关回复。"""
        referral_patterns = (
            "铁手让我", "铁手叫我", "铁手说", "铁手让我来",
            "铁匠让我", "铁匠叫我", "铁匠说", "铁匠让我来",
            "铁手那边", "铁匠那边", "铁手找我",
        )
        return any(p in text for p in referral_patterns)

    @classmethod
    def _is_world_lore_query(cls, text: str) -> bool:
        """检测世界设定提问，如'迷雾森林是什么''村子里有什么'"""
        lore_keywords = ("迷雾森林", "森林", "矿洞", "议事厅", "铁匠铺", "集市", "旅店", "老橡树")
        question_patterns = ("是什么", "是怎样的", "有什么", "是怎么回事", "是什么地方", "是个什么")
        return any(k in text for k in lore_keywords) and any(p in text for p in question_patterns)

    @classmethod
    def _extract_lore_topic(cls, text: str) -> str:
        """从提问中提取主题词"""
        for topic in ("迷雾森林", "矿洞", "议事厅", "铁匠铺", "集市", "老橡树旅店", "旅店", "森林"):
            if topic in text:
                return topic
        return ""

    @classmethod
    def _is_blacksmith_catalog_query(cls, text: str) -> bool:
        return any(k in text for k in ("有什么新装备", "有什么装备", "能打造什么", "能打什么", "有什么武器"))

    @classmethod
    def _is_blacksmith_order(cls, text: str) -> bool:
        return any(k in text for k in ("来把", "打一把", "打造一把", "做一把", "给我来")) and any(
            item in text for item in ("刀盾", "长剑", "剑", "盾", "武器")
        )

    @classmethod
    def _is_blacksmith_price_query(cls, text: str, prev: str) -> bool:
        if not any(k in text for k in cls.PRICE_HINTS):
            return False
        combined = text + prev
        return any(k in combined for k in ("刀盾", "长剑", "圆盾", "铁", "钢", "精金", "武器", "装备"))

    @classmethod
    def _is_money_problem(cls, text: str) -> bool:
        return any(k in text for k in ("没钱", "没有这么多", "也没有", "太贵", "买不起", "钱不够", "怎么赚钱", "挣钱", "赚钱", "打工", "零工"))

    @classmethod
    def _is_reward_query(cls, text: str) -> bool:
        return any(k in text for k in cls.REWARD_HINTS)

    @classmethod
    def _is_trade_query(cls, text: str) -> bool:
        return any(k in text for k in ("买药水", "买干粮", "买绳索", "买补给", "买东西", "看看货", "有什么货"))

    @classmethod
    def _is_dining_query(cls, text: str) -> bool:
        return any(k in text for k in (
            "吃的", "吃饭", "饭菜", "菜单", "点菜", "饿了", "我饿了", "想吃",
            "有什么菜", "来点吃的", "来份", "上菜", "麦酒", "喝点", "来杯",
            "热汤", "炖肉", "面包", "有什么吃的", "有什么喝的",
        ))

    @classmethod
    def _blacksmith_item(cls, text: str, prev: str) -> str:
        combined = text + prev
        material = ""
        if "精金" in combined:
            material = "精金"
        elif "钢" in combined:
            material = "钢"
        elif "铁" in combined:
            material = "铁"

        if "刀盾" in combined:
            return f"{material}刀盾" if material else "刀盾"
        if "长剑" in combined or "剑" in combined:
            return f"{material}长剑" if material else "长剑"
        if "圆盾" in combined or "盾" in combined:
            return "圆盾" if not material else f"{material}刀盾"
        return ""

    @classmethod
    def _previous_player_message(cls, context: Dict[str, Any], current: str) -> str:
        turns = [t for t in context.get("recent_conversation", []) if t.get("speaker") == "玩家"]
        texts = [str(t.get("text", "")) for t in turns]
        if texts and texts[-1] == current:
            texts = texts[:-1]
        return texts[-1] if texts else ""

    @classmethod
    def _recent_player_messages(cls, context: Dict[str, Any], exclude: str = "") -> List[str]:
        messages = []
        for turn in context.get("recent_conversation", []):
            if turn.get("speaker") != "玩家":
                continue
            text = str(turn.get("text", "")).strip()
            if text and text != exclude:
                messages.append(text)
        return messages

    @classmethod
    def _recent_conversation_text(cls, context: Dict[str, Any],
                                  exclude_current: str = "") -> str:
        """格式化最近对话历史。

        :param exclude_current: 当前玩家输入文本，用于排除最后一条重复的玩家发言
            （因为 player_interact 在生成回复前已把当前输入写入工作记忆）
        """
        lines = []
        for turn in context.get("recent_conversation", [])[-6:]:
            speaker = str(turn.get("speaker", ""))
            text = str(turn.get("text", "")).strip()
            if speaker and text:
                # 排除与当前输入完全相同的最后一条玩家发言，避免重复
                if exclude_current and speaker == "玩家" and text == exclude_current.strip():
                    continue
                lines.append(f"{speaker}：{text}")
        return "\n".join(lines)

    @classmethod
    def _memory_lines(cls, context: Dict[str, Any]) -> str:
        lines = []
        for ep in context.get("episodic_memories", [])[-3:]:
            status = "成功" if ep.get("success") else "失败"
            summary = str(ep.get("summary", "")).strip()
            if summary:
                lines.append(f"- 玩家曾经{status}：{summary[:60]}")
        reputation = str(context.get("reputation", "")).strip()
        if reputation and "尚无" not in reputation:
            lines.append(f"- 对玩家印象：{reputation[:80]}")
        for entity in context.get("entity_memories", [])[-3:]:
            name = str(entity.get("name", "")).strip()
            summary = str(entity.get("summary", "")).strip()
            if name and summary:
                lines.append(f"- 关于{name}：{summary[:80]}")
        for event in context.get("world_events", [])[-2:]:
            lines.append(f"- 村里消息：{str(event)[:60]}")
        return "\n".join(lines) if lines else "首次或短期对话，没有特别旧事。"

    @classmethod
    def _relevant_facts(cls, npc_role: str, intent: str, slot: str) -> str:
        lines = [
            f"- 村庄：{WORLD_FACTS['town']}",
            f"- 日期：{WORLD_FACTS['game_date']}",
        ]
        if npc_role == "旅店老板" or intent in ("room_type", "room_price", "room_price_list", "service", "dining"):
            price_line = "，".join(f"{room}{price}" for room, price in ROOM_PRICES.items())
            lines.append(f"- 旅店：{WORLD_FACTS['inn']}")
            lines.append(f"- 房价：{price_line}")
            lines.append(f"- 菜单：{WORLD_FACTS.get('inn_menu', '炖肉、烤面包、热汤和麦酒')}")
        if npc_role == "铁匠":
            lines.append(f"- 铁匠铺：{WORLD_FACTS['blacksmith']}")
            price_line = "，".join(f"{item}{price}" for item, price in EQUIPMENT_PRICES.items())
            lines.append(f"- 铁匠价格：{price_line}")
        if npc_role == "商人":
            lines.append(f"- 商人：{WORLD_FACTS['merchant']}")
        if npc_role == "长老":
            lines.append(f"- 长老：{WORLD_FACTS['elder']}")
            lines.append(f"- 迷雾森林：村外的危险区域，雾常年不散，进去的人不一定出得来。")
        if intent == "world_lore" and slot:
            lore_facts = {
                "迷雾森林": "村外的危险区域，雾常年不散，进去的人不一定出得来。传闻里面有古迹和宝物，但也有野兽。",
                "森林": "村外的危险区域，雾常年不散，进去的人不一定出得来。",
                "矿洞": "村东边的铁矿洞，铁手偶尔从那里进铁料。最近没什么动静，就是偶尔听到些怪声。",
                "铁匠铺": "铁手的铺子，在村口东边，能修工具、补护甲、打造普通武器。",
                "集市": "村口的集市，老赵在那摆摊，卖药水、干粮、绳索和基础装备。",
                "老橡树旅店": "莉莉的旅店，提供住宿、热饭、打听消息和简单补给。",
                "旅店": "莉莉的老橡树旅店，提供住宿、热饭、打听消息和简单补给。",
                "议事厅": "马库斯长老的住所，村中心的建筑，商议村里大事的地方。",
            }
            if slot in lore_facts:
                lines.append(f"- {slot}：{lore_facts[slot]}")
        if slot:
            lines.append(f"- 当前玩家问的是：{slot}")
        return "\n".join(lines)

    @classmethod
    def _skill_lines(cls, npc_role: str) -> str:
        skills = [skill for skill in role_skills(npc_role) if not skill.shared]
        if not skills:
            return "- 只回答自己知道的村庄日常问题，不确定时简短说明。"
        lines = []
        for skill in skills:
            keywords = "、".join(sorted(skill.keywords)[:6])
            lines.append(f"- {skill.name}：{keywords}")
        lines.append("- 超出职责的问题，要自然转给更合适的 NPC，不要硬编。")
        return "\n".join(lines)

    @classmethod
    def _few_shot_examples(cls, npc_name: str, npc_role: str) -> str:
        common = [
            f"玩家：这里是哪里\n{npc_name}：这儿是遗忘之村，挨着迷雾森林。你一个人来的？外头雾大，小心点走。",
            f"玩家：今天几号\n{npc_name}：春月十二了，天快黑了。你要赶路还是先找个地方歇脚？",
            f"玩家：我刚才说了什么\n{npc_name}：你刚问了住店的事，我记着呢。怎么，改主意了？",
            f"玩家：我从山中来\n{npc_name}：哦？你从山里来的？那路可不好走，雾大又凉。先进来歇歇脚吧。",
            f"玩家：我是从城里来的\n{npc_name}：你从城里来的？那可不近。一路上还顺利吗？先歇口气再说。",
            f"玩家：我从山上下来\n{npc_name}：你从山上下来的？那山路可不好走。快进来坐，有什么事慢慢说。",
        ]
        if npc_role == "旅店老板":
            common.extend([
                f"玩家：你好\n{npc_name}：哟，来客人了！外头风大，先进来坐。住店还是先吃口热乎的？",
                f"玩家：有什么房\n{npc_name}：有单人间、双人间、家庭房，还有一间套房。就你一个人？单人间够了，干净又暖和。",
                f"玩家：双人间多少钱\n{npc_name}：双人间16金币一晚，比单人间宽敞不少。你要是住得久，我给你抹个零头。",
                f"玩家：有什么吃的\n{npc_name}：今儿炖了锅肉，配烤面包，热乎乎的。还有热汤和麦酒。饿坏了吧？先来碗汤暖暖胃？",
                f"玩家：来份炖肉\n{npc_name}：好嘞，炖肉配面包马上来！再给你倒碗热汤，这天气喝点热的舒服。一共17金币。",
            ])
        elif npc_role == "铁匠":
            common.extend([
                f"玩家：你好\n{npc_name}：哦，你好。来铁匠铺有事？门面简陋，别嫌弃。",
                f"玩家：有什么东西修\n{npc_name}：你愿意帮忙？那太好了。炉钳裂得厉害，缺一捆绳索和一瓶松油。你去集市找老赵拿，回来交给我。",
                f"玩家：有什么任务\n{npc_name}：我这边炉钳坏了，自己处理不了。你要是愿意帮忙，直接帮我就行。我需要一捆绳索和一瓶松油，去集市找老赵拿。",
                f"玩家：这里能打造什么\n{npc_name}：刀剑、圆盾、刀盾都能打。要什么材料你先定，铁的便宜钢的耐用。",
                f"玩家：钢刀盾多少钱\n{npc_name}：钢刀盾50金币，贵是贵了点，但钢料耐打，刃口和盾面都得细磨，值这个价。",
                f"玩家：今天天气怎样\n{npc_name}：没下雨，就是风有点凉。你要出门的话披厚点，别冻着手——手对铁匠可金贵了。",
                f"玩家：我来帮你修炉钳\n{npc_name}：来得正好。炉钳裂得厉害，缺一捆绳索和一瓶松油。你去集市找老赵拿，回来交给我。",
            ])
        elif npc_role == "商人":
            common.extend([
                f"玩家：你好\n{npc_name}：哎，新面孔！来看看货吧，今天人少，正好能慢慢挑。",
                f"玩家：有什么货\n{npc_name}：药水、干粮、绳索都有，都是实在东西。你要是赶远路，干粮和绳索得备上。",
                f"玩家：绳索多少钱\n{npc_name}：一捆绳索5金币，结实着呢。你要是再带瓶松油，我给你算便宜点。",
                f"玩家：买药水\n{npc_name}：要哪种？红药水回血，蓝药水回蓝。8金币一瓶，不二价。",
            ])
        elif npc_role == "长老":
            common.extend([
                f"玩家：你好\n{npc_name}：你好，年轻人。生面孔啊，打哪儿来的？坐下说话。",
                f"玩家：有什么任务\n{npc_name}：村里的事大家各管各的。铁手那边炉钳坏了，你要是想帮忙，直接去铁匠铺找他就是。",
                f"玩家：铁手的炉钳坏了\n{npc_name}：铁手那边的事我听说了。你要是愿意帮忙，直接去铁匠铺找他就是，不用跟我报备。",
                f"玩家：迷雾森林是什么地方\n{npc_name}：那地方危险，雾常年不散，进去的人不一定出得来。你要是想去，至少备足干粮和绳索。",
            ])
        return "\n".join(common)

    @classmethod
    def _mood_hint(cls, context: Dict[str, Any], npc_role: str) -> str:
        """根据 NPC 当前情绪和角色生成情绪提示。"""
        mood = str(context.get("current_mood", "平静"))
        return mood_to_hint(mood)

    @classmethod
    def _relationship_hint(cls, context: Dict[str, Any]) -> str:
        """根据玩家与 NPC 的关系历史生成关系提示。"""
        reputation = str(context.get("reputation", ""))
        memories = context.get("episodic_memories", [])
        if not memories and "信任" not in reputation:
            return "你和这个玩家是第一次见面，保持客气但不熟络。"
        if "信任" in reputation and "信任度0" not in reputation:
            return "你和这个玩家打过交道，印象不错，可以更随意些。"
        if "不信任" in reputation or "不友善" in reputation:
            return "你对这个玩家印象不好，说话会防着点。"
        if memories:
            return "你见过这个玩家，不算完全的陌生人。"
        return ""

    # ── 防复读机制（参考 StardewLivingNPCs） ────────────────────────────

    # 需要追踪的关键话题词，防止 NPC 反复提及
    _REPETITION_TRACKED_TOPICS = {
        "热茶", "茶", "茶叶", "暖暖身子", "暖暖", "热乎",
        "炖肉", "热汤", "麦酒", "面包",
        "炉钳", "绳索", "松油",
        "迷雾森林", "矿洞",
    }

    @classmethod
    def _anti_repetition_hint(cls, context: Dict[str, Any]) -> str:
        """从近期对话中提取已提及的话题，提示 LLM 不要重复。

        参考 StardewLivingNPCs 的防复读降权机制：
        刚被提及的话题在接下来几轮中应被避免，除非玩家主动追问。
        """
        recent_conv = context.get("recent_conversation", [])
        if not recent_conv:
            return ""

        # 提取最近 4 轮中 NPC 说过的内容（只看 NPC 的回复，不看玩家输入）
        npc_recent = []
        for turn in recent_conv[-8:]:
            if turn.get("speaker") != "玩家":
                text = str(turn.get("text", ""))
                if text:
                    npc_recent.append(text)

        if not npc_recent:
            return ""

        # 检测已提及的追踪话题
        mentioned = set()
        for text in npc_recent:
            for topic in cls._REPETITION_TRACKED_TOPICS:
                if topic in text:
                    mentioned.add(topic)

        if not mentioned:
            return ""

        topics_str = "、".join(sorted(mentioned))
        return (
            f"【防复读提醒】你刚才已经提到过：{topics_str}。"
            f"除非玩家主动追问这些话题，否则不要再次提起。"
            f"每次回复要有新内容，换一种方式表达。"
        )

    # ── 任务状态感知 ────────────────────────────────────────────────────

    @classmethod
    def _quest_state_hint(cls, context: Dict[str, Any], npc_role: str) -> str:
        """根据当前任务状态生成提示，让 NPC 的回复与任务进度一致。

        解决的问题：
        - 玩家已接受任务后，NPC 不应该说"别让任务耽误你"等矛盾话语
        - NPC 应该知道当前任务进展到哪一步，避免给出矛盾指引
        """
        quest_state = context.get("quest_state", {})
        if not quest_state:
            return ""

        current_step = quest_state.get("current_step", "")
        step_title = quest_state.get("step_title", "")
        progress = quest_state.get("progress", "")
        completed = quest_state.get("completed", False)
        quest_accepted = quest_state.get("accepted", False)

        hints = []

        if completed:
            hints.append("任务已完成。如果玩家提到任务，告知已完成了。")
        elif quest_accepted and current_step:
            hints.append(
                f"玩家已接受任务「{step_title}」，当前进度{progress}。"
                f"如果玩家说要去完成任务，你应该鼓励并给出明确指引，"
                f"不要说“别让任务耽误你”这类矛盾的话。"
            )
        elif current_step:
            hints.append(
                f"当前任务进行到「{step_title}」阶段。"
                f"如果玩家表示愿意帮忙，鼓励他去完成。"
            )

        if not hints:
            return ""

        return "【任务状态】" + " ".join(hints)

    # ── 自定义规则加载（集成配置管理器） ──────────────────────────────

    _DEFAULT_RULES = [
        "你不是任务发布器，你是一个有血有肉的人。玩家主动帮忙时，你要表现出感激和意外，不要像发工单一样甩任务。",
        "请求别人帮忙时，态度要端正。用“能不能麻烦你”“拜托了”“就这一回”这类请求语气，而不是“你去……拿”“回来交给我”这种命令。",
        "先回应玩家的情绪和意图，再说正事。铁匠可以直接请玩家帮忙修炉钳，不需要经过长老审批。",
        "说话要自然、口语化，带个人色彩。可以叹气、可以着急、可以松口气。不要像客服一样模板化。",
        "陌生人第一次来要客气，熟客可以更随意。根据记忆里的交往次数调整亲疏。",
        "你有自己的困境和情绪。铁匠炉钳坏了会着急，旅店老板客人少会闲聊，商人生意淡会拉客。",
        "当玩家只输入中文时，你必须且只能用中文回复。禁止英文单词、拼音。",
        "玩家没问价格不主动报价，没问日期不主动说日期。",
        "你无法离开当前位置。玩家让你帮忙找别人时，说“我走不开，你得自己去问他”。",
        "每次回复 1-3 句，短句为主，像真人聊天。不要说“我琢磨了一下”“你继续说”“作为AI”。",
        "玩家说的话描述的是玩家的经历，不是你的经历。玩家说“我从山中来”，意思是玩家自己从山里来，你要回应玩家（如“哦，你从山里来？路不好走吧”）。绝对不能把玩家的话当成自己的经历来说（如说“我从山上来”是严重错误——你是铁匠/长老/旅店老板，你不是从山上下来的）。",
        "你只知道自己身边的事。玩家的来历、经历、身份，由玩家自己说，你不要替玩家编造。",
        "【防复读】不要重复刚才说过的话题，除非玩家主动提起。如果你刚才提到过某样东西（如茶、食物），除非玩家追问，否则不要再次提起。",
        "【任务一致性】如果玩家已经接受任务并表示要去完成，你应该鼓励和支持，不要说“别让任务耽误你”这类与任务目标矛盾的话。",
    ]

    @classmethod
    def _load_custom_rules(cls, npc_role: str = "") -> str:
        """加载对话规则，优先使用配置管理器的自定义规则。

        开发者可通过编辑 config/prompts/system_prompt_template.yaml
        自定义规则，无需修改代码。
        """
        try:
            from brainary_mas.config.prompt_manager import prompt_manager
            rules = prompt_manager.get_dialogue_rules()
            if rules:
                # 添加角色专属规则
                profile = prompt_manager.get_npc_profile(npc_role)
                custom_rules = profile.get("custom_rules", [])
                all_rules = list(rules) + list(custom_rules)
                return "\n".join(f"{i+1}. {rule}" for i, rule in enumerate(all_rules))
        except Exception:
            pass

        # 回退到内置默认规则
        return "\n".join(f"{i+1}. {rule}" for i, rule in enumerate(cls._DEFAULT_RULES))


class LLMClient:
    """Ollama client with prompt policy, cache, and fallback."""

    REASONING_MODELS = {"qwen3.5", "deepseek-r1", "qwq"}

    def __init__(self, model: str = "", base_url: str = "",
                 timeout: Optional[int] = None, max_tokens: Optional[int] = None,
                 temperature: Optional[float] = None, top_p: Optional[float] = None):
        # 未显式传参时读取 config.yaml 的 model 段（见 brainary_mas/config/settings.py）。
        # 早期版本参数写死在签名里，README 却说改 config.yaml 可以调整模型配置，实际不生效。
        cfg = get_model_settings()
        self.base_url = (base_url or cfg.get("base_url", "http://localhost:11434")).rstrip("/")
        self.timeout = timeout if timeout is not None else int(cfg.get("timeout", 60))
        self.max_tokens = max_tokens if max_tokens is not None else int(cfg.get("max_tokens", 256))
        self.temperature = temperature if temperature is not None else float(cfg.get("temperature", 0.35))
        self.top_p = top_p if top_p is not None else float(cfg.get("top_p", 0.85))
        self.cache = ResponseCache()
        self._available: Optional[bool] = None
        self._all_models: List[str] = []
        self._fallback_to_template = False
        self.model = model or cfg.get("name", "") or self._find_best_model()

    def _find_best_model(self) -> str:
        available = self._fetch_models()
        for avail in available:
            if avail.startswith("qwen2.5"):
                return avail
        return available[0] if available else ""

    def _fetch_models(self) -> List[str]:
        if self._all_models:
            return self._all_models
        try:
            req = urllib.request.Request(f"{self.base_url}/api/tags")
            resp = urllib.request.urlopen(req, timeout=3)
            data = json.loads(resp.read().decode("utf-8"))
            self._all_models = [m["name"] for m in data.get("models", [])]
        except Exception:
            self._all_models = []
        return self._all_models

    def check_available(self) -> bool:
        if self._available is not None:
            return self._available
        models = self._fetch_models()
        if self.model:
            self._available = any(
                model == self.model or model.startswith(self.model.split(":")[0])
                for model in models
            )
        else:
            self._available = bool(models)
        if not self._available:
            self._fallback_to_template = True
        return self._available

    def generate_response(self, npc_name: str, npc_role: str,
                          personality: str, player_input: str,
                          context: Dict[str, Any]) -> Optional[str]:
        if self._fallback_to_template or not self.model:
            return None

        intent, slot = DialoguePolicy.classify(player_input, context)
        deterministic = DialoguePolicy.deterministic_reply(
            npc_name, npc_role, player_input, context, intent, slot
        )
        if deterministic:
            return deterministic

        cache_key = DialoguePolicy.cache_key(npc_name, intent, slot, player_input)
        cached = self.cache.get(cache_key)
        if cached is not None:
            return cached

        system_prompt = DialoguePolicy.build_system_prompt(
            npc_name, npc_role, personality, context, intent, slot
        )
        user_prompt = DialoguePolicy.build_user_prompt(npc_name, player_input, context)

        try:
            response = self._chat(system_prompt, user_prompt)
            response = self._clean_response(response, npc_name, player_input)
            if not response:
                return None
            if self._looks_bad(response, player_input):
                return None
            self.cache.put(cache_key, response)
            return response
        except Exception:
            return None

    def _chat(self, system_prompt: str, user_prompt: str) -> str:
        data = json.dumps({
            "model": self.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "options": {
                "num_predict": self.max_tokens,
                "temperature": self.temperature,
                "top_p": self.top_p,
                "repeat_penalty": 1.08,
                "num_ctx": 2048,
            },
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data,
            {"Content-Type": "application/json"},
        )
        resp = urllib.request.urlopen(req, timeout=self.timeout)
        result = json.loads(resp.read().decode("utf-8"))
        return result.get("message", {}).get("content", "").strip()

    def _clean_response(self, response: str, npc_name: str, player_input: str) -> str:
        text = response.strip().strip("\"'“”")
        text = re.sub(r"^\s*(玩家|用户)\s*[：:]\s*", "", text)
        text = re.sub(rf"^\s*{re.escape(npc_name)}\s*[：:]\s*", "", text)
        text = text.replace("\n", " ").strip()
        text = re.sub(r"\s+", " ", text)
        text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
        text = re.sub(r"(?<=[。！？；，、])\s+(?=[\u4e00-\u9fff])", "", text)
        for marker in (f"{npc_name}：", f"{npc_name}:", "玩家：", "玩家:", "用户：", "用户:"):
            pos = text.find(marker, 1)
            if pos != -1:
                text = text[:pos].strip()
                break
        text = re.sub(rf"\s*{re.escape(npc_name)}\s*[：:]\s*$", "", text).strip()
        text = re.sub(r"\s*(玩家|用户)\s*[：:]\s*$", "", text).strip()

        if self._is_chinese_only_input(player_input):
            replacements = {
                "cozy": "温馨",
                "you": "你",
                "hello": "你好",
                "OK": "好",
                "ok": "好",
                "哪里花这么多？": "至于为什么这么贵？",
                "哪里花这么多?": "至于为什么这么贵？",
            }
            for src, dst in replacements.items():
                if re.search(r"[A-Za-z]", src):
                    text = re.sub(rf"\b{re.escape(src)}\b", dst, text, flags=re.IGNORECASE)
                else:
                    text = text.replace(src, dst)
        return text[:120]

    def _looks_bad(self, response: str, player_input: str) -> bool:
        if any(phrase in response for phrase in BAD_PHRASES):
            return True
        if self._is_chinese_only_input(player_input) and re.search(r"[A-Za-z]{2,}", response):
            return True
        if DialoguePolicy.is_question(player_input) and len(response) <= 6:
            return True
        return False

    @staticmethod
    def _is_chinese_only_input(text: str) -> bool:
        return bool(re.search(r"[\u4e00-\u9fff]", text)) and not re.search(r"[A-Za-z]", text)

    def recommend_install(self) -> str:
        available = self._fetch_models()
        if not available:
            return "ollama pull qwen2.5:7b"
        for avail in available:
            if avail.startswith("qwen2.5"):
                return avail
        return "ollama pull qwen2.5:7b"

    def clear_cache(self):
        self.cache = ResponseCache()

    def cache_stats(self) -> Dict[str, Any]:
        return self.cache.stats()
