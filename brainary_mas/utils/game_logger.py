"""
game_logger.py - BrainaryMAS 游戏事件日志系统

提供统一的游戏事件记录入口，覆盖对话、任务、记忆、八卦传播、存档、
NPC 状态变更和错误等事件类型。

特性：
  - 彩色终端输出（ANSI 颜色），按事件类型着色，对齐排版
  - 环形缓冲区（默认保留最近 500 条），供 API 实时查询
  - 线程安全（threading.RLock），支持多线程并发写入
  - 统计接口，按事件类型汇总
  - 模块级单例 ``game_logger``，可在任意位置导入

用法::

    from brainary_mas.utils.game_logger import game_logger

    game_logger.log_dialogue("铁手", "你好", "你好，来铁匠铺有事？",
                              mood="平静", intent="greeting")
    game_logger.log_quest("ask_blacksmith", "确认需求", "铁手", progressed=True)

    recent = game_logger.get_recent_logs(count=20, event_type="dialogue")
    stats = game_logger.get_stats()
"""
from __future__ import annotations

import os
import sys
import threading
import time
from collections import deque
from datetime import datetime
from enum import Enum
from typing import Any, Deque, Dict, List, Optional, Sequence, Union


# ── ANSI 颜色码 ─────────────────────────────────────────────────────────
# 标准前景色，兼容主流终端
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"

COLOR_CYAN = "\033[36m"
COLOR_YELLOW = "\033[33m"
COLOR_GREEN = "\033[32m"
COLOR_MAGENTA = "\033[35m"
COLOR_BLUE = "\033[34m"
COLOR_RED = "\033[31m"
COLOR_WHITE = "\033[37m"
COLOR_GRAY = "\033[90m"


class EventType(str, Enum):
    """游戏事件类型 —— 字符串枚举，可直接作为字典 key 比较。"""

    DIALOGUE = "dialogue"
    QUEST = "quest"
    MEMORY = "memory"
    GOSSIP = "gossip"
    SAVE = "save"
    ERROR = "error"
    NPC_STATE = "npc_state"


# 每种事件对应的终端颜色与中文标签
_EVENT_STYLE: Dict[EventType, Dict[str, str]] = {
    EventType.DIALOGUE:  {"color": COLOR_CYAN,    "label": "对话",   "tag": "DIALOGUE "},
    EventType.QUEST:     {"color": COLOR_YELLOW,  "label": "任务",   "tag": "QUEST    "},
    EventType.MEMORY:    {"color": COLOR_GREEN,   "label": "记忆",   "tag": "MEMORY   "},
    EventType.GOSSIP:    {"color": COLOR_MAGENTA, "label": "八卦",   "tag": "GOSSIP   "},
    EventType.SAVE:      {"color": COLOR_BLUE,    "label": "存档",   "tag": "SAVE     "},
    EventType.ERROR:     {"color": COLOR_RED,     "label": "错误",   "tag": "ERROR    "},
    EventType.NPC_STATE: {"color": COLOR_WHITE,   "label": "NPC",    "tag": "NPC_STATE"},
}


# 标签固定宽度，保证终端对齐
_TAG_WIDTH = len("NPC_STATE")


def _supports_color() -> bool:
    """检测当前环境是否支持 ANSI 颜色输出。

    遵循 isatty + NO_COLOR/DUMMY_TERM 约定：
      - 环境变量 ``NO_COLOR`` 存在时禁用颜色（业界标准）
      - 环境变量 ``FORCE_COLOR`` 存在时强制启用
      - 输出非 TTY（重定向到文件）时禁用
    """
    if os.environ.get("FORCE_COLOR"):
        return True
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM", "").lower() in ("dumb", "unknown"):
        return False
    try:
        return sys.stdout.isatty()
    except Exception:
        return False


def _truncate(text: Any, limit: int = 80) -> str:
    """将任意值转为字符串并截断到指定长度，超出部分用省略号替代。"""
    s = str(text)
    if len(s) <= limit:
        return s
    return s[: limit - 3].rstrip() + "..."


def _format_timestamp(ts: Optional[float] = None) -> str:
    """将 Unix 时间戳格式化为 ``YYYY-MM-DD HH:MM:SS.mmm`` 字符串。"""
    t = ts if ts is not None else time.time()
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S.") + \
        f"{int((t % 1) * 1000):03d}"


class GameLogger:
    """游戏事件日志记录器。

    线程安全，内部使用 :class:`collections.deque` 实现固定容量的环形缓冲区。
    所有 ``log_*`` 方法都会同时向终端输出彩色日志，并把结构化条目存入缓冲区。

    :param buffer_size: 环形缓冲区容量，超出后自动丢弃最旧条目
    :param use_color: 是否启用终端彩色输出。``None`` 表示自动检测。
    :param verbose_details: 为 ``True`` 时在终端额外打印详情行
    """

    def __init__(
        self,
        buffer_size: int = 500,
        use_color: Optional[bool] = None,
        verbose_details: bool = False,
    ) -> None:
        if buffer_size < 1:
            raise ValueError("buffer_size 必须 >= 1")
        self._buffer: Deque[Dict[str, Any]] = deque(maxlen=buffer_size)
        self._buffer_size = buffer_size
        self._lock = threading.RLock()
        self._use_color = use_color if use_color is not None else _supports_color()
        self._verbose_details = verbose_details

        # 统计计数器（仅当前缓冲区生命周期内的累计）
        self._total_events: int = 0
        self._events_by_type: Dict[str, int] = {e.value: 0 for e in EventType}

    # ── 内部核心 ─────────────────────────────────────────────────────────

    def _add_log(
        self,
        event_type: EventType,
        summary: str,
        details: Dict[str, Any],
    ) -> Dict[str, Any]:
        """将一条日志写入缓冲区并输出到终端。

        :param event_type: 事件类型枚举
        :param summary: 人类可读的一行摘要
        :param details: 结构化详情，原样存入条目供 API 查询
        :return: 刚写入的日志条目字典（深拷贝，调用方可安全持有）
        """
        timestamp = time.time()
        entry: Dict[str, Any] = {
            "timestamp": timestamp,
            "timestamp_str": _format_timestamp(timestamp),
            "event_type": event_type.value,
            "summary": summary,
            "details": dict(details),
        }

        with self._lock:
            self._buffer.append(entry)
            self._total_events += 1
            self._events_by_type[event_type.value] = \
                self._events_by_type.get(event_type.value, 0) + 1

        # 终端输出在锁外执行，避免 print 阻塞拖慢并发写入
        self._emit(entry, event_type)
        return dict(entry)

    def _emit(self, entry: Dict[str, Any], event_type: EventType) -> None:
        """格式化并打印一条彩色日志到标准输出。"""
        style = _EVENT_STYLE.get(event_type, {"color": "", "label": "?", "tag": event_type.value.upper()})
        color = style["color"] if self._use_color else ""
        tag = style["tag"].ljust(_TAG_WIDTH)
        reset = RESET if self._use_color else ""
        dim = DIM if self._use_color else ""
        bold = BOLD if self._use_color else ""

        ts_short = entry["timestamp_str"].split(" ", 1)[-1]  # 仅时间部分

        # 主行: [时间] [TAG ] 摘要
        print(
            f"{dim}[{ts_short}]{reset} {color}{bold}[{tag}]{reset} "
            f"{color}{entry['summary']}{reset}"
        )

        # 详情行（仅当开启 verbose 或事件类型为 ERROR 时打印）
        details = entry.get("details", {})
        if not details:
            return
        if not self._verbose_details and event_type != EventType.ERROR:
            return

        indent = " " * (len(ts_short) + 2 + _TAG_WIDTH + 3)
        for key, value in details.items():
            val_str = _truncate(value, 90)
            print(f"{indent}{dim}{key}:{reset} {val_str}")

    # ── 公开日志方法 ─────────────────────────────────────────────────────

    def log_dialogue(
        self,
        npc_name: str,
        player_input: str,
        npc_reply: str,
        mood: str = "",
        intent: str = "",
    ) -> Dict[str, Any]:
        """记录一次玩家与 NPC 的对话。

        :param npc_name: NPC 名称，如 ``"铁手"``
        :param player_input: 玩家输入文本
        :param npc_reply: NPC 回复文本
        :param mood: NPC 当前情绪，如 ``"平静"``（可选）
        :param intent: 识别出的意图标签，如 ``"greeting"``（可选）
        :return: 日志条目字典
        """
        summary = (
            f"{npc_name}: "
            f"「{_truncate(player_input, 40)}」 -> "
            f"「{_truncate(npc_reply, 50)}」"
        )
        details: Dict[str, Any] = {
            "npc_name": npc_name,
            "player_input": player_input,
            "npc_reply": npc_reply,
            "mood": mood,
            "intent": intent,
        }
        return self._add_log(EventType.DIALOGUE, summary, details)

    def log_quest(
        self,
        step_id: str,
        step_title: str,
        npc_name: str,
        progressed: bool,
    ) -> Dict[str, Any]:
        """记录任务进度变化。

        :param step_id: 任务步骤 ID，如 ``"ask_blacksmith"``
        :param step_title: 步骤标题，如 ``"确认需求"``
        :param npc_name: 关联 NPC 名称
        :param progressed: 本次是否推进了进度
        :return: 日志条目字典
        """
        action = "推进" if progressed else "触发"
        summary = f"任务{action} [{step_title}] (step={step_id}) @ {npc_name}"
        details: Dict[str, Any] = {
            "step_id": step_id,
            "step_title": step_title,
            "npc_name": npc_name,
            "progressed": progressed,
        }
        return self._add_log(EventType.QUEST, summary, details)

    def log_memory(
        self,
        npc_name: str,
        memory_type: str,
        details: Union[Dict[str, Any], str],
    ) -> Dict[str, Any]:
        """记录记忆系统更新（工作/情景/语义记忆）。

        :param npc_name: 记忆所属的 NPC 名称
        :param memory_type: 记忆类型，如 ``"episodic"``、``"semantic"``、``"working"``
        :param details: 更新详情。可为字典或字符串描述。
        :return: 日志条目字典
        """
        if isinstance(details, str):
            detail_dict: Dict[str, Any] = {"description": details}
        else:
            detail_dict = dict(details)
        summary = (
            f"{npc_name} 记忆更新 [{memory_type}]: "
            f"{_truncate(detail_dict.get('description', detail_dict), 50)}"
        )
        full_details: Dict[str, Any] = {
            "npc_name": npc_name,
            "memory_type": memory_type,
            **detail_dict,
        }
        return self._add_log(EventType.MEMORY, summary, full_details)

    def log_gossip(
        self,
        sender: str,
        receivers: Union[Sequence[str], str],
        topic: str,
    ) -> Dict[str, Any]:
        """记录八卦/消息在 NPC 之间的传播。

        :param sender: 发送方 NPC 名称
        :param receivers: 接收方 NPC 名称列表（或单个名称）
        :param topic: 八卦主题
        :return: 日志条目字典
        """
        if isinstance(receivers, str):
            recv_list = [receivers]
        else:
            recv_list = list(receivers)
        recv_str = ", ".join(recv_list) if recv_list else "(无接收者)"
        summary = f"{sender} -> [{recv_str}] 话题: {_truncate(topic, 40)}"
        details: Dict[str, Any] = {
            "sender": sender,
            "receivers": recv_list,
            "receiver_count": len(recv_list),
            "topic": topic,
        }
        return self._add_log(EventType.GOSSIP, summary, details)

    def log_save(
        self,
        action: str,
        save_name: str,
        success: bool,
    ) -> Dict[str, Any]:
        """记录存档/读档操作。

        :param action: 操作类型，如 ``"save"``、``"load"``、``"new_game"``、``"delete"``
        :param save_name: 存档名称
        :param success: 操作是否成功
        :return: 日志条目字典
        """
        status = "成功" if success else "失败"
        summary = f"存档操作 {action} {status}: {_truncate(save_name, 40)}"
        details: Dict[str, Any] = {
            "action": action,
            "save_name": save_name,
            "success": success,
        }
        return self._add_log(EventType.SAVE, summary, details)

    def log_error(self, context: str, error: Union[BaseException, str]) -> Dict[str, Any]:
        """记录错误事件。

        :param context: 错误发生的上下文描述
        :param error: 异常对象或错误描述字符串
        :return: 日志条目字典
        """
        if isinstance(error, BaseException):
            error_type = type(error).__name__
            error_msg = str(error)
        else:
            error_type = "Error"
            error_msg = str(error)
        summary = f"[{error_type}] {_truncate(context, 50)}: {_truncate(error_msg, 60)}"
        details: Dict[str, Any] = {
            "context": context,
            "error_type": error_type,
            "error_message": error_msg,
        }
        return self._add_log(EventType.ERROR, summary, details)

    def log_npc_state(
        self,
        npc_name: str,
        mood: str,
        trust: Union[float, int, str],
        interactions: int,
    ) -> Dict[str, Any]:
        """记录 NPC 状态变更（情绪/信任度/交互次数）。

        :param npc_name: NPC 名称
        :param mood: 当前情绪，如 ``"感激"``
        :param trust: 信任度数值或描述
        :param interactions: 累计交互次数
        :return: 日志条目字典
        """
        summary = (
            f"{npc_name} 状态: 情绪={mood} 信任={trust} 交互={interactions}"
        )
        details: Dict[str, Any] = {
            "npc_name": npc_name,
            "mood": mood,
            "trust": trust,
            "interactions": interactions,
        }
        return self._add_log(EventType.NPC_STATE, summary, details)

    # ── 查询接口 ─────────────────────────────────────────────────────────

    def get_recent_logs(
        self,
        count: int = 50,
        event_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """返回最近的日志条目列表。

        :param count: 返回的最大条数（默认 50）
        :param event_type: 按事件类型过滤，如 ``"dialogue"``。
            ``None`` 表示不过滤。大小写不敏感。
        :return: 日志条目列表，按时间**倒序**排列（最新在前）。
            每个条目为字典的深拷贝，调用方可安全修改。
        """
        if count < 1:
            return []
        with self._lock:
            entries = list(self._buffer)

        if event_type:
            target = event_type.lower().strip()
            entries = [e for e in entries if e["event_type"] == target]

        # 倒序（最新在前）并截断
        entries = entries[::-1][:count]
        # 返回深拷贝，避免外部意外修改内部数据
        return [
            {
                "timestamp": e["timestamp"],
                "timestamp_str": e["timestamp_str"],
                "event_type": e["event_type"],
                "summary": e["summary"],
                "details": dict(e["details"]),
            }
            for e in entries
        ]

    def get_stats(self) -> Dict[str, Any]:
        """返回日志统计摘要。

        :return: 包含以下字段的字典：

            - ``total_events``: 累计记录的事件总数（含已从缓冲区淘汰的）
            - ``buffer_size``: 当前缓冲区容量
            - ``buffered_events``: 当前缓冲区内的条目数
            - ``events_by_type``: 按事件类型分组的计数字典
            - ``latest_timestamp``: 最新一条日志的时间戳（无记录时为 ``None``）
            - ``latest_event_type``: 最新一条日志的事件类型（无记录时为 ``None``）
        """
        with self._lock:
            buffered = len(self._buffer)
            by_type = dict(self._events_by_type)
            total = self._total_events
            latest_ts: Optional[float] = None
            latest_type: Optional[str] = None
            if self._buffer:
                last = self._buffer[-1]
                latest_ts = last["timestamp"]
                latest_type = last["event_type"]
        return {
            "total_events": total,
            "buffer_size": self._buffer_size,
            "buffered_events": buffered,
            "events_by_type": by_type,
            "latest_timestamp": latest_ts,
            "latest_event_type": latest_type,
        }

    # ── 辅助方法 ─────────────────────────────────────────────────────────

    def clear(self) -> None:
        """清空缓冲区并重置统计计数器。"""
        with self._lock:
            self._buffer.clear()
            self._total_events = 0
            self._events_by_type = {e.value: 0 for e in EventType}

    def set_color(self, enabled: bool) -> None:
        """手动开启/关闭终端彩色输出。"""
        self._use_color = enabled

    def set_verbose_details(self, enabled: bool) -> None:
        """开启/关闭终端详情行输出。"""
        self._verbose_details = enabled

    def __len__(self) -> int:
        with self._lock:
            return len(self._buffer)

    def __repr__(self) -> str:
        with self._lock:
            buffered = len(self._buffer)
        return (
            f"<GameLogger buffered={buffered}/{self._buffer_size} "
            f"total={self._total_events} color={self._use_color}>"
        )


# ── 模块级单例 ───────────────────────────────────────────────────────────
# 全局唯一实例，可在项目任意位置导入使用
game_logger = GameLogger()


__all__ = ["GameLogger", "EventType", "game_logger"]
