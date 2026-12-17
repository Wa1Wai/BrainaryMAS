"""
scenario.py — "遗忘之村"游戏场景

定义 4 个 NPC Agent、他们的背景故事、对话规则。
支持 Brainary 记忆模式和 Baseline（无记忆）模式的切换。
"""
import json
import os
import shutil
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from brainary_mas.agent.npc_agent import NPCAgent, NPCRole
from brainary_mas.agent.agent_manager import AgentManager
from brainary_mas.agent.gossip_protocol import GossipImportance, SharingMode, LocationType, GossipPersonality
from brainary_mas.demo.quest_system import QuestSystem
from brainary_mas.memory.memory_system import MemorySystem
from brainary_mas.memory.config import MemoryConfig
from brainary_mas.utils.game_logger import game_logger
from brainary_mas.config.mood_constants import MOOD_CN


class GameScenario:
    """遗忘之村游戏场景"""

    EPISODE_TIMEOUT: float = 300.0  # episode 超时自动收尾（秒），超过此时间自动结束旧 episode

    def __init__(self, store_dir: str = "", use_llm: bool = True,
                 sharing_mode: str = "abstract"):
        self.manager = AgentManager(sharing_mode=sharing_mode)
        self.quest = QuestSystem()
        self.current_mode: str = "brainary"  # "brainary" or "baseline"
        self.sharing_mode = sharing_mode
        # 统一 store_dir：为空时使用默认路径，确保记忆和存档路径一致
        if not store_dir:
            store_dir = str(Path.cwd() / ".brainary_store")
        self._store_dir = store_dir
        self._use_llm = use_llm
        self._chat_history: Dict[str, List[Dict[str, Any]]] = {}  # npc_id -> messages
        self._last_talk_npc_id: str = ""  # 跟踪上次对话的 NPC，用于自动结束 episode
        # ── 玩家状态：货币与背包 ──
        self.player_gold: int = 50  # 初始金币
        self.player_inventory: Dict[str, int] = {}  # 物品名 -> 数量
        self.gold_log: List[Dict[str, Any]] = []  # 金币变动记录
        # ── 打工记录：每个 NPC 只能打一次工 ──
        self._worked_npcs: set = set()
        # ── 购买记录：npc_id -> [item_name, ...] 跟踪玩家在各NPC处的消费 ──
        self._purchase_history: Dict[str, List[str]] = {}
        # 检测LLM是否可用
        if use_llm:
            try:
                from brainary_mas.utils.llm_client import LLMClient
                test = LLMClient()
                if not test.check_available():
                    print("  [场景] 未检测到可用模型，NPC使用模板对话")
                    self._use_llm = False
            except Exception:
                self._use_llm = False
        self._setup_village()

    def _setup_village(self):
        """初始化村庄的 4 个 NPC Agent"""

        # --- Agent 1: 铁匠 Iron-Hand ---
        iron_hand = self.manager.add_agent(
            npc_id="iron_hand",
            name="铁手",
            role=NPCRole.BLACKSMITH,
            connections=["lily", "zhao"],
            location=(0.0, 0.0),
            store_dir=self._store_dir,
            use_llm=self._use_llm,
        )
        iron_hand.set_fixed_dialogue("武器", "想打武器？行，你先说说要什么样的。铁的、钢的都能做。")
        iron_hand.set_fixed_dialogue("任务", "我这边炉钳坏了，正缺人手帮忙。你要是愿意搭把手，直接跟我说就行。")
        iron_hand.set_fixed_dialogue("帮助", "帮忙修炉钳？好啊。我缺一捆绳索和一瓶松油，你去集市找老赵拿，回来交给我就行。")
        iron_hand.set_fixed_dialogue("长老", "马库斯长老？他管村里的大事，修炉钳这种小事就不用麻烦他了。你直接帮我就行。")
        # 真实传播：铁匠铺在村口，属于户外
        self.manager.gossip.register_location("iron_hand", 0.0, 0.0, LocationType.OUTDOOR)
        self.manager.gossip.register_gossip_personality("iron_hand", GossipPersonality.NORMAL)

        # --- Agent 2: 旅店老板 Lily ---
        lily = self.manager.add_agent(
            npc_id="lily",
            name="莉莉",
            role=NPCRole.INNKEEPER,
            connections=["iron_hand", "zhao", "marcus"],
            location=(0.8, 0.4),
            store_dir=self._store_dir,
            use_llm=self._use_llm,
        )
        lily.set_fixed_dialogue("住店", "住店一晚 10 金币。")
        lily.set_fixed_dialogue("消息", "我什么都不知道。")
        lily.set_fixed_dialogue("吃饭", "今天的特色菜是炖肉。")
        # 真实传播：旅店是大厅，半公开空间，莉莉是八卦中心
        self.manager.gossip.register_location("lily", 0.8, 0.4, LocationType.MEETING_HALL)
        self.manager.gossip.register_gossip_personality("lily", GossipPersonality.GOSSIPY)

        # --- Agent 3: 商人 Zhao ---
        zhao = self.manager.add_agent(
            npc_id="zhao",
            name="老赵",
            role=NPCRole.MERCHANT,
            connections=["lily", "iron_hand"],
            location=(1.2, 0.1),
            store_dir=self._store_dir,
            use_llm=self._use_llm,
        )
        zhao.set_fixed_dialogue("买", "你想买什么？药水、干粮、绳索都有，报个实价给你。")
        zhao.set_fixed_dialogue("卖", "你带来的东西让我看看，品相好我给你好价。")
        zhao.set_fixed_dialogue("价格", "价钱公道，不乱要。看好了再谈价。")
        # 真实传播：集市摊位，人流量大，消息灵通
        self.manager.gossip.register_location("zhao", 1.2, 0.1, LocationType.MARKETPLACE)
        self.manager.gossip.register_gossip_personality("zhao", GossipPersonality.NORMAL)

        # --- Agent 4: 长老 Marcus ---
        marcus = self.manager.add_agent(
            npc_id="marcus",
            name="马库斯",
            role=NPCRole.ELDER,
            connections=["lily", "zhao", "iron_hand"],
            location=(5.0, 4.5),
            store_dir=self._store_dir,
            use_llm=self._use_llm,
        )
        marcus.set_fixed_dialogue("任务", "村里的事大家各管各的。铁手那边炉钳坏了，你要是想帮忙，直接去铁匠铺找他就是。")
        marcus.set_fixed_dialogue("考验", "考验倒不必。你先帮村里做点事，我自然看在眼里。")
        marcus.set_fixed_dialogue("帮助", "村里确实有些事要人帮忙。铁手那边炉钳坏了，你要是愿意，直接去铁匠铺找他问问。")
        marcus.set_fixed_dialogue("铁手", "铁手是个实在人，手艺好。他那边炉钳坏了，你要是能帮上忙就帮一把。")
        marcus.set_fixed_dialogue("铁匠", "铁手是个实在人，手艺好。他那边炉钳坏了，你要是能帮上忙就帮一把。")
        marcus.set_fixed_dialogue("炉钳", "铁手的炉钳坏了？那确实得修。你直接去铁匠铺找他，看需要什么。")
        # 真实传播：议事厅，半公开，长老谨慎不传闲话
        self.manager.gossip.register_location("marcus", 5.0, 4.5, LocationType.MEETING_HALL)
        self.manager.gossip.register_gossip_personality("marcus", GossipPersonality.CAUTIOUS)

        # 社交亲密度：莉莉和老赵是好友（集市常客），铁手和老赵是生意伙伴
        self.manager.gossip.register_social_affinity("lily", "zhao", 0.8)
        self.manager.gossip.register_social_affinity("iron_hand", "zhao", 0.6)
        self.manager.gossip.register_social_affinity("lily", "marcus", 0.5)
        # 注意：两个独立 NPC 分别注册 location，不冲突

    def switch_mode(self, mode: str):
        """切换模式：brainary / baseline"""
        if mode in ("brainary", "baseline"):
            self.current_mode = mode

    def switch_sharing_mode(self, mode: str):
        """切换 NPC 信息共享模式：abstract / realistic"""
        if mode in ("abstract", "realistic"):
            self.sharing_mode = mode
            self.manager.gossip.set_mode(mode)

    # ── 打工赚钱系统 ──────────────────────────────────────
    EARNING_KEYWORDS = ("打工", "赚钱", "挣钱", "帮忙干活", "有什么活",
                        "零工", "干活", "有什么活干", "想干活", "找活干",
                        "怎么赚钱", "缺钱", "没钱了")

    # 每个 NPC 提供的打工机会（每个 NPC 只能打一次）
    JOB_DEFINITIONS = {
        "lily": {
            "name": "打扫旅店",
            "reward": 5,
            "reply": "正好，店里忙不过来。你帮我把大堂收拾一下，客房屋顶也扫扫。干完了给你5金币，公道吧？……好了，干净多了。这5金币你拿着。",
        },
        "zhao": {
            "name": "搬运货物",
            "reward": 6,
            "reply": "来得好！我刚进了一批货，帮我搬到摊位上。小心点，别摔了。……行，码得整齐。这6金币是你的辛苦钱。",
        },
        "iron_hand": {
            "name": "铁匠铺打下手",
            "reward": 10,
            "reply": "你愿意帮忙？行，帮我拉风箱、递工具。这活儿累但学东西。……干得不错，手脚利索。这10金币你拿着，以后想学打铁随时来。",
        },
        "marcus": {
            "name": "跑腿送信",
            "reward": 8,
            "reply": "正好有封信要送到村口驿站。你跑一趟，路不远。……回来了？辛苦。这8金币你拿着，年轻人勤快是好事。",
        },
    }

    def _try_earn_gold(self, target, player_input: str) -> Optional[Dict[str, Any]]:
        """尝试打工赚钱。返回结果字典或 None。"""
        text = player_input.strip()
        if not any(kw in text for kw in self.EARNING_KEYWORDS):
            return None

        npc_id = target.npc_id
        job = self.JOB_DEFINITIONS.get(npc_id)
        if not job:
            return None

        if npc_id in self._worked_npcs:
            return {
                "reply": f"之前已经帮过我了，活儿不多，一次就够。你要是还缺钱，去问问别人看看有没有活干。",
                "mood": "",
                "notice": "",
                "gossip_spread": [],
            }

        # 铁匠的打工需要主线任务完成后才解锁
        if npc_id == "iron_hand" and not self.quest.main.completed:
            return {
                "reply": "我这儿平时确实需要人打下手，不过现在炉钳坏了腾不出手。你先帮我把炉钳修好，之后有的是活给你干。",
                "mood": "",
                "notice": "",
                "gossip_spread": [],
            }

        # 执行打工
        self._worked_npcs.add(npc_id)
        self.player_gold += job["reward"]
        self.gold_log.append({
            "type": "income", "amount": job["reward"],
            "reason": f"打工: {job['name']}（{target.name}）",
            "timestamp": time.time(),
        })
        game_logger.log_quest("earn_gold", f"{target.name}: {job['name']} +{job['reward']}金币", target.name, True)
        return {
            "reply": job["reply"],
            "mood": "高兴",
            "notice": f"💰 打工完成，获得{job['reward']}金币。当前金币：{self.player_gold}",
            "gossip_spread": [],
            "gold": self.player_gold,
            "inventory": dict(self.player_inventory),
        }

    # ── 购买系统 ──────────────────────────────────────────
    # 旅店菜单（莉莉）
    INN_MENU = {
        "麦酒": {"price": 3, "aliases": ("麦酒", "酒", "来杯酒", "喝点酒"), "icon": "🍺", "desc": "暖身子的麦酒"},
        "热汤": {"price": 5, "aliases": ("热汤", "汤", "来碗汤", "喝汤"), "icon": "🍲", "desc": "热乎乎的浓汤"},
        "炖肉": {"price": 12, "aliases": ("炖肉", "肉", "来份肉", "吃肉"), "icon": "🍖", "desc": "炖肉配烤面包"},
        "烤面包": {"price": 2, "aliases": ("面包", "烤面包", "来个面包"), "icon": "🍞", "desc": "新鲜烤面包"},
    }
    # 商人商品（老赵）
    MERCHANT_GOODS = {
        "药水": {"price": 8, "aliases": ("药水", "红药水", "蓝药水"), "icon": "🧪", "desc": "恢复用的小瓶药水"},
        "干粮": {"price": 5, "aliases": ("干粮", "粮食", "口粮"), "icon": "🍙", "desc": "赶路用的干粮"},
        "绳索": {"price": 5, "aliases": ("绳索", "绳子", "一捆绳"), "icon": "🧵", "desc": "结实的一捆绳索"},
        "松油": {"price": 5, "aliases": ("松油",), "icon": "🫗", "desc": "一瓶松油"},
    }
    # 任务捆绑商品（老赵专属，任务进行中可用）
    QUEST_BUNDLES = {
        "repair_bundle": {
            "name": "绳索+松油（任务套装）",
            "items": ("绳索", "松油"),
            "price": 8,  # 原价10，任务价8
            "icon": "📦",
            "desc": "铁手修炉钳所需材料，套装价省2金币",
            "npc_id": "zhao",
        },
    }

    # NPC -> 商品表映射
    NPC_SHOP_MAP = {
        "lily": "INN_MENU",
        "zhao": "MERCHANT_GOODS",
    }

    def get_shop(self, npc_id: str) -> Optional[Dict[str, Any]]:
        """获取指定 NPC 的商店信息（商品列表、价格、任务捆绑包）。

        返回结构::
            {
                "npc_id": "zhao",
                "npc_name": "老赵",
                "title": "老赵的杂货摊",
                "items": [
                    {"name": "药水", "price": 8, "icon": "🧪", "desc": "...", "owned": 0},
                    ...
                ],
                "bundles": [
                    {"id": "repair_bundle", "name": "...", "price": 8, "icon": "📦", "desc": "...", "items": [...]},
                ],
                "player_gold": 50,
            }
        """
        goods_attr = self.NPC_SHOP_MAP.get(npc_id)
        if not goods_attr:
            return None
        goods_map: Dict[str, Dict] = getattr(self, goods_attr)
        target = self._find_npc_by_id(npc_id)
        npc_name = target.name if target else npc_id

        items = []
        for name, info in goods_map.items():
            items.append({
                "name": name,
                "price": info["price"],
                "icon": info.get("icon", "📦"),
                "desc": info.get("desc", ""),
                "owned": self.player_inventory.get(name, 0),
            })

        # 检查可用的任务捆绑包
        bundles = []
        for bid, bundle in self.QUEST_BUNDLES.items():
            if bundle["npc_id"] != npc_id:
                continue
            # 只有任务进行到 buy_supplies 步骤时才显示
            step = self.quest.main.current_step()
            if step and step.step_id == "buy_supplies":
                owned_all = all(
                    self.player_inventory.get(item, 0) > 0 for item in bundle["items"]
                )
                bundles.append({
                    "id": bid,
                    "name": bundle["name"],
                    "price": bundle["price"],
                    "icon": bundle.get("icon", "📦"),
                    "desc": bundle["desc"],
                    "items": list(bundle["items"]),
                    "owned_all": owned_all,
                })

        shop_titles = {
            "lily": "老橡树旅店 · 菜单",
            "zhao": "老赵的杂货摊",
        }
        return {
            "npc_id": npc_id,
            "npc_name": npc_name,
            "title": shop_titles.get(npc_id, f"{npc_name}的商店"),
            "items": items,
            "bundles": bundles,
            "player_gold": self.player_gold,
        }

    def buy_item(self, npc_id: str, item_name: str) -> Dict[str, Any]:
        """显式购买单个商品（由商店 UI 调用）。

        :param npc_id: NPC ID
        :param item_name: 商品名称（必须精确匹配 goods_map 的 key）
        :return: 结果字典
        """
        goods_attr = self.NPC_SHOP_MAP.get(npc_id)
        if not goods_attr:
            return {"error": "这个NPC不卖东西", "gold": self.player_gold,
                    "inventory": dict(self.player_inventory)}
        goods_map: Dict[str, Dict] = getattr(self, goods_attr)
        if item_name not in goods_map:
            return {"error": f"没有叫「{item_name}」的商品", "gold": self.player_gold,
                    "inventory": dict(self.player_inventory)}

        price = goods_map[item_name]["price"]
        if self.player_gold < price:
            return {"error": f"金币不足，{item_name}需要{price}金币，你只有{self.player_gold}金币",
                    "gold": self.player_gold, "inventory": dict(self.player_inventory)}

        # 执行扣款 + 入包
        self.player_gold -= price
        self.player_inventory[item_name] = self.player_inventory.get(item_name, 0) + 1
        self.gold_log.append({
            "type": "expense", "amount": price,
            "reason": f"购买: {item_name}（{self._find_npc_by_id(npc_id).name if self._find_npc_by_id(npc_id) else npc_id}）",
            "timestamp": time.time(),
        })
        if npc_id not in self._purchase_history:
            self._purchase_history[npc_id] = []
        self._purchase_history[npc_id].append(item_name)
        target = self._find_npc_by_id(npc_id)
        game_logger.log_quest("purchase",
                              f"{target.name if target else npc_id}: 买{item_name} -{price}金币",
                              target.name if target else npc_id, True)
        npc_name = target.name if target else npc_id
        return {
            "reply": f"好嘞，{item_name}给你！收你{price}金币。",
            "notice": f"💰 购买{item_name}，花费{price}金币。当前金币：{self.player_gold}",
            "gold": self.player_gold,
            "inventory": dict(self.player_inventory),
            "item": item_name,
            "price": price,
        }

    def buy_bundle(self, npc_id: str, bundle_id: str) -> Dict[str, Any]:
        """购买任务捆绑包（由商店 UI 调用）。

        :param npc_id: NPC ID
        :param bundle_id: 捆绑包 ID
        :return: 结果字典
        """
        bundle = self.QUEST_BUNDLES.get(bundle_id)
        if not bundle or bundle["npc_id"] != npc_id:
            return {"error": "没有这个捆绑包", "gold": self.player_gold,
                    "inventory": dict(self.player_inventory)}

        # 验证任务步骤
        step = self.quest.main.current_step()
        if not step or step.step_id != "buy_supplies":
            return {"error": "现在还不需要这个", "gold": self.player_gold,
                    "inventory": dict(self.player_inventory)}

        # 检查是否已有全部物品
        already_has = all(self.player_inventory.get(item, 0) > 0 for item in bundle["items"])
        if already_has:
            return {"error": "你已经有了，不用再买", "gold": self.player_gold,
                    "inventory": dict(self.player_inventory)}

        price = bundle["price"]
        if self.player_gold < price:
            return {"error": f"金币不足，需要{price}金币，你只有{self.player_gold}金币",
                    "gold": self.player_gold, "inventory": dict(self.player_inventory)}

        # 执行扣款 + 入包
        self.player_gold -= price
        items_str = "、".join(bundle["items"])
        for item in bundle["items"]:
            # 只给还没有的物品
            if self.player_inventory.get(item, 0) <= 0:
                self.player_inventory[item] = self.player_inventory.get(item, 0) + 1
        self.gold_log.append({
            "type": "expense", "amount": price,
            "reason": f"购买任务套装: {items_str}（老赵）",
            "timestamp": time.time(),
        })
        if npc_id not in self._purchase_history:
            self._purchase_history[npc_id] = []
        for item in bundle["items"]:
            self._purchase_history[npc_id].append(item)
        game_logger.log_quest("purchase",
                              f"老赵: 买任务套装{items_str} -{price}金币", "老赵", True)
        return {
            "reply": f"铁手要的东西齐了！{items_str}给你，按任务价{price}金币。省了你两文。",
            "notice": f"💰 购买任务套装（{items_str}），花费{price}金币。当前金币：{self.player_gold}",
            "gold": self.player_gold,
            "inventory": dict(self.player_inventory),
            "items": list(bundle["items"]),
            "price": price,
        }

    def _find_npc_by_id(self, npc_id: str):
        """通过 npc_id 查找 NPC agent。"""
        for agent in self.manager.get_all_agents():
            if agent.npc_id == npc_id:
                return agent
        return None

    # 订单查询关键词
    ORDER_QUERY_KEYWORDS = ("我的", "呢？", "呢?", "呢", "在哪", "送到没", "好了没",
                           "上来了吗", "端上来", "我的酒", "我的菜", "我的汤")

    def _try_purchase(self, target, player_input: str) -> Optional[Dict[str, Any]]:
        """处理对话中的购买请求（旅店点餐/商人购物）。返回结果字典或 None。

        与 buy_item() 不同，此方法从自然语言中解析购买意图，
        要求同时包含购买动词和商品名称，避免仅提及物品名就触发购买。
        """
        text = player_input.strip()
        npc_id = target.npc_id

        # ── 1. 先检查是否在查询之前的订单 ──
        if any(kw in text for kw in self.ORDER_QUERY_KEYWORDS):
            orders = self._purchase_history.get(npc_id, [])
            if orders:
                item_name = orders[-1]
                if item_name in self.player_inventory and self.player_inventory[item_name] > 0:
                    reply = f"已经给你了，{item_name}就在你手上。还要点别的吗？"
                else:
                    reply = f"你的{item_name}已经算过账了，东西给你了。还需要什么？"
                return {
                    "reply": reply,
                    "mood": "",
                    "notice": "",
                    "gossip_spread": [],
                    "gold": self.player_gold,
                    "inventory": dict(self.player_inventory),
                }

        # ── 2. 检测购买意图：必须同时有购买动词 + 商品名 ──
        purchase_verbs = ("来杯", "来碗", "来份", "来个", "买", "要杯", "要碗",
                          "要份", "给我来", "来一", "喝点", "来点",
                          "买单", "结账", "打包")
        # 否定语境不算购买
        if any(kw in text for kw in ("不用", "不要", "不吃", "不喝", "算了")):
            return None

        has_verb = any(kw in text for kw in purchase_verbs)

        # 匹配商品别名
        goods_map = {}
        if npc_id == "lily":
            goods_map = self.INN_MENU
        elif npc_id == "zhao":
            goods_map = self.MERCHANT_GOODS
        else:
            return None  # 其他NPC不卖东西

        matched_items = []
        for item_name, item_info in goods_map.items():
            for alias in item_info["aliases"]:
                if alias in text:
                    matched_items.append(item_name)
                    break

        matched_item = matched_items[0] if matched_items else None

        # 没有购买动词且没有商品匹配 → 不是购买请求
        if not has_verb and not matched_item:
            return None

        # 有购买动词但没有匹配到商品 → 引导
        if has_verb and not matched_item:
            goods_list = "、".join(goods_map.keys())
            return {
                "reply": f"你要什么？我这有{goods_list}，说个名字就行。",
                "mood": "",
                "notice": "",
                "gossip_spread": [],
            }

        # 有商品匹配但没有购买动词 → 不触发购买，交给 LLM 自然回复
        if matched_item and not has_verb:
            return None

        # ── 3. 执行购买（支持多商品，如"买绳索和松油"） ──
        total_cost = 0
        purchased = []
        last_error = None
        for item in matched_items:
            result = self.buy_item(npc_id, item)
            if "error" in result:
                last_error = result["error"]
                break
            total_cost += result.get("price", 0)
            purchased.append(item)

        if not purchased:
            # 所有商品都购买失败
            return {
                "reply": last_error or "购买失败",
                "mood": "",
                "notice": "",
                "gossip_spread": [],
                "gold": self.player_gold,
                "inventory": dict(self.player_inventory),
            }

        # 构建合并回复
        if len(purchased) == 1:
            item_name_str = purchased[0]
            if npc_id == "lily":
                reply = f"好嘞，{item_name_str}马上来！收你{total_cost}金币。还要点别的吗？"
            else:
                reply = f"{item_name_str}给你，{total_cost}金币。还要看看别的吗？"
            notice = f"💰 购买{item_name_str}，花费{total_cost}金币。当前金币：{self.player_gold}"
        else:
            items_str = "和".join(purchased)
            if npc_id == "lily":
                reply = f"好嘞，{items_str}都给你备齐了！一共{total_cost}金币。还要点别的吗？"
            else:
                reply = f"{items_str}都给你，一共{total_cost}金币。还要看看别的吗？"
            notice = f"💰 购买{items_str}，共花费{total_cost}金币。当前金币：{self.player_gold}"

        return {
            "reply": reply,
            "mood": "高兴",
            "notice": notice,
            "gossip_spread": [],
            "gold": self.player_gold,
            "inventory": dict(self.player_inventory),
        }

    def talk_to(self, npc_name: str, player_input: str) -> Dict[str, Any]:
        """与指定 NPC 对话。返回包含 reply, mood, notice 的字典。"""
        # 空输入拦截
        if not player_input or not player_input.strip():
            return {"reply": "（没有听到你说什么）", "mood": "", "notice": "", "gossip_spread": []}

        # 查找 NPC
        target = None
        for agent in self.manager.get_all_agents():
            if agent.name == npc_name or agent.npc_id == npc_name:
                target = agent
                break

        if not target:
            return {"reply": f"找不到叫 '{npc_name}' 的人。", "mood": "", "notice": "", "gossip_spread": []}

        # ── 打工赚钱检测（在任务之前，避免关键词冲突） ──
        earn_result = self._try_earn_gold(target, player_input)
        if earn_result:
            self._remember_turn(target, player_input, earn_result["reply"])
            self._record_chat(target.npc_id, player_input, earn_result["reply"],
                              earn_result.get("notice", ""), [])
            game_logger.log_dialogue(target.npc_id, player_input, earn_result["reply"],
                                     earn_result.get("mood", ""), "")
            return earn_result

        quest_turn = None
        if self.current_mode == "brainary":
            player_state = {
                "gold": self.player_gold,
                "inventory": dict(self.player_inventory),
            }
            quest_turn = self.quest.handle_dialogue(target.npc_id, player_input, player_state)
            if quest_turn:
                self.quest.set_notice(quest_turn.notice)
                # ── 应用货币/背包变动 ──
                if quest_turn.progressed and not quest_turn.skipped:
                    self._apply_quest_rewards(quest_turn)
            else:
                self.quest.set_notice("")

        # ── 购买系统检测（在任务之后，只处理非任务相关的购买） ──
        if not (quest_turn and quest_turn.progressed):
            purchase_result = self._try_purchase(target, player_input)
            if purchase_result:
                # 购买成功后，检查是否完成了任务步骤的 check_items 要求
                if self.current_mode == "brainary" and "error" not in purchase_result:
                    quest_notice = self._check_purchase_quest_advance(target.npc_id, player_input)
                    if quest_notice:
                        if purchase_result.get("notice"):
                            purchase_result["notice"] += "\n" + quest_notice
                        else:
                            purchase_result["notice"] = quest_notice
                        # 更新金币和背包（任务奖励可能改变了状态）
                        purchase_result["gold"] = self.player_gold
                        purchase_result["inventory"] = dict(self.player_inventory)
                self._remember_turn(target, player_input, purchase_result["reply"])
                self._record_chat(target.npc_id, player_input, purchase_result["reply"],
                                  purchase_result.get("notice", ""), [])
                game_logger.log_dialogue(target.npc_id, player_input, purchase_result["reply"],
                                         purchase_result.get("mood", ""), "")
                return purchase_result

        # 如果使用 Brainary 模式且是首次对话，开始一个新 episode
        if self.current_mode == "brainary":
            # 切换 NPC 时自动结束上一个 NPC 的 episode
            if self._last_talk_npc_id and self._last_talk_npc_id != target.npc_id:
                prev_agent = self.manager.get_agent(self._last_talk_npc_id)
                if prev_agent and prev_agent.memory._episode_id:
                    prev_agent.memory.end_episode(success=True)
            self._last_talk_npc_id = target.npc_id

            # episode 超时自动收尾：同一 NPC 但距离上次对话时间过长，结束旧 episode 开新的
            if target.memory._episode_id and target.memory._episode_start_time:
                elapsed = time.time() - target.memory._episode_start_time
                if elapsed > self.EPISODE_TIMEOUT:
                    target.memory.end_episode(success=True)

            if not target.memory._episode_id:
                task_desc = f"与{target.name}对话"
                if quest_turn and quest_turn.progressed:
                    task_desc = f"任务推进: {quest_turn.step_id}"
                target.memory.begin_episode(
                    task_instruction=task_desc,
                    scene="village_conversation"
                )

        # 注入任务状态到 NPC 上下文（让 LLM 感知任务进度，避免矛盾回复）
        if self.current_mode == "brainary":
            quest_state = self._build_quest_state(target, quest_turn)
            target.set_quest_state(quest_state)

        # 获取回应
        # 任务推进时或阻塞型回复（金币不足/缺少物品）时 override LLM 回复；
        # 非推进型 quest 回合（redirect/进度查询）交给 LLM 结合 quest_state 自然回答
        override = None
        if quest_turn and quest_turn.reply:
            if quest_turn.progressed or quest_turn.blocking:
                override = quest_turn.reply
        result = self.manager.player_interact(
            target.npc_id, player_input,
            use_brainary=(self.current_mode == "brainary"),
            response_override=override,
        )
        # 兼容：如果返回的是字符串（旧调用方），包装成字典
        if isinstance(result, str):
            result = {"reply": result, "mood": ""}
        response = result.get("reply", str(result))
        mood = result.get("mood", "")

        gossip_spread: List[str] = []
        if quest_turn and quest_turn.progressed:
            gossip_spread = self._trigger_quest_gossip(target, player_input)
            # Log quest progression
            game_logger.log_quest(
                quest_turn.step_id or "unknown",
                quest_turn.reply[:60] if quest_turn.reply else "",
                target.name,
                True,
            )
            # Log memory update for quest progression
            game_logger.log_memory(
                target.name,
                "episodic",
                {"event": "quest_progressed", "step": quest_turn.step_id, "npc": target.name},
            )

        # 如果使用 Brainary 模式，触发 gossip（信息传播）
        if self.current_mode == "brainary":
            # 分析玩家输入中是否有关键词触发 gossip
            if not quest_turn or quest_turn.progressed:
                gossip_topics = {
                    "帮你": ("修复工具", GossipImportance.MEDIUM),
                    "修复工具": ("修复工具", GossipImportance.MEDIUM),
                    "炉钳": ("修复工具", GossipImportance.MEDIUM),
                    "帮助": ("需要帮助", GossipImportance.MEDIUM),
                    "绳索": ("修复工具", GossipImportance.MEDIUM),
                    "松油": ("修复工具", GossipImportance.MEDIUM),
                    "偷": ("偷窃事件", GossipImportance.HIGH),
                    "战斗": ("战斗事件", GossipImportance.HIGH),
                    "秘密": ("秘密信息", GossipImportance.CRITICAL),
                    "宝物": ("宝物消息", GossipImportance.HIGH),
                    "任务": ("新任务", GossipImportance.MEDIUM),
                }
                for keyword, (topic, importance) in gossip_topics.items():
                    if keyword in player_input and topic != "修复工具":
                        # 修复工具已在 _trigger_quest_gossip 中触发，避免重复
                        receivers = self.manager.trigger_gossip(
                            target.npc_id,
                            topic,
                            importance,
                            event_summary=f"玩家对{target.name}说：{player_input[:50]}",
                        )
                        if receivers:
                            spread_names = [
                                self.manager.get_agent(rid).name
                                for rid in receivers
                                if self.manager.get_agent(rid)
                            ]
                            for name in spread_names:
                                if name not in gossip_spread:
                                    gossip_spread.append(name)
                        break

        # 去重
        seen = set()
        gossip_spread = [x for x in gossip_spread if not (x in seen or seen.add(x))]

        notice = self.quest.consume_notice()
        # 只有任务实际推进时才弹出通知，不再每条消息都显示任务提示
        # 任务提示可通过顶部任务栏和任务面板查看
        # 记录对话历史（玩家可见）
        self._record_chat(target.npc_id, player_input, response, notice, gossip_spread)
        # Log NPC state change
        trust = target.memory.semantic.reputation.trust_level
        game_logger.log_npc_state(target.name, mood, round(trust, 2), target.total_interactions)
        # Log gossip spread
        if gossip_spread:
            game_logger.log_gossip(target.name, gossip_spread, "dialogue_event")
        return {
            "reply": response,
            "mood": mood,
            "notice": notice or "",
            "gossip_spread": gossip_spread,
            "gold": self.player_gold,
            "inventory": dict(self.player_inventory),
        }

    def _remember_turn(self, target, player_input: str, reply: str) -> None:
        """把一条已生成回复的对话写入 NPC 记忆。

        打工与购买分支在 talk_to 中提前 return，跳过了 episode 生命周期管理和
        manager.player_interact，结果玩家说过的话不进入三层记忆——NPC 随后被问
        "我刚才说了什么"时答不上来。这里复用同一套写入路径，并用
        response_override 固定已生成的回复，避免重复调用 LLM。
        """
        if self.current_mode != "brainary":
            return

        # 切换 NPC 时结束上一个 NPC 的 episode
        if self._last_talk_npc_id and self._last_talk_npc_id != target.npc_id:
            prev_agent = self.manager.get_agent(self._last_talk_npc_id)
            if prev_agent and prev_agent.memory._episode_id:
                prev_agent.memory.end_episode(success=True)
        self._last_talk_npc_id = target.npc_id

        # episode 超时自动收尾
        if target.memory._episode_id and target.memory._episode_start_time:
            if time.time() - target.memory._episode_start_time > self.EPISODE_TIMEOUT:
                target.memory.end_episode(success=True)

        if not target.memory._episode_id:
            target.memory.begin_episode(
                task_instruction=f"与{target.name}对话",
                scene="village_conversation",
            )

        self.manager.player_interact(
            target.npc_id, player_input,
            use_brainary=True,
            response_override=reply,
        )

    def _apply_quest_rewards(self, quest_turn) -> None:
        """应用任务推进带来的货币与背包变动。"""
        # 消耗金币（购买步骤）
        if quest_turn.gold_change < 0:
            cost = abs(quest_turn.gold_change)
            self.player_gold = max(0, self.player_gold - cost)
            self.gold_log.append({
                "type": "expense", "amount": cost,
                "reason": f"任务: {quest_turn.step_id}",
                "timestamp": time.time(),
            })
        # 获得金币（奖励步骤）
        elif quest_turn.gold_change > 0:
            self.player_gold += quest_turn.gold_change
            self.gold_log.append({
                "type": "income", "amount": quest_turn.gold_change,
                "reason": f"任务奖励: {quest_turn.step_id}",
                "timestamp": time.time(),
            })
        # 获得物品（购买步骤给予物品）
        if quest_turn.items_gained:
            for item in quest_turn.items_gained:
                self.player_inventory[item] = self.player_inventory.get(item, 0) + 1
        # 消耗物品（交付步骤消耗物品）
        if quest_turn.items_consumed:
            for item in quest_turn.items_consumed:
                if self.player_inventory.get(item, 0) > 0:
                    self.player_inventory[item] -= 1
                    if self.player_inventory[item] <= 0:
                        del self.player_inventory[item]

    def _check_purchase_quest_advance(self, npc_id: str, player_input: str) -> str:
        """购买成功后，检查是否完成了任务步骤的 check_items 要求。

        当玩家通过对话购买物品后，如果当前任务步骤有 check_items 且玩家已拥有所有物品，
        则自动推进任务步骤（跳过购买步骤），确保后续交付步骤可以正常触发。

        :return: 任务推进的通知文本，未推进则返回空字符串。
        """
        step = self.quest.main.current_step()
        if not step or not step.check_items:
            return ""
        if step.npc_id != npc_id:
            return ""

        # 检查玩家是否已拥有所有所需物品
        already_has = all(self.player_inventory.get(item, 0) > 0 for item in step.check_items)
        if not already_has:
            return ""

        # 再次调用 handle_dialogue，此时 check_items 检测到已拥有物品会自动跳过步骤
        player_state = {
            "gold": self.player_gold,
            "inventory": dict(self.player_inventory),
        }
        quest_turn = self.quest.handle_dialogue(npc_id, player_input, player_state)
        if quest_turn and quest_turn.progressed:
            # skipped 步骤的 gold_change=0, items_gained=[]，apply 是 no-op
            if not quest_turn.skipped:
                self._apply_quest_rewards(quest_turn)
            # 触发任务 gossip
            target = self._find_npc_by_id(npc_id)
            if target:
                self._trigger_quest_gossip(target, player_input)
            game_logger.log_quest(
                quest_turn.step_id or "unknown",
                "购买后自动推进任务",
                target.name if target else npc_id,
                True,
            )
            return quest_turn.notice
        return ""

    def get_player_state(self) -> Dict[str, Any]:
        """获取玩家状态（金币、背包、交易记录）。"""
        return {
            "gold": self.player_gold,
            "inventory": dict(self.player_inventory),
            "gold_log": list(self.gold_log[-20:]),  # 最近20条记录
        }

    def _build_quest_state(self, target, quest_turn) -> Dict[str, Any]:
        """构建任务状态信息，注入到 NPC 上下文中让 LLM 感知任务进度。

        这解决了以下问题：
        - NPC 不知道玩家是否已接受任务，导致回复矛盾
        - NPC 不知道当前任务进度，给出不相关的指引
        """
        step = self.quest.main.current_step()
        if step is None:
            return {"completed": True, "current_step": "", "step_title": "",
                    "progress": f"{len(self.quest.main.history)}/{len(self.quest.main.steps)}",
                    "accepted": True}

        # 判断玩家是否已接受任务（有历史记录或当前轮次推进了任务）
        accepted = bool(self.quest.main.history) or (quest_turn and quest_turn.progressed)

        return {
            "current_step": step.step_id,
            "step_title": step.title,
            "progress": f"{len(self.quest.main.history)}/{len(self.quest.main.steps)}",
            "completed": self.quest.main.completed,
            "accepted": accepted,
            "npc_id": step.npc_id,
            "instruction": step.instruction,
        }

    def _record_chat(self, npc_id: str, player_input: str, npc_reply: str,
                     notice: str = "", gossip_spread: List[str] = None):
        """记录一条对话历史（玩家可见的聊天记录）"""
        if npc_id not in self._chat_history:
            self._chat_history[npc_id] = []
        self._chat_history[npc_id].append({
            "timestamp": time.time(),
            "player": player_input,
            "npc": npc_reply,
            "notice": notice or "",
            "gossip_spread": gossip_spread or [],
        })

    def get_chat_history(self, npc_id: str) -> List[Dict[str, Any]]:
        """获取指定 NPC 的对话历史"""
        return self._chat_history.get(npc_id, [])

    def get_all_chat_history(self) -> Dict[str, List[Dict[str, Any]]]:
        """获取所有 NPC 的对话历史"""
        return dict(self._chat_history)

    def _find_npc(self, npc_name: str):
        """查找 NPC agent"""
        for agent in self.manager.get_all_agents():
            if agent.name == npc_name or agent.npc_id == npc_name:
                return agent
        return None

    # ── 存档系统 ──────────────────────────────────────────

    def _saves_dir(self) -> Path:
        """存档目录路径"""
        return Path(self._store_dir) / "saves"

    def list_saves(self) -> List[Dict[str, Any]]:
        """列出所有存档，按时间倒序"""
        saves_dir = self._saves_dir()
        if not saves_dir.exists():
            return []
        saves = []
        for save_dir in saves_dir.iterdir():
            if not save_dir.is_dir():
                continue
            meta_path = save_dir / "meta.json"
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    meta["save_id"] = save_dir.name
                    saves.append(meta)
                except Exception:
                    continue
        saves.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return saves

    def create_save(self, name: str = "") -> Dict[str, Any]:
        """创建存档"""
        save_id = f"save_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}"
        save_dir = self._saves_dir() / save_id
        save_dir.mkdir(parents=True, exist_ok=True)

        message_count = sum(len(msgs) for msgs in self._chat_history.values())
        meta = {
            "id": save_id,
            "name": name or f"存档 {datetime.now().strftime('%m-%d %H:%M')}",
            "created_at": datetime.now().isoformat(),
            "message_count": message_count,
            "npc_count": len(self.manager.get_all_agents()),
            "quest_progress": self.quest.status_line(),
        }
        (save_dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

        # 保存对话历史
        (save_dir / "chat_history.json").write_text(
            json.dumps(self._chat_history, ensure_ascii=False, indent=2,
                       default=str), encoding="utf-8")

        # 保存任务状态
        (save_dir / "quest_state.json").write_text(
            json.dumps(self.quest.serialize_state(), ensure_ascii=False, indent=2),
            encoding="utf-8")

        # 保存玩家状态（金币、背包、交易记录）
        player_state = {
            "gold": self.player_gold,
            "inventory": self.player_inventory,
            "gold_log": self.gold_log,
            "worked_npcs": list(self._worked_npcs),
            "purchase_history": self._purchase_history,
        }
        (save_dir / "player_state.json").write_text(
            json.dumps(player_state, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8")

        # 复制记忆文件
        memory_backup = save_dir / "memory"
        memory_backup.mkdir(exist_ok=True)
        store_path = Path(self._store_dir)
        for agent in self.manager.get_all_agents():
            npc_memory_dir = store_path / agent.name
            if npc_memory_dir.exists():
                dest = memory_backup / agent.name
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(npc_memory_dir, dest)

        return meta

    def load_save(self, save_id: str) -> Dict[str, Any]:
        """加载存档（恢复到当前场景内存中）"""
        save_dir = self._saves_dir() / save_id
        if not save_dir.exists():
            return {"error": "存档不存在", "save_id": save_id}

        # 恢复对话历史
        chat_path = save_dir / "chat_history.json"
        if chat_path.exists():
            self._chat_history = json.loads(chat_path.read_text(encoding="utf-8"))
        else:
            self._chat_history = {}

        # 恢复任务状态
        quest_path = save_dir / "quest_state.json"
        if quest_path.exists():
            self.quest.deserialize_state(
                json.loads(quest_path.read_text(encoding="utf-8")))

        # 恢复玩家状态（金币、背包、交易记录）
        player_path = save_dir / "player_state.json"
        if player_path.exists():
            ps = json.loads(player_path.read_text(encoding="utf-8"))
            self.player_gold = ps.get("gold", 50)
            self.player_inventory = ps.get("inventory", {})
            self.gold_log = ps.get("gold_log", [])
            self._worked_npcs = set(ps.get("worked_npcs", []))
            self._purchase_history = ps.get("purchase_history", {})
        else:
            self.player_gold = 50
            self.player_inventory = {}
            self.gold_log = []
            self._worked_npcs = set()
            self._purchase_history = {}

        # 恢复记忆文件并重载
        memory_backup = save_dir / "memory"
        store_path = Path(self._store_dir)
        for agent in self.manager.get_all_agents():
            npc_memory_src = memory_backup / agent.name
            npc_memory_dst = store_path / agent.name
            if npc_memory_dst.exists():
                shutil.rmtree(npc_memory_dst)
            if npc_memory_src.exists():
                shutil.copytree(npc_memory_src, npc_memory_dst)
            # 重新初始化记忆系统（从磁盘加载）
            agent.memory = MemorySystem(
                config=MemoryConfig(store_dir=self._store_dir),
                npc_name=agent.name,
                npc_role=agent.profile["title"],
            )

        return {"status": "ok", "save_id": save_id}

    def new_game(self) -> Dict[str, Any]:
        """新建游戏（清除所有记忆和历史）"""
        self._chat_history = {}
        self.quest = QuestSystem()
        self.player_gold = 50
        self.player_inventory = {}
        self.gold_log = []
        self._worked_npcs = set()
        self._purchase_history = {}

        store_path = Path(self._store_dir)
        for agent in self.manager.get_all_agents():
            npc_memory_dir = store_path / agent.name
            if npc_memory_dir.exists():
                shutil.rmtree(npc_memory_dir)
            agent.memory = MemorySystem(
                config=MemoryConfig(store_dir=self._store_dir),
                npc_name=agent.name,
                npc_role=agent.profile["title"],
            )
            agent.total_interactions = 0
            agent.last_interaction_time = 0.0

        return {"status": "ok"}

    def delete_save(self, save_id: str) -> Dict[str, Any]:
        """删除存档"""
        save_dir = self._saves_dir() / save_id
        if not save_dir.exists():
            return {"error": "存档不存在", "save_id": save_id}
        shutil.rmtree(save_dir)
        return {"status": "ok", "save_id": save_id}

    def _trigger_quest_gossip(self, target, player_input: str) -> List[str]:
        """触发任务相关 gossip，返回接收者名称列表。"""
        receivers = self.manager.trigger_gossip(
            target.npc_id,
            "修复工具",
            GossipImportance.MEDIUM,
            event_summary=f"玩家对{target.name}说：{player_input[:50]}",
        )
        return [
            self.manager.get_agent(rid).name
            for rid in receivers
            if self.manager.get_agent(rid)
        ]

    def end_conversation(self, npc_name: str):
        """结束与指定 NPC 的对话"""
        for agent in self.manager.get_all_agents():
            if agent.name == npc_name:
                if agent.memory._episode_id:
                    agent.memory.end_episode(success=True)

    def get_npc_list(self) -> List[Dict[str, Any]]:
        """获取 NPC 列表"""
        return [
            {
                "id": agent.npc_id,
                "name": agent.name,
                "title": agent.profile["title"],
                "personality": agent.profile["personality"],
                "greeting": agent.profile["greeting"],
            }
            for agent in self.manager.get_all_agents()
        ]

    def get_village_report(self) -> str:
        """获取村庄状态报告（显示记忆系统效果）"""
        status = self.manager.get_village_status()
        lines = ["=" * 50, "       遗忘之村 — 状态报告", "=" * 50, ""]
        lines.append(self.quest.report())
        lines.append("")

        if self.current_mode == "brainary":
            lines.append("  [Brainary] 记忆模式（NPC有记忆）")
        else:
            lines.append("  [Baseline] 模式（NPC无记忆）")

        sharing_label = "真实传播" if self.sharing_mode == "realistic" else "抽象传播"
        lines.append(f"  信息共享模式: {sharing_label}")
        lines.append(f"  NPC数量: {len(status)}")
        lines.append(f"  结构化消息数: {len(self.manager.get_message_log())}")
        if self.sharing_mode == "realistic":
            lines.append(f"  待投递消息数: {len(self.manager.get_pending_gossip())}")
        lines.append("")

        for npc_id, info in status.items():
            if self.current_mode == "brainary":
                lines.append(f"  [{info['title']}] {info['name']}")
                lines.append(f"    1. 交互次数: {info['total_interactions']}")
                lines.append(f"    2. 情景记忆: {info['episodic_count']} 条")
                lines.append(f"    3. 语义记忆 - 信任度: {info['reputation_trust']}")
                lines.append(f"              友善度: {info['reputation_kindness']}")
                lines.append(f"              实体聚合: {info['entity_count']} 个")
                mood_cn = MOOD_CN
                raw = info['mood']
                lines.append(f"    当前情绪: {mood_cn.get(raw, raw)}")
            else:
                lines.append(f"  [{info['title']}] {info['name']}")
                lines.append(f"    交互次数: {info['total_interactions']}")
                lines.append(f"    对话固定，无记忆系统")
            lines.append("")

        # Gossip 摘要
        if self.current_mode == "brainary":
            lines.append("-" * 50)
            lines.append("  村庄八卦动态：")
            for agent in self.manager.get_all_agents():
                gossip = self.manager.get_gossip_summary(agent.npc_id)
                if gossip:
                    lines.append(f"    {agent.name}: {gossip}")
            lines.append("")

        return "\n".join(lines)
