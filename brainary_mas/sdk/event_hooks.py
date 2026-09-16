"""
event_hooks.py — 游戏事件钩子系统

允许开发者注册回调函数，在特定游戏事件发生时自动触发。
线程安全，支持多个回调注册到同一事件。

支持的事件:
    - on_dialogue_start    对话开始时触发
    - on_dialogue_end      对话结束时触发（包含回复内容）
    - on_quest_progress    任务进度变化时触发
    - on_npc_state_change  NPC 状态（情绪/信任度/交互次数）变化时触发
    - on_gossip_spread     八卦/消息在 NPC 间传播时触发
    - on_memory_update     NPC 记忆更新时触发
    - on_error             发生错误时触发
    - on_save              创建存档时触发
    - on_load              加载存档时触发

用法::

    from brainary_mas.sdk.event_hooks import EventHook

    hooks = EventHook()

    def on_dialogue_end(data):
        details = data.get("details", {})
        print(f"对话结束: {details.get('npc_name')} -> {details.get('npc_reply')}")

    hooks.register("on_dialogue_end", on_dialogue_end)
    hooks.trigger("on_dialogue_end", {"details": {"npc_name": "铁手", "npc_reply": "你好"}})

    # 移除单个回调
    hooks.unregister("on_dialogue_end", on_dialogue_end)
    # 或移除该事件的所有回调
    hooks.unregister("on_dialogue_end")
"""
from __future__ import annotations

import sys
import threading
from typing import Any, Callable, Dict, List, Optional


# ── 支持的事件名称 ──────────────────────────────────────────────────────
SUPPORTED_EVENTS = frozenset({
    "on_dialogue_start",
    "on_dialogue_end",
    "on_quest_progress",
    "on_npc_state_change",
    "on_gossip_spread",
    "on_memory_update",
    "on_error",
    "on_save",
    "on_load",
})

# 每个事件的中文描述
EVENT_DESCRIPTIONS: Dict[str, str] = {
    "on_dialogue_start":   "对话开始时触发，数据包含 npc_id 和 message",
    "on_dialogue_end":     "对话结束时触发，数据包含 npc_name、player_input、npc_reply、mood",
    "on_quest_progress":   "任务进度变化时触发，数据包含 step_id、step_title、npc_name、progressed",
    "on_npc_state_change": "NPC 状态变化时触发，数据包含 npc_name、mood、trust、interactions",
    "on_gossip_spread":    "八卦传播时触发，数据包含 sender、receivers、topic",
    "on_memory_update":    "NPC 记忆更新时触发，数据包含 npc_name、memory_type 及更新详情",
    "on_error":            "发生错误时触发，数据包含 context、error_type、error_message",
    "on_save":             "创建存档时触发，数据包含 action、save_name、success",
    "on_load":             "加载存档时触发，数据包含 action、save_name、success",
}

# 回调函数类型
EventCallback = Callable[[Dict[str, Any]], None]


class EventHook:
    """游戏事件钩子管理器。

    线程安全的事件回调系统，允许开发者注册自定义回调函数，
    在游戏事件发生时被自动调用。

    特性:
        - 线程安全（使用 ``threading.RLock``）
        - 支持同一事件注册多个回调，按注册顺序依次调用
        - 单个回调异常不会中断其他回调的执行
        - 支持注册时去重（同一回调不会重复注册到同一事件）

    :param enabled: 是否启用事件触发。为 ``False`` 时 ``trigger`` 不执行任何回调。
    """

    def __init__(self, enabled: bool = True) -> None:
        self._lock = threading.RLock()
        self._enabled = enabled
        self._callbacks: Dict[str, List[EventCallback]] = {
            event: [] for event in SUPPORTED_EVENTS
        }

    # ── 注册 / 移除 ────────────────────────────────────────────────────

    def register(self, event_name: str, callback: EventCallback) -> None:
        """注册事件回调。

        同一回调不会重复注册到同一事件（去重）。

        :param event_name: 事件名称，必须为 :data:`SUPPORTED_EVENTS` 之一
        :param callback: 回调函数，接收单个参数（事件数据字典）
        :raises ValueError: 事件名称不支持时
        :raises TypeError: callback 不可调用时
        """
        if event_name not in SUPPORTED_EVENTS:
            raise ValueError(
                f"不支持的事件 '{event_name}'。"
                f"支持的事件: {sorted(SUPPORTED_EVENTS)}"
            )
        if not callable(callback):
            raise TypeError("callback 必须是可调用对象 (callable)")

        with self._lock:
            if callback not in self._callbacks[event_name]:
                self._callbacks[event_name].append(callback)

    def unregister(self, event_name: str,
                   callback: Optional[EventCallback] = None) -> int:
        """移除事件回调。

        :param event_name: 事件名称
        :param callback: 要移除的回调函数。
            为 ``None`` 时移除该事件的全部回调。
        :return: 实际移除的回调数量
        """
        if event_name not in SUPPORTED_EVENTS:
            return 0

        with self._lock:
            if callback is None:
                count = len(self._callbacks[event_name])
                self._callbacks[event_name] = []
                return count
            try:
                self._callbacks[event_name].remove(callback)
                return 1
            except ValueError:
                return 0

    # ── 触发 ───────────────────────────────────────────────────────────

    def trigger(self, event_name: str,
                data: Optional[Dict[str, Any]] = None) -> None:
        """触发事件，依次调用所有已注册的回调。

        回调异常不会中断其他回调的执行，异常信息会打印到标准错误。

        :param event_name: 事件名称
        :param data: 传递给回调的事件数据字典。为 ``None`` 时使用空字典。
        """
        if not self._enabled:
            return
        if event_name not in SUPPORTED_EVENTS:
            return

        # 在锁内复制回调列表，避免回调中再次注册/移除导致迭代问题
        with self._lock:
            callbacks = list(self._callbacks[event_name])

        event_data = data if data is not None else {}
        for cb in callbacks:
            try:
                cb(event_data)
            except Exception as e:
                print(
                    f"[EventHook] 回调异常 ({event_name}): "
                    f"{type(e).__name__}: {e}",
                    file=sys.stderr,
                )

    # ── 查询 ───────────────────────────────────────────────────────────

    def list_events(self) -> Dict[str, str]:
        """返回所有支持的事件名称及其描述。"""
        return dict(EVENT_DESCRIPTIONS)

    def callback_count(self, event_name: str) -> int:
        """返回指定事件已注册的回调数量。"""
        if event_name not in SUPPORTED_EVENTS:
            return 0
        with self._lock:
            return len(self._callbacks[event_name])

    def total_callbacks(self) -> int:
        """返回所有事件已注册的回调总数。"""
        with self._lock:
            return sum(len(cbs) for cbs in self._callbacks.values())

    # ── 控制 ───────────────────────────────────────────────────────────

    def enable(self) -> None:
        """启用事件触发。"""
        with self._lock:
            self._enabled = True

    def disable(self) -> None:
        """禁用事件触发（trigger 调用将不执行任何回调）。"""
        with self._lock:
            self._enabled = False

    @property
    def enabled(self) -> bool:
        """返回是否启用事件触发。"""
        return self._enabled

    def clear(self) -> None:
        """清空所有事件的所有回调。"""
        with self._lock:
            for event in SUPPORTED_EVENTS:
                self._callbacks[event] = []

    def __repr__(self) -> str:
        with self._lock:
            total = sum(len(cbs) for cbs in self._callbacks.values())
        return f"<EventHook enabled={self._enabled} callbacks={total}>"


__all__ = ["EventHook", "SUPPORTED_EVENTS", "EVENT_DESCRIPTIONS"]
