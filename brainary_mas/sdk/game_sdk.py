"""
game_sdk.py — 游戏开发者集成 SDK

提供简洁的 API 让游戏开发者快速接入 BrainaryMAS NPC 对话系统。

``BrainarySDK`` 封装了底层 ``GameScenario``、``AgentManager``、``QuestSystem``
和 ``game_logger`` 等模块，对外暴露统一的、易用的接口，涵盖:

    - NPC 管理（添加 / 秸除 / 查询 / 状态控制）
    - 对话系统（与 NPC 对话、获取历史）
    - 任务系统（查询状态 / 详情 / 重置）
    - 记忆系统（查询 / 清除 NPC 记忆）
    - 存档系统（保存 / 加载 / 列出 / 删除 / 新建）
    - 调试 & 监控（日志 / 统计 / Markdown 报告导出）
    - 事件钩子（注册回调响应游戏事件）
    - 配置管理（重载 / 查询）
    - 模式切换（brainary / baseline、abstract / realistic）

用法示例::

    from brainary_mas.sdk import BrainarySDK, GameEvent

    sdk = BrainarySDK(store_dir="./game_data", use_llm=False)

    # 注册事件回调
    def on_dialogue_end(data):
        details = data.get("details", {})
        print(f"[回调] {details.get('npc_name')}: {details.get('npc_reply')}")

    sdk.on(GameEvent.ON_DIALOGUE_END, on_dialogue_end)

    # 与 NPC 对话
    result = sdk.talk("iron_hand", "你好")
    print(result["reply"])

    # 查询 NPC 状态
    status = sdk.get_npc_status("iron_hand")
    print(f"情绪: {status['mood']}, 信任度: {status['trust']}")

    # 保存游戏
    save = sdk.save_game("第一章完成")

    # 导出调试报告
    sdk.export_report("./debug_report.md")

SDK 返回值均为 JSON 可序列化的字典 / 列表，可直接用于 HTTP API 响应。
"""
from __future__ import annotations

import os
import shutil
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from brainary_mas.agent.npc_agent import NPCRole
from brainary_mas.config.prompt_manager import prompt_manager
from brainary_mas.demo.scenario import GameScenario
from brainary_mas.memory.config import MemoryConfig
from brainary_mas.memory.memory_system import MemorySystem
from brainary_mas.sdk.event_hooks import EventHook, SUPPORTED_EVENTS
from brainary_mas.utils.game_logger import EventType, game_logger


# ── 角色字符串 -> NPCRole 枚举映射 ──────────────────────────────────────
_ROLE_MAP: Dict[str, NPCRole] = {role.value: role for role in NPCRole}

# ── game_logger EventType -> 事件钩子名称映射 ───────────────────────────
# SAVE 事件需根据 details.action 区分 on_save / on_load，单独处理
_LOG_TO_HOOK: Dict[EventType, str] = {
    EventType.DIALOGUE:   "on_dialogue_end",
    EventType.QUEST:      "on_quest_progress",
    EventType.MEMORY:     "on_memory_update",
    EventType.GOSSIP:     "on_gossip_spread",
    EventType.NPC_STATE:  "on_npc_state_change",
    EventType.ERROR:      "on_error",
}


class GameEvent:
    """游戏事件常量。

    用于 ``BrainarySDK.on()`` 注册回调时引用事件名称，
    避免拼写错误。

    示例::

        sdk.on(GameEvent.ON_DIALOGUE_END, my_callback)
    """

    ON_DIALOGUE_START = "on_dialogue_start"
    ON_DIALOGUE_END = "on_dialogue_end"
    ON_QUEST_PROGRESS = "on_quest_progress"
    ON_NPC_STATE_CHANGE = "on_npc_state_change"
    ON_GOSSIP_SPREAD = "on_gossip_spread"
    ON_MEMORY_UPDATE = "on_memory_update"
    ON_ERROR = "on_error"
    ON_SAVE = "on_save"
    ON_LOAD = "on_load"


class BrainarySDK:
    """游戏开发者集成 SDK — 提供简洁的 API 让开发者快速接入 NPC 对话系统。

    :param store_dir: 记忆与存档的存储目录。为空时使用系统临时目录。
    :param use_llm: 是否启用 LLM 生成对话。不可用时自动回退到模板对话。
    :param sharing_mode: 信息共享模式，``"abstract"``（抽象传播）或
        ``"realistic"``（真实传播）。
    """

    def __init__(self, store_dir: str = "", use_llm: bool = True,
                 sharing_mode: str = "abstract") -> None:
        # 初始化底层游戏场景
        self._scenario = GameScenario(
            store_dir=store_dir,
            use_llm=use_llm,
            sharing_mode=sharing_mode,
        )
        # 事件钩子系统
        self.hooks = EventHook()
        # 安装 game_logger 事件转发
        self._install_logger_hook()

    # ================================================================
    #  NPC 管理
    # ================================================================

    def add_npc(self, npc_id: str, name: str, role: str,
                personality: str = "", greeting: str = "",
                connections: Optional[List[str]] = None,
                location: Optional[Tuple[float, float]] = None) -> Dict[str, Any]:
        """添加自定义 NPC。

        :param npc_id: NPC 唯一标识符（如 ``"guard_01"``）
        :param name: NPC 显示名称（如 ``"守卫阿强"``）
        :param role: NPC 角色类型，可选值:
            ``elder`` / ``innkeeper`` / ``merchant`` / ``blacksmith``
            / ``guard`` / ``villager`` / ``mysterious``
        :param personality: NPC 性格描述（如 ``"严肃、忠诚"``）。
            为空时使用角色默认性格。
        :param greeting: NPC 开场白。为空时使用角色默认开场白。
        :param connections: 社交连接的 NPC ID 列表。
        :param location: NPC 位置坐标 ``(x, y)``，用于真实传播模式。
        :return: 新增 NPC 的信息字典，失败时返回 ``{"error": "..."}``
        """
        try:
            npc_role = _ROLE_MAP.get(role)
            if npc_role is None:
                return {
                    "error": (
                        f"不支持的角色类型 '{role}'。"
                        f"可选: {sorted(_ROLE_MAP.keys())}"
                    )
                }

            # 检查 ID 是否已存在
            if self._scenario.manager.get_agent(npc_id) is not None:
                return {"error": f"NPC ID '{npc_id}' 已存在"}

            agent = self._scenario.manager.add_agent(
                npc_id=npc_id,
                name=name,
                role=npc_role,
                connections=connections,
                location=location,
                store_dir=self._scenario._store_dir,
                use_llm=self._scenario._use_llm,
            )

            # 覆盖性格和开场白（创建新字典，不影响共享的 ROLE_PROFILES）
            agent.profile = {**agent.profile}
            if personality:
                agent.profile["personality"] = personality
            if greeting:
                agent.profile["greeting"] = greeting

            game_logger.log_npc_state(
                agent.name, "平静", 0.0, 0,
            )
            return {
                "id": agent.npc_id,
                "name": agent.name,
                "title": agent.profile["title"],
                "personality": agent.profile["personality"],
                "greeting": agent.profile["greeting"],
                "connections": connections or [],
            }
        except Exception as e:
            game_logger.log_error(f"add_npc({npc_id})", e)
            return {"error": str(e)}

    def remove_npc(self, npc_id: str) -> Dict[str, Any]:
        """移除 NPC。

        :param npc_id: NPC 标识符
        :return: ``{"status": "ok"}`` 或 ``{"error": "..."}`
        """
        try:
            agent = self._scenario.manager.get_agent(npc_id)
            if agent is None:
                return {"error": f"找不到 NPC: {npc_id}"}

            agent_name = agent.name
            # 从管理器移除
            self._scenario.manager.agents.pop(npc_id, None)
            # 从社交网络移除
            self._scenario.manager.gossip._agent_networks.pop(npc_id, None)

            # 清理对话历史
            self._scenario._chat_history.pop(npc_id, None)

            return {"status": "ok", "removed": npc_id, "name": agent_name}
        except Exception as e:
            game_logger.log_error(f"remove_npc({npc_id})", e)
            return {"error": str(e)}

    def get_npcs(self) -> List[Dict[str, Any]]:
        """获取所有 NPC 列表。

        :return: NPC 信息字典列表，每项包含 ``id``、``name``、``title``、
            ``personality``、``greeting``
        """
        try:
            return self._scenario.get_npc_list()
        except Exception as e:
            game_logger.log_error("get_npcs", e)
            return []

    def get_npc_status(self, npc_id: str) -> Dict[str, Any]:
        """获取 NPC 状态（情绪、信任度、交互次数）。

        :param npc_id: NPC 标识符
        :return: NPC 状态字典，包含 ``id``、``name``、``title``、``mood``、
            ``trust``、``kindness``、``total_interactions``、``episodic_count`` 等。
            找不到 NPC 时返回 ``{"error": "..."}``
        """
        try:
            agent = self._find_agent(npc_id)
            if agent is None:
                return {"error": f"找不到 NPC: {npc_id}"}

            mem = agent.memory
            return {
                "id": agent.npc_id,
                "name": agent.name,
                "title": agent.profile["title"],
                "role": agent.role.value,
                "mood": mem.working.npc_mood.content,
                "trust": round(mem.semantic.reputation.trust_level, 2),
                "kindness": round(mem.semantic.reputation.kindness_score, 2),
                "total_interactions": agent.total_interactions,
                "episodic_count": len(mem.episodic),
                "entity_count": len(mem.semantic.entities),
                "is_active": agent.is_active,
                "reputation_summary": mem.semantic.get_reputation_summary(),
            }
        except Exception as e:
            game_logger.log_error(f"get_npc_status({npc_id})", e)
            return {"error": str(e)}

    def set_npc_mood(self, npc_id: str, mood: str) -> Dict[str, Any]:
        """设置 NPC 情绪。

        :param npc_id: NPC 标识符
        :param mood: 情绪描述（如 ``"高兴"``、``"愤怒"``、``"平静"``）
        :return: ``{"status": "ok"}`` 或 ``{"error": "..."}`
        """
        try:
            agent = self._find_agent(npc_id)
            if agent is None:
                return {"error": f"找不到 NPC: {npc_id}"}

            old_mood = agent.memory.working.npc_mood.content
            agent.memory.working.set_mood(mood)

            game_logger.log_npc_state(
                agent.name, mood,
                round(agent.memory.semantic.reputation.trust_level, 2),
                agent.total_interactions,
            )
            return {
                "status": "ok",
                "npc_id": npc_id,
                "name": agent.name,
                "old_mood": old_mood,
                "new_mood": mood,
            }
        except Exception as e:
            game_logger.log_error(f"set_npc_mood({npc_id})", e)
            return {"error": str(e)}

    # ================================================================
    #  对话系统
    # ================================================================

    def talk(self, npc_id: str, message: str) -> Dict[str, Any]:
        """与 NPC 对话，返回回复、情绪、任务提示等。

        :param npc_id: NPC 标识符或名称
        :param message: 玩家输入的消息
        :return: 对话结果字典，包含:
            - ``reply``: NPC 回复文本
            - ``mood``: NPC 当前情绪
            - ``notice``: 任务提示（无可为空字符串）
            - ``gossip_spread``: 八卦传播到的 NPC 名称列表

        事件钩子:
            - ``on_dialogue_start``: 对话开始前触发
            - ``on_dialogue_end``: 对话结束后触发（由 game_logger 事件转发）
        """
        try:
            agent = self._find_agent(npc_id)
            # 统一使用 npc_name 传入 talk_to（talk_to 同时支持名称和 ID）
            talk_target = agent.name if agent else npc_id
            actual_npc_id = agent.npc_id if agent else npc_id

            # 触发对话开始事件
            self.hooks.trigger("on_dialogue_start", {
                "npc_id": actual_npc_id,
                "npc_name": talk_target,
                "message": message,
                "timestamp": time.time(),
            })

            # 调用底层对话
            result = self._scenario.talk_to(talk_target, message)

            # talk_to 内部不记录 dialogue 日志，这里补充记录
            # （这会通过 game_logger 钩子自动触发 on_dialogue_end 事件）
            game_logger.log_dialogue(
                npc_name=talk_target,
                player_input=message,
                npc_reply=result.get("reply", ""),
                mood=result.get("mood", ""),
            )

            return result
        except Exception as e:
            game_logger.log_error(f"talk({npc_id})", e)
            return {
                "reply": f"对话出错: {e}",
                "mood": "",
                "notice": "",
                "gossip_spread": [],
            }

    def get_chat_history(self, npc_id: str) -> List[Dict[str, Any]]:
        """获取与指定 NPC 的对话历史。

        :param npc_id: NPC 标识符
        :return: 对话记录列表，每项包含 ``timestamp``、``player``、``npc``、
            ``notice``、``gossip_spread``
        """
        try:
            return self._scenario.get_chat_history(npc_id)
        except Exception as e:
            game_logger.log_error(f"get_chat_history({npc_id})", e)
            return []

    def get_all_history(self) -> Dict[str, List[Dict[str, Any]]]:
        """获取所有对话历史。

        :return: 以 NPC ID 为 key、对话记录列表为 value 的字典
        """
        try:
            return self._scenario.get_all_chat_history()
        except Exception as e:
            game_logger.log_error("get_all_history", e)
            return {}

    # ================================================================
    #  任务系统
    # ================================================================

    def get_quest_status(self) -> Dict[str, Any]:
        """获取当前任务状态。

        :return: 包含 ``status``（状态文本）和 ``hint``（下一步提示）的字典
        """
        try:
            return {
                "status": self._scenario.quest.status_line(),
                "hint": self._scenario.quest.hint(),
            }
        except Exception as e:
            game_logger.log_error("get_quest_status", e)
            return {"error": str(e)}

    def get_quest_details(self) -> List[Dict[str, Any]]:
        """获取任务详情（结构化）。

        :return: 任务线列表，每项包含 ``quest_id``、``title``、
            ``current_index``、``total_steps``、``completed``、``steps``
        """
        try:
            return self._scenario.quest.get_quest_details()
        except Exception as e:
            game_logger.log_error("get_quest_details", e)
            return []

    def reset_quest(self) -> Dict[str, Any]:
        """重置任务进度。

        :return: ``{"status": "ok"}``
        """
        try:
            from brainary_mas.demo.quest_system import QuestSystem
            self._scenario.quest = QuestSystem()
            game_logger.log_quest("reset", "重置任务", "system", True)
            return {"status": "ok"}
        except Exception as e:
            game_logger.log_error("reset_quest", e)
            return {"error": str(e)}

    # ================================================================
    #  记忆系统
    # ================================================================

    def get_npc_memories(self, npc_id: str) -> Dict[str, Any]:
        """获取 NPC 的记忆。

        返回 NPC 的三层记忆快照：工作记忆、情景记忆、语义记忆。

        :param npc_id: NPC 标识符
        :return: 记忆快照字典，包含 ``npc_id``、``npc_name``、
            ``working_memory``、``episodic``、``semantic``
        """
        try:
            agent = self._find_agent(npc_id)
            if agent is None:
                return {"error": f"找不到 NPC: {npc_id}"}

            mem = agent.memory
            recent_episodes = mem.episodic.get_recent_episodes(5)

            return {
                "npc_id": agent.npc_id,
                "npc_name": agent.name,
                "working_memory": {
                    "mood": mem.working.npc_mood.content,
                    "goal": mem.working.active_goal.content,
                    "recent_conversation": mem.working.get_recent_conversation(5),
                },
                "episodic": {
                    "count": len(mem.episodic),
                    "recent_episodes": [
                        {
                            "episode_id": ep.episode_id,
                            "task_instruction": ep.task_instruction,
                            "scene": ep.scene,
                            "success": ep.success,
                            "start_time": ep.start_time,
                            "end_time": ep.end_time,
                            "conversation_summary": ep.conversation_summary,
                            "steps": [
                                {
                                    "step": s.step,
                                    "player_action": s.player_action,
                                    "npc_response": s.npc_response,
                                    "player_intent": s.player_intent,
                                    "outcome": s.outcome,
                                }
                                for s in ep.steps
                            ],
                        }
                        for ep in recent_episodes
                    ],
                },
                "semantic": {
                    "reputation": asdict(mem.semantic.reputation),
                    "relationships": {
                        k: asdict(v)
                        for k, v in mem.semantic.relationships.items()
                    },
                    "world_events": mem.semantic.world_events[-10:],
                    "entity_count": len(mem.semantic.entities),
                    "entities": [
                        {
                            "name": e.canonical_name,
                            "type": e.entity_type,
                            "summary": e.summary,
                            "mentions": e.mention_count,
                        }
                        for e in mem.semantic.entities.values()
                    ],
                },
            }
        except Exception as e:
            game_logger.log_error(f"get_npc_memories({npc_id})", e)
            return {"error": str(e)}

    def clear_npc_memories(self, npc_id: str) -> Dict[str, Any]:
        """清除 NPC 记忆。

        删除该 NPC 的所有记忆文件并重新初始化记忆系统。

        :param npc_id: NPC 标识符
        :return: ``{"status": "ok"}`` 或 ``{"error": "..."}`
        """
        try:
            agent = self._find_agent(npc_id)
            if agent is None:
                return {"error": f"找不到 NPC: {npc_id}"}

            agent_name = agent.name
            # 删除记忆文件
            store_path = Path(self._scenario._store_dir)
            npc_memory_dir = store_path / agent_name
            if npc_memory_dir.exists():
                shutil.rmtree(npc_memory_dir)

            # 重新初始化记忆系统
            agent.memory = MemorySystem(
                config=MemoryConfig(store_dir=self._scenario._store_dir),
                npc_name=agent_name,
                npc_role=agent.profile["title"],
            )
            agent.total_interactions = 0
            agent.last_interaction_time = 0.0

            game_logger.log_memory(
                agent_name, "all",
                {"description": "记忆已清除并重置"},
            )
            return {"status": "ok", "npc_id": npc_id, "name": agent_name}
        except Exception as e:
            game_logger.log_error(f"clear_npc_memories({npc_id})", e)
            return {"error": str(e)}

    # ================================================================
    #  存档系统
    # ================================================================

    def save_game(self, name: str = "") -> Dict[str, Any]:
        """创建存档。

        :param name: 存档名称。为空时自动生成。
        :return: 存档元信息字典，包含 ``id``、``name``、``created_at``、
            ``message_count``、``npc_count``、``quest_progress``
        """
        try:
            meta = self._scenario.create_save(name)
            game_logger.log_save("save", meta.get("name", name), True)
            return meta
        except Exception as e:
            game_logger.log_save("save", name, False)
            game_logger.log_error("save_game", e)
            return {"error": str(e)}

    def load_game(self, save_id: str) -> Dict[str, Any]:
        """加载存档。

        :param save_id: 存档 ID
        :return: ``{"status": "ok", "save_id": "..."}`` 或 ``{"error": "..."}`
        """
        try:
            result = self._scenario.load_save(save_id)
            if "error" in result:
                game_logger.log_save("load", save_id, False)
                return result
            game_logger.log_save("load", save_id, True)
            return result
        except Exception as e:
            game_logger.log_save("load", save_id, False)
            game_logger.log_error("load_game", e)
            return {"error": str(e)}

    def list_saves(self) -> List[Dict[str, Any]]:
        """列出所有存档。

        :return: 存档列表，按创建时间倒序排列。每项包含 ``save_id``、
            ``name``、``created_at``、``message_count``、``npc_count``、
            ``quest_progress``
        """
        try:
            return self._scenario.list_saves()
        except Exception as e:
            game_logger.log_error("list_saves", e)
            return []

    def delete_save(self, save_id: str) -> Dict[str, Any]:
        """删除存档。

        :param save_id: 存档 ID
        :return: ``{"status": "ok"}`` 或 ``{"error": "..."}`
        """
        try:
            result = self._scenario.delete_save(save_id)
            if "error" in result:
                return result
            game_logger.log_save("delete", save_id, True)
            return result
        except Exception as e:
            game_logger.log_error("delete_save", e)
            return {"error": str(e)}

    def new_game(self) -> Dict[str, Any]:
        """新建游戏。

        清除所有记忆和对话历史，重置任务进度。

        :return: ``{"status": "ok"}`
        """
        try:
            result = self._scenario.new_game()
            game_logger.log_save("new_game", "新建游戏", True)
            return result
        except Exception as e:
            game_logger.log_error("new_game", e)
            return {"error": str(e)}

    # ================================================================
    #  调试 & 监控
    # ================================================================

    def get_logs(self, count: int = 50,
                 event_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """获取最近的游戏日志。

        :param count: 返回的最大条数（默认 50）
        :param event_type: 按事件类型过滤，可选值:
            ``dialogue`` / ``quest`` / ``memory`` / ``gossip`` /
            ``save`` / ``error`` / ``npc_state``。
            为 ``None`` 时返回所有类型。
        :return: 日志条目列表，按时间倒序（最新在前）
        """
        try:
            return game_logger.get_recent_logs(count=count, event_type=event_type)
        except Exception as e:
            game_logger.log_error("get_logs", e)
            return []

    def get_stats(self) -> Dict[str, Any]:
        """获取日志统计。

        :return: 统计字典，包含 ``total_events``、``buffer_size``、
            ``buffered_events``、``events_by_type``、
            ``latest_timestamp``、``latest_event_type``
        """
        try:
            return game_logger.get_stats()
        except Exception as e:
            game_logger.log_error("get_stats", e)
            return {"error": str(e)}

    def export_report(self, filepath: str) -> Dict[str, Any]:
        """导出 Markdown 格式的调试报告。

        报告包含以下章节:
            1. 游戏会话摘要
            2. NPC 状态表
            3. 任务进度
            4. 最近对话日志
            5. 事件统计
            6. 记忆快照

        :param filepath: 报告文件保存路径（如 ``"./report.md"``）
        :return: ``{"status": "ok", "filepath": "...", "size": N}`` 或
            ``{"error": "..."}`
        """
        try:
            report = self._build_report()
            report_path = Path(filepath)
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(report, encoding="utf-8")
            return {
                "status": "ok",
                "filepath": str(report_path),
                "size": len(report),
            }
        except Exception as e:
            game_logger.log_error("export_report", e)
            return {"error": str(e)}

    # ================================================================
    #  事件钩子
    # ================================================================

    def on(self, event_name: str, callback: Callable) -> None:
        """注册事件回调。

        :param event_name: 事件名称，建议使用 :class:`GameEvent` 常量
        :param callback: 回调函数，接收单个参数（事件数据字典）

        示例::

            def on_save(data):
                print(f"存档完成: {data}")

            sdk.on(GameEvent.ON_SAVE, on_save)
        """
        self.hooks.register(event_name, callback)

    def off(self, event_name: str, callback: Optional[Callable] = None) -> int:
        """移除事件回调。

        :param event_name: 事件名称
        :param callback: 要移除的回调。为 ``None`` 时移除该事件的全部回调。
        :return: 实际移除的回调数量
        """
        return self.hooks.unregister(event_name, callback)

    # ================================================================
    #  配置
    # ================================================================

    def reload_config(self) -> Dict[str, Any]:
        """重新加载配置（提示词、RAG 等）。

        从磁盘重新读取 YAML 配置文件，编辑配置后调用此方法立即生效。

        :return: ``{"status": "ok"}`` 或 ``{"error": "..."}`
        """
        try:
            prompt_manager.reload()
            return {"status": "ok", "message": "配置已重新加载"}
        except Exception as e:
            game_logger.log_error("reload_config", e)
            return {"error": str(e)}

    def get_config_info(self) -> Dict[str, Any]:
        """获取当前配置信息。

        :return: 配置信息字典，包含 ``mode``、``sharing_mode``、``use_llm``、
            ``store_dir``、``npc_count``、``dialogue_rules_count`` 等
        """
        try:
            rules = prompt_manager.get_dialogue_rules()
            return {
                "mode": self._scenario.current_mode,
                "sharing_mode": self._scenario.sharing_mode,
                "use_llm": self._scenario._use_llm,
                "store_dir": self._scenario._store_dir,
                "npc_count": len(self._scenario.manager.get_all_agents()),
                "dialogue_rules_count": len(rules),
                "supported_events": sorted(SUPPORTED_EVENTS),
            }
        except Exception as e:
            game_logger.log_error("get_config_info", e)
            return {"error": str(e)}

    # ================================================================
    #  模式切换
    # ================================================================

    def set_mode(self, mode: str) -> Dict[str, Any]:
        """切换模式：brainary / baseline。

        - ``brainary``: NPC 拥有三层记忆系统，能记住玩家交互
        - ``baseline``: NPC 无记忆，使用固定对话

        :param mode: 模式名称
        :return: ``{"status": "ok", "mode": "..."}`` 或 ``{"error": "..."}`
        """
        if mode not in ("brainary", "baseline"):
            return {
                "error": f"不支持的模式 '{mode}'，可选: brainary / baseline"
            }
        self._scenario.switch_mode(mode)
        return {"status": "ok", "mode": mode}

    def set_sharing_mode(self, mode: str) -> Dict[str, Any]:
        """切换信息共享模式：abstract / realistic。

        - ``abstract``: 抽象传播，NPC 间即时共享信息
        - ``realistic``: 真实传播，基于位置、距离、时间的延迟传播

        :param mode: 模式名称
        :return: ``{"status": "ok", "sharing_mode": "..."}`` 或
            ``{"error": "..."}`
        """
        if mode not in ("abstract", "realistic"):
            return {
                "error": f"不支持的模式 '{mode}'，可选: abstract / realistic"
            }
        self._scenario.switch_sharing_mode(mode)
        return {"status": "ok", "sharing_mode": mode}

    # ================================================================
    #  村庄状态
    # ================================================================

    def get_village_status(self) -> Dict[str, Any]:
        """获取村庄整体状态。

        :return: 村庄状态字典，包含 ``mode``、``sharing_mode``、
            ``npc_count``、``message_count``、``npcs``（各 NPC 状态）
        """
        try:
            status = self._scenario.manager.get_village_status()
            return {
                "mode": self._scenario.current_mode,
                "sharing_mode": self._scenario.sharing_mode,
                "npc_count": len(status),
                "message_count": len(self._scenario.manager.get_message_log()),
                "pending_gossip": len(self._scenario.manager.get_pending_gossip()),
                "npcs": status,
            }
        except Exception as e:
            game_logger.log_error("get_village_status", e)
            return {"error": str(e)}

    # ================================================================
    #  内部方法
    # ================================================================

    def _find_agent(self, npc_id: str):
        """按 ID 或名称查找 NPC Agent。"""
        for agent in self._scenario.manager.get_all_agents():
            if agent.npc_id == npc_id or agent.name == npc_id:
                return agent
        return None

    def _install_logger_hook(self) -> None:
        """安装 game_logger 事件转发钩子。

        将 game_logger 的日志事件自动转发到 :class:`EventHook`，
        使开发者注册的回调能在任何日志事件发生时被触发。

        支持多 SDK 实例：所有实例的 hooks 都会被触发，不会因创建新实例
        而丢失旧实例的回调。
        """
        if not hasattr(game_logger, "_brainary_sdk_instances"):
            # 首次安装：monkey-patch _add_log
            original_add_log = game_logger._add_log
            game_logger._brainary_sdk_instances = []
            game_logger._brainary_sdk_original_add_log = original_add_log  # 保存原始方法供卸载时恢复

            def _patched_add_log(event_type, summary, details):
                # 调用原始方法写入日志
                entry = original_add_log(event_type, summary, details)
                # 转发到所有已注册的 SDK 实例的事件钩子
                for sdk in game_logger._brainary_sdk_instances:
                    try:
                        sdk._forward_log_to_hooks(event_type, entry)
                    except Exception:
                        pass
                return entry

            game_logger._add_log = _patched_add_log

        # 注册当前实例（去重）
        if self not in game_logger._brainary_sdk_instances:
            game_logger._brainary_sdk_instances.append(self)

    def _forward_log_to_hooks(self, event_type, entry: Dict[str, Any]) -> None:
        """将 game_logger 日志事件转发到对应的 EventHook 事件。

        :param event_type: EventType 枚举值
        :param entry: game_logger 日志条目字典
        """
        # SAVE 事件需区分 save / load
        if event_type == EventType.SAVE:
            action = entry.get("details", {}).get("action", "")
            if action == "load":
                self.hooks.trigger("on_load", entry)
            else:
                self.hooks.trigger("on_save", entry)
            return

        hook_name = _LOG_TO_HOOK.get(event_type)
        if hook_name:
            self.hooks.trigger(hook_name, entry)

    def uninstall_logger_hook(self) -> None:
        """卸载 game_logger 事件转发钩子。

        将当前 SDK 实例从 ``game_logger._brainary_sdk_instances`` 列表中移除，
        使其不再接收后续日志事件转发。

        如果所有 SDK 实例都已卸载，自动恢复 ``game_logger._add_log`` 原始方法，
        确保不留 monkey-patch 残留。

        幂等操作：重复调用安全，不会报错。
        """
        instances = getattr(game_logger, "_brainary_sdk_instances", None)
        if instances is None:
            return  # 从未安装过，安全跳过

        # 从实例列表中移除自身
        try:
            instances.remove(self)
        except ValueError:
            pass  # 不在列表中，安全跳过

        # 如果所有实例都已卸载，恢复原始 _add_log
        if not instances:
            original = getattr(game_logger, "_brainary_sdk_original_add_log", None)
            if original is not None:
                game_logger._add_log = original
                del game_logger._brainary_sdk_original_add_log
            del game_logger._brainary_sdk_instances

    def _build_report(self) -> str:
        """构建 Markdown 格式的调试报告内容。"""
        lines: List[str] = []
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # ── 标题 ──
        lines.append("# BrainaryMAS 游戏调试报告")
        lines.append("")
        lines.append(f"> 生成时间: {now}")
        lines.append("")
        lines.append("---")
        lines.append("")

        # ── 1. 会话摘要 ──
        lines.append("## 1. 会话摘要")
        lines.append("")
        mode_label = "Brainary（记忆模式）" if self._scenario.current_mode == "brainary" else "Baseline（无记忆）"
        sharing_label = "真实传播" if self._scenario.sharing_mode == "realistic" else "抽象传播"
        llm_label = "是" if self._scenario._use_llm else "否"
        npc_count = len(self._scenario.manager.get_all_agents())
        total_interactions = sum(
            a.total_interactions for a in self._scenario.manager.get_all_agents()
        )
        total_messages = sum(
            len(msgs) for msgs in self._scenario._chat_history.values()
        )

        lines.append("| 项目 | 值 |")
        lines.append("|------|-----|")
        lines.append(f"| 当前模式 | {mode_label} |")
        lines.append(f"| 信息共享 | {sharing_label} |")
        lines.append(f"| LLM 启用 | {llm_label} |")
        lines.append(f"| 存储目录 | `{self._scenario._store_dir or '(默认)'}` |")
        lines.append(f"| NPC 数量 | {npc_count} |")
        lines.append(f"| 总交互次数 | {total_interactions} |")
        lines.append(f"| 对话消息总数 | {total_messages} |")
        lines.append("")

        # ── 2. NPC 状态表 ──
        lines.append("---")
        lines.append("")
        lines.append("## 2. NPC 状态")
        lines.append("")
        village_status = self._scenario.manager.get_village_status()
        if village_status:
            lines.append("| NPC | 角色 | 情绪 | 信任度 | 友善度 | 交互次数 | 情景记忆 |")
            lines.append("|-----|------|------|--------|--------|----------|----------|")
            for npc_id, info in village_status.items():
                lines.append(
                    f"| {info['name']} | {info['title']} | {info['mood']} | "
                    f"{info['reputation_trust']} | {info['reputation_kindness']} | "
                    f"{info['total_interactions']} | {info['episodic_count']} |"
                )
        else:
            lines.append("*暂无 NPC*")
        lines.append("")

        # ── 3. 任务进度 ──
        lines.append("---")
        lines.append("")
        lines.append("## 3. 任务进度")
        lines.append("")
        quest_details = self._scenario.quest.get_quest_details()
        if quest_details:
            for quest in quest_details:
                status_label = "已完成" if quest["completed"] else "进行中"
                lines.append(
                    f"### {quest['title']} — {status_label} "
                    f"({quest['current_index']}/{quest['total_steps']})"
                )
                lines.append("")
                for step in quest["steps"]:
                    icon = {"completed": "[x]", "active": "[>]", "locked": "[ ]"}
                    mark = icon.get(step["status"], "[ ]")
                    lines.append(f"- {mark} **{step['title']}** — {step['instruction']}")
                    if step["status"] == "active":
                        lines.append(f"  - 提示: {step['next_hint']}")
                lines.append("")
        else:
            lines.append("*暂无任务*")
            lines.append("")

        # ── 4. 最近对话日志 ──
        lines.append("---")
        lines.append("")
        lines.append("## 4. 最近对话日志")
        lines.append("")
        dialogue_logs = game_logger.get_recent_logs(count=20, event_type="dialogue")
        if dialogue_logs:
            for log in dialogue_logs:
                details = log.get("details", {})
                ts = log.get("timestamp_str", "")
                lines.append(f"**[{ts}] {details.get('npc_name', '?')}**")
                lines.append(f"- 玩家: {details.get('player_input', '')}")
                lines.append(f"- 回复: {details.get('npc_reply', '')}")
                mood = details.get("mood", "")
                if mood:
                    lines.append(f"- 情绪: {mood}")
                lines.append("")
        else:
            lines.append("*暂无对话日志*")
            lines.append("")

        # ── 5. 事件统计 ──
        lines.append("---")
        lines.append("")
        lines.append("## 5. 事件统计")
        lines.append("")
        stats = game_logger.get_stats()
        lines.append(f"- 总事件数: {stats.get('total_events', 0)}")
        lines.append(f"- 缓冲区: {stats.get('buffered_events', 0)}/{stats.get('buffer_size', 0)}")
        lines.append("")
        events_by_type = stats.get("events_by_type", {})
        if events_by_type:
            type_labels = {
                "dialogue": "对话", "quest": "任务", "memory": "记忆",
                "gossip": "八卦", "save": "存档", "error": "错误",
                "npc_state": "NPC状态",
            }
            lines.append("| 事件类型 | 数量 |")
            lines.append("|----------|------|")
            for etype, count in sorted(events_by_type.items()):
                label = type_labels.get(etype, etype)
                lines.append(f"| {label} | {count} |")
        lines.append("")

        # ── 6. 记忆快照 ──
        lines.append("---")
        lines.append("")
        lines.append("## 6. 记忆快照")
        lines.append("")
        for agent in self._scenario.manager.get_all_agents():
            mem = agent.memory
            lines.append(f"### {agent.name}（{agent.profile['title']}）")
            lines.append("")
            lines.append(f"- 情景记忆: {len(mem.episodic)} 条")
            lines.append(
                f"- 信任度: {round(mem.semantic.reputation.trust_level, 2)} | "
                f"友善度: {round(mem.semantic.reputation.kindness_score, 2)}"
            )
            lines.append(f"- 实体数量: {len(mem.semantic.entities)}")
            lines.append(f"- 世界事件: {len(mem.semantic.world_events)} 条")
            lines.append(f"- 当前情绪: {mem.working.npc_mood.content}")

            # 最近情景记忆
            recent_eps = mem.episodic.get_recent_episodes(3)
            if recent_eps:
                lines.append("")
                lines.append("**最近情景记忆:**")
                for i, ep in enumerate(recent_eps, 1):
                    success_label = "成功" if ep.success else "失败"
                    lines.append(
                        f"{i}. [{success_label}] {ep.task_instruction or '(无任务描述)'}"
                    )
            lines.append("")

        lines.append("---")
        lines.append("")
        lines.append("*报告由 BrainarySDK 自动生成*")
        lines.append("")

        return "\n".join(lines)

    def __repr__(self) -> str:
        return (
            f"<BrainarySDK mode={self._scenario.current_mode} "
            f"sharing={self._scenario.sharing_mode} "
            f"npcs={len(self._scenario.manager.get_all_agents())}>"
        )


__all__ = ["BrainarySDK", "GameEvent"]
