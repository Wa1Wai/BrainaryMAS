"""
debug_dashboard.py — BrainaryMAS CLI 实时调试仪表盘
====================================================

终端实时监控 BrainaryMAS NPC 游戏系统的运行状态，覆盖 NPC 状态、任务进度、
事件日志、事件统计与村庄状态。

特性
----
- 纯 ANSI 转义码渲染，跨平台（Windows PowerShell / Unix 终端），不依赖 curses
- 每 N 秒自动刷新（默认 2 秒），可自定义
- 两种运行模式：
    * standalone（默认）：通过 HTTP 连接到运行中的 API 服务器
    * embedded：直接传入 ``GameScenario`` 实例，免去 HTTP 往返
- 交互式键盘控制（后台线程非阻塞读键）：
    q  退出        f  循环切换事件过滤
    r  强制刷新    c  清屏

用法
----
    # 连接到默认端口 8080
    python -m brainary_mas.cli.debug_dashboard

    # 自定义端口
    python -m brainary_mas.cli.debug_dashboard --port=8081

    # 仅查看对话事件
    python -m brainary_mas.cli.debug_dashboard --filter=dialogue

    # 1 秒刷新一次
    python -m brainary_mas.cli.debug_dashboard --interval=1

    # 嵌入式用法（在其它 Python 代码中）
    from brainary_mas.cli.debug_dashboard import DebugDashboard
    DebugDashboard(scenario=my_scenario).run()
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime
from queue import Queue
from typing import Any, Dict, List, Optional, Tuple

from brainary_mas.config.mood_constants import MOOD_CN

__all__ = ["DebugDashboard", "KeyboardListener", "main"]


# ── ANSI 颜色与控制码 ─────────────────────────────────────────────────
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
UNDERLINE = "\033[4m"

# 前景色
C_RED = "\033[31m"
C_GREEN = "\033[32m"
C_YELLOW = "\033[33m"
C_BLUE = "\033[34m"
C_MAGENTA = "\033[35m"
C_CYAN = "\033[36m"
C_WHITE = "\033[37m"
C_GRAY = "\033[90m"

# 控制码
CLEAR_SCREEN = "\033[2J"     # 清空整个屏幕
CLEAR_LINE = "\033[2K"       # 清空当前行
CURSOR_HOME = "\033[H"       # 光标移到左上角
ERASE_TO_END = "\033[0J"     # 清除光标到屏幕末尾
HIDE_CURSOR = "\033[?25l"
SHOW_CURSOR = "\033[?25h"

# 事件类型 → 颜色 / 中文标签（与 game_logger 保持一致）
EVENT_COLORS: Dict[str, str] = {
    "dialogue":  C_CYAN,
    "quest":     C_YELLOW,
    "memory":    C_GREEN,
    "gossip":    C_MAGENTA,
    "save":      C_BLUE,
    "error":     C_RED,
    "npc_state": C_WHITE,
}
EVENT_LABELS: Dict[str, str] = {
    "dialogue":  "对话",
    "quest":     "任务",
    "memory":    "记忆",
    "gossip":    "八卦",
    "save":      "存档",
    "error":     "错误",
    "npc_state": "NPC",
}

# 事件过滤器循环顺序（"all" 表示不过滤）
FILTER_CYCLE: List[str] = [
    "all", "dialogue", "quest", "memory", "gossip", "save", "error", "npc_state",
]

# 情绪英文 → 中文（统一引用 mood_constants，避免重复定义）

DEFAULT_PORT = 8080
DEFAULT_INTERVAL = 2.0
DEFAULT_TIMEOUT = 2.0          # HTTP 请求超时（秒）
EVENT_DISPLAY_COUNT = 15       # 事件日志区显示条数


# ── 工具函数 ─────────────────────────────────────────────────────────

def _display_width(s: Any) -> int:
    """计算字符串在终端中的显示宽度。

    CJK 全角/宽字符（East Asian Width 为 F 或 W）占 2 列，其余占 1 列。
    用于正确对齐包含中文的表格。
    """
    width = 0
    for ch in str(s):
        if unicodedata.east_asian_width(ch) in ("F", "W"):
            width += 2
        else:
            width += 1
    return width


def _pad_right(s: Any, width: int) -> str:
    """右侧填充空格，使显示宽度恰好为 width。"""
    s = str(s)
    diff = width - _display_width(s)
    if diff > 0:
        return s + " " * diff
    return s


def _truncate_display(s: Any, max_width: int) -> str:
    """按显示宽度截断字符串，超出部分以 '…' 替代。"""
    s = str(s)
    if max_width <= 0:
        return ""
    if _display_width(s) <= max_width:
        return s
    out = ""
    cur = 0
    for ch in s:
        w = 2 if unicodedata.east_asian_width(ch) in ("F", "W") else 1
        if cur + w > max_width - 1:  # 预留省略号宽度
            break
        out += ch
        cur += w
    return out + "…"


def _enable_windows_ansi() -> None:
    """在 Windows 上启用控制台 ANSI 转义码处理。

    Windows 10 1511+ 支持虚拟终端序列，但需显式开启
    ``ENABLE_VIRTUAL_TERMINAL_PROCESSING`` (0x0004)。失败时退化为 ``os.system('')``。
    """
    if os.name != "nt":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        ENABLE_VT = 0x0004
        for handle_id in (-11, -12):  # STD_OUTPUT_HANDLE / STD_ERROR_HANDLE
            handle = kernel32.GetStdHandle(handle_id)
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | ENABLE_VT)
    except Exception:
        try:
            os.system("")  # 部分终端的兼容触发
        except Exception:
            pass


# ── 非阻塞键盘监听 ───────────────────────────────────────────────────

class KeyboardListener:
    """后台线程非阻塞键盘监听器。

    将按键推入线程安全队列，主循环通过 :meth:`get_key` 消费。

    平台策略：
      - Windows：使用 ``msvcrt`` 轮询 ``kbhit``
      - Unix：使用 ``select`` 监听 ``stdin``（配合 termios 原始模式以支持单键）
    """

    def __init__(self) -> None:
        self._queue: "Queue[str]" = Queue()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._is_windows = os.name == "nt"
        self._old_termios: Any = None

    def start(self) -> None:
        """启动监听线程。"""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        if not self._is_windows:
            self._enable_raw_mode()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="kbd-listener")
        self._thread.start()

    def stop(self) -> None:
        """停止监听线程并恢复终端状态。"""
        self._stop.set()
        if not self._is_windows:
            self._restore_termios()
        if self._thread:
            self._thread.join(timeout=1.0)
        self._thread = None

    def get_key(self, timeout: float = 0.0) -> Optional[str]:
        """从队列取出一个按键；无按键时阻塞最多 timeout 秒后返回 None。"""
        try:
            return self._queue.get(timeout=timeout)
        except Exception:
            return None

    # -- Unix 终端原始模式 --
    def _enable_raw_mode(self) -> None:
        try:
            import termios
            import tty
            fd = sys.stdin.fileno()
            self._old_termios = termios.tcgetattr(fd)
            tty.setraw(fd)
        except Exception:
            self._old_termios = None

    def _restore_termios(self) -> None:
        try:
            if self._old_termios is not None:
                import termios
                fd = sys.stdin.fileno()
                termios.tcsetattr(fd, termios.TCSADRAIN, self._old_termios)
                self._old_termios = None
        except Exception:
            pass

    # -- 线程主循环 --
    def _loop(self) -> None:
        if self._is_windows:
            self._loop_windows()
        else:
            self._loop_unix()

    def _loop_windows(self) -> None:
        """Windows: msvcrt 轮询读键。"""
        import msvcrt
        while not self._stop.is_set():
            try:
                if msvcrt.kbhit():
                    ch = msvcrt.getch()
                    # 功能键/方向键前缀：先返回 0x00 或 0xE0，再返回扫描码
                    if ch in (b"\x00", b"\xe0"):
                        if msvcrt.kbhit():
                            msvcrt.getch()  # 丢弃扫描码
                        continue
                    key = ch.decode("ascii", errors="ignore")
                    if key:
                        self._queue.put(key)
                else:
                    self._stop.wait(0.03)
            except Exception:
                self._stop.wait(0.1)

    def _loop_unix(self) -> None:
        """Unix: select 监听 stdin（已置于 raw 模式）。"""
        import select
        while not self._stop.is_set():
            try:
                rlist, _, _ = select.select([sys.stdin], [], [], 0.2)
                if rlist:
                    ch = sys.stdin.read(1)
                    if not ch:
                        continue
                    if ch in ("\x03", "\x04"):  # Ctrl+C / Ctrl+D → 退出
                        self._queue.put("q")
                    else:
                        self._queue.put(ch)
            except Exception:
                self._stop.wait(0.1)


# ── 仪表盘主体 ───────────────────────────────────────────────────────

class DebugDashboard:
    """BrainaryMAS 实时调试仪表盘。

    :param port: standalone 模式下 API 服务器端口
    :param host: standalone 模式下 API 服务器主机
    :param interval: 刷新间隔（秒）
    :param event_filter: 事件过滤类型（"all" 或具体类型）
    :param scenario: embedded 模式下传入的 ``GameScenario`` 实例。
                     提供时进入 embedded 模式，跳过 HTTP。
    """

    def __init__(
        self,
        port: int = DEFAULT_PORT,
        host: str = "localhost",
        interval: float = DEFAULT_INTERVAL,
        event_filter: str = "all",
        scenario: Any = None,
    ) -> None:
        self._port = port
        self._host = host
        self._base_url = f"http://{host}:{port}"
        self._interval = max(0.2, float(interval))
        self._timeout = DEFAULT_TIMEOUT
        self._scenario = scenario
        self._embedded = scenario is not None

        # 当前事件过滤器（"all" = 不过滤）
        self._filter = (event_filter or "all").lower().strip()
        if self._filter not in FILTER_CYCLE:
            self._filter = "all"

        self._running = False
        self._width: int = 100
        self._last_refresh: Optional[str] = None
        self._connected = True
        self._last_error: Optional[str] = None

        # standalone 模式下的单帧 HTTP 缓存（每帧清空），避免重复请求同一端点
        self._cache: Dict[str, Tuple[Any, Optional[str]]] = {}

        # 底部瞬时提示（按键反馈）
        self._flash: Optional[str] = None
        self._flash_until: float = 0.0

        # 面板显示开关：默认仅显示 NPC 状态 + 任务进度，其余按需开启
        # 开发者可通过数字键 1-5 切换，a 全部开/关
        self._panels: Dict[str, bool] = {
            "npc":    True,   # [1] NPC 状态
            "quest":  True,   # [2] 任务进度
            "events": False,  # [3] 事件日志
            "stats":  False,  # [4] 事件统计
            "village": False, # [5] 村庄状态
        }

    # ── 数据获取：standalone (HTTP) / embedded (直接调用) ─────────────

    def _fetch_json(self, path: str) -> Tuple[Any, Optional[str]]:
        """standalone 模式：从 API 服务器获取 JSON。

        :return: ``(data, error)``；成功时 error 为 None。
        """
        # 单帧缓存：同一帧内相同路径只请求一次
        if path in self._cache:
            return self._cache[path]
        url = f"{self._base_url}{path}"
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                data = json.loads(raw)
                self._cache[path] = (data, None)
                return data, None
        except urllib.error.HTTPError as e:
            # 服务器在线但返回错误状态码（4xx/5xx）
            err = f"服务器错误 {e.code}: {e.reason}"
        except urllib.error.URLError as e:
            # 网络连接失败
            err = f"连接失败: {e.reason}"
        except json.JSONDecodeError as e:
            # 服务器返回非 JSON 内容
            err = f"响应解析失败: {e}"
        except Exception as e:  # noqa: BLE001
            err = f"请求异常: {e}"
        self._cache[path] = (None, err)
        return None, err

    def _get_npc_states(self) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """获取 NPC 状态列表（用于 NPC 表格）。

        同时融合 ``/api/status`` 与 ``/api/npcs`` 的信息：
        name / role / title / mood / trust / interactions。
        """
        if self._embedded:
            try:
                sc = self._scenario
                status = sc.manager.get_village_status()  # {npc_id: {...}}
                npcs = sc.get_npc_list()                  # [{id, name, title, ...}]
                id_to_basic = {n["id"]: n for n in npcs}
                rows: List[Dict[str, Any]] = []
                for npc_id, info in status.items():
                    basic = id_to_basic.get(npc_id, {})
                    rows.append({
                        "id": npc_id,
                        "name": info.get("name", basic.get("name", npc_id)),
                        "role": info.get("role", ""),
                        "title": info.get("title", basic.get("title", "")),
                        "mood": info.get("mood", ""),
                        "trust": info.get("reputation_trust", 0),
                        "interactions": info.get("total_interactions", 0),
                    })
                return rows, None
            except Exception as e:  # noqa: BLE001
                return [], f"读取场景失败: {e}"

        data, err = self._fetch_json("/api/status")
        if err:
            return [], err
        rows: List[Dict[str, Any]] = []
        if isinstance(data, dict):
            for npc_id, info in data.items():
                if not isinstance(info, dict):
                    continue
                rows.append({
                    "id": npc_id,
                    "name": info.get("name", npc_id),
                    "role": info.get("role", ""),
                    "title": info.get("title", ""),
                    "mood": info.get("mood", ""),
                    "trust": info.get("reputation_trust", 0),
                    "interactions": info.get("total_interactions", 0),
                })
        return rows, None

    def _get_quest(self) -> Tuple[Dict[str, Any], Optional[str]]:
        """获取任务进度信息。

        返回结构::

            {
              "title": str,           # 任务线标题
              "current_step": str,    # 当前步骤标题
              "progress": "X/Y",      # 进度
              "next_hint": str,       # 下一步提示
              "completed": bool,
              "status_line": str,     # 原始 status_line（可选）
              "hint": str,            # 原始 hint（可选）
            }
        """
        if self._embedded:
            try:
                sc = self._scenario
                details = sc.quest.get_quest_details()
                result = self._parse_quest_details(details)
                result["status_line"] = sc.quest.status_line()
                result["hint"] = sc.quest.hint()
                return result, None
            except Exception as e:  # noqa: BLE001
                return {}, f"读取任务失败: {e}"

        data, err = self._fetch_json("/api/quest/details")
        if err:
            # 退化为简单接口
            simple, err2 = self._fetch_json("/api/quest")
            if err2:
                return {}, err2
            s = simple if isinstance(simple, dict) else {}
            return {
                "title": "", "current_step": "-", "progress": "",
                "next_hint": s.get("hint", ""), "completed": False,
                "status_line": s.get("status", ""), "hint": s.get("hint", ""),
            }, None
        quests = data.get("quests", []) if isinstance(data, dict) else []
        return self._parse_quest_details(quests), None

    @staticmethod
    def _parse_quest_details(quests: List[Dict[str, Any]]) -> Dict[str, Any]:
        """从 quest details 列表解析出第一条未完成任务的展示信息。"""
        empty = {
            "title": "(无任务)", "current_step": "-", "progress": "0/0",
            "next_hint": "暂无任务", "completed": False,
            "status_line": "", "hint": "",
        }
        if not quests:
            return empty
        # 优先取第一条未完成的任务线
        target = next((q for q in quests if not q.get("completed", False)), None) or quests[0]
        title = target.get("title", "")
        cur_idx = target.get("current_index", 0)
        total = target.get("total_steps", 0)
        steps = target.get("steps", [])
        current_step = ""
        next_hint = ""
        for st in steps:
            if st.get("status") == "active":
                current_step = st.get("title", "") or st.get("instruction", "")
                next_hint = st.get("next_hint", "") or st.get("instruction", "")
                break
        completed = target.get("completed", False)
        if completed:
            current_step = "(已完成)"
            next_hint = "该任务线已完成"
        return {
            "title": title,
            "current_step": current_step or "-",
            "progress": f"{cur_idx}/{total}",
            "next_hint": next_hint or "暂无提示",
            "completed": completed,
            "status_line": "",
            "hint": "",
        }

    def _get_logs(self) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """获取最近事件日志（已按当前过滤器过滤，最多 EVENT_DISPLAY_COUNT 条）。"""
        etype = self._filter if self._filter != "all" else None
        if self._embedded:
            try:
                from brainary_mas.utils.game_logger import game_logger
                logs = game_logger.get_recent_logs(count=EVENT_DISPLAY_COUNT, event_type=etype)
                return logs, None
            except Exception as e:  # noqa: BLE001
                return [], f"读取日志失败: {e}"
        path = f"/api/debug?count={EVENT_DISPLAY_COUNT}"
        if etype:
            path += f"&type={etype}"
        data, err = self._fetch_json(path)
        if err:
            return [], err
        logs = data.get("logs", []) if isinstance(data, dict) else []
        return logs, None

    def _get_stats(self) -> Tuple[Dict[str, Any], Optional[str]]:
        """获取事件统计。"""
        if self._embedded:
            try:
                from brainary_mas.utils.game_logger import game_logger
                return game_logger.get_stats(), None
            except Exception as e:  # noqa: BLE001
                return {}, f"读取统计失败: {e}"
        data, err = self._fetch_json("/api/debug/stats")
        if err:
            return {}, err
        return data if isinstance(data, dict) else {}, None

    def _get_village(self) -> Tuple[Dict[str, Any], Optional[str]]:
        """获取村庄状态（与 NPC 状态同源，用于聚合展示）。"""
        if self._embedded:
            try:
                return self._scenario.manager.get_village_status(), None
            except Exception as e:  # noqa: BLE001
                return {}, f"读取村庄状态失败: {e}"
        # 复用 _get_npc_states 已缓存的 /api/status
        data, err = self._fetch_json("/api/status")
        if err:
            return {}, err
        return data if isinstance(data, dict) else {}, None

    # ── 渲染：分区 ───────────────────────────────────────────────────

    def _section_title(self, title: str, color: str = C_CYAN) -> str:
        """生成带颜色的分区标题行。"""
        return f"{color}{BOLD}▼ {title}{RESET}"

    def _render_header(self) -> str:
        """渲染顶部标题与状态信息。"""
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._last_refresh = now
        w = self._width

        title = " BrainaryMAS 实时调试仪表盘 · 遗忘之村 NPC 系统 "
        tw = _display_width(title)
        pad = max(0, (w - tw) // 2)

        mode_str = (f"{C_MAGENTA}embedded{RESET}" if self._embedded
                    else f"{C_BLUE}http://{self._host}:{self._port}{RESET}")
        conn = f"{C_GREEN}● 已连接{RESET}" if self._connected else f"{C_RED}● 连接失败{RESET}"
        filt_label = "全部" if self._filter == "all" else EVENT_LABELS.get(self._filter, self._filter)

        lines = [
            " " * pad + C_CYAN + BOLD + title + RESET,
            C_GRAY + "═" * w + RESET,
            (f"  刷新时间: {C_WHITE}{now}{RESET}    模式: {mode_str}    "
             f"连接: {conn}    过滤: {C_YELLOW}{filt_label}{RESET}    "
             f"间隔: {C_WHITE}{self._interval:.1f}s{RESET}"),
            C_GRAY + "─" * w + RESET,
        ]
        return "\n".join(lines)

    def _render_table(
        self,
        headers: List[str],
        rows: List[List[str]],
        col_colors: Optional[List[str]] = None,
    ) -> str:
        """渲染带边框的表格（自动处理 CJK 宽度对齐）。"""
        ncols = len(headers)
        col_colors = list(col_colors or [RESET] * ncols)
        if len(col_colors) < ncols:
            col_colors += [RESET] * (ncols - len(col_colors))

        # 计算每列宽度（取表头与所有单元格的最大显示宽度）
        widths = [_display_width(h) for h in headers]
        for row in rows:
            for i in range(ncols):
                val = str(row[i]) if i < len(row) else ""
                wv = _display_width(val)
                if wv > widths[i]:
                    widths[i] = wv
        # 列宽上限，避免单列过宽挤掉其它列
        cap = max(12, (self._width - 3 * ncols - 1) // max(1, ncols))
        widths = [min(w, cap) for w in widths]

        G = C_GRAY

        def bar(left: str, mid: str, right: str) -> str:
            return G + left + mid.join("─" * (wd + 2) for wd in widths) + right + RESET

        def row_line(cells_text: List[str], colors: List[str]) -> str:
            parts = [G + "│" + RESET]
            for i, txt in enumerate(cells_text):
                cell = colors[i] + _pad_right(_truncate_display(txt, widths[i]), widths[i]) + RESET
                parts.append(" " + cell + " " + G + "│" + RESET)
            return "".join(parts)

        lines = [bar("┌", "┬", "┐")]
        lines.append(row_line(headers, [C_CYAN + BOLD] * ncols))
        lines.append(bar("├", "┼", "┤"))
        if not rows:
            empty = [""] * ncols
            empty[0] = "(无数据)"
            colors = [DIM] + col_colors[1:]
            lines.append(row_line(empty, colors))
        else:
            for row in rows:
                cells = [str(row[i]) if i < len(row) else "" for i in range(ncols)]
                lines.append(row_line(cells, col_colors))
        lines.append(bar("└", "┴", "┘"))
        return "\n".join(lines)

    def _render_npc_table(self, npcs: List[Dict[str, Any]], err: Optional[str]) -> str:
        """渲染 NPC 状态表格。"""
        lines = [self._section_title("NPC 状态", C_CYAN)]
        if err:
            lines.append(f"  {C_RED}✗ {err}{RESET}")
            return "\n".join(lines)
        if not npcs:
            lines.append(f"  {DIM}(无 NPC 数据){RESET}")
            return "\n".join(lines)

        headers = ["ID", "名称", "角色", "称号", "情绪", "信任度", "交互数"]
        rows: List[List[str]] = []
        for n in npcs:
            mood = str(n.get("mood", ""))
            rows.append([
                str(n.get("id", "")),
                str(n.get("name", "")),
                str(n.get("role", "")),
                str(n.get("title", "")),
                MOOD_CN.get(mood, mood),
                f"{float(n.get('trust', 0) or 0):.2f}",
                str(n.get("interactions", 0)),
            ])
        col_colors = [C_GRAY, C_WHITE, C_BLUE, C_BLUE, C_YELLOW, C_GREEN, C_CYAN]
        lines.append(self._render_table(headers, rows, col_colors))
        return "\n".join(lines)

    def _render_quest(self, quest: Dict[str, Any], err: Optional[str]) -> str:
        """渲染任务进度区块。"""
        lines = [self._section_title("任务进度", C_YELLOW)]
        if err:
            lines.append(f"  {C_RED}✗ {err}{RESET}")
            return "\n".join(lines)
        if not quest:
            lines.append(f"  {DIM}(无任务数据){RESET}")
            return "\n".join(lines)

        title_q = quest.get("title", "(未知)")
        cur = quest.get("current_step", "-")
        prog = quest.get("progress", "0/0")
        hint = quest.get("next_hint", "暂无提示")
        completed = quest.get("completed", False)
        status_color = C_GREEN if completed else C_YELLOW

        lines.append(
            f"  任务线: {C_CYAN}{BOLD}{title_q}{RESET}    "
            f"进度: {status_color}{BOLD}{prog}{RESET}    "
            f"状态: {status_color}{'已完成' if completed else '进行中'}{RESET}"
        )
        lines.append(f"  当前步骤: {C_WHITE}{cur}{RESET}")
        lines.append(
            f"  下一步提示: {C_GREEN}{_truncate_display(hint, self._width - 16)}{RESET}"
        )
        sl = quest.get("status_line", "")
        if sl:
            for ln in sl.splitlines():
                lines.append(f"  {DIM}{_truncate_display(ln, self._width - 4)}{RESET}")
        return "\n".join(lines)

    def _render_events(self, logs: List[Dict[str, Any]], err: Optional[str]) -> str:
        """渲染最近事件日志区块（按类型着色，受当前过滤器影响）。"""
        filt_label = "全部" if self._filter == "all" else EVENT_LABELS.get(self._filter, self._filter)
        sub = f"{DIM}(最近 {EVENT_DISPLAY_COUNT} 条 · 过滤: {filt_label}){RESET}"
        lines = [f"{self._section_title('最近事件日志', C_MAGENTA)}  {sub}"]
        if err:
            lines.append(f"  {C_RED}✗ {err}{RESET}")
            return "\n".join(lines)
        if not logs:
            lines.append(f"  {DIM}(暂无事件){RESET}")
            return "\n".join(lines)

        for log in logs[:EVENT_DISPLAY_COUNT]:
            ts = str(log.get("timestamp_str", ""))
            t = ts.split(" ", 1)[-1] if " " in ts else ts  # 仅保留时间部分
            etype = str(log.get("event_type", ""))
            color = EVENT_COLORS.get(etype, RESET)
            label = EVENT_LABELS.get(etype, etype or "?")
            summary = str(log.get("summary", ""))
            tag = f"[{label}]"
            # 可用宽度 = 总宽 - [时间] - 空格 - [标签] - 空格
            avail = self._width - 14 - 1 - _display_width(tag) - 1
            if avail < 10:
                avail = 10
            summ = _truncate_display(summary, avail)
            ts_str = _pad_right(t, 12)
            lines.append(
                f"{DIM}[{ts_str}]{RESET} {color}{BOLD}{tag}{RESET} {color}{summ}{RESET}"
            )
        return "\n".join(lines)

    def _render_stats(self, stats: Dict[str, Any], err: Optional[str]) -> str:
        """渲染事件统计区块（含简易柱状图）。"""
        lines = [self._section_title("事件统计", C_YELLOW)]
        if err:
            lines.append(f"  {C_RED}✗ {err}{RESET}")
            return "\n".join(lines)
        if not stats:
            lines.append(f"  {DIM}(无统计数据){RESET}")
            return "\n".join(lines)

        total = stats.get("total_events", 0)
        buffered = stats.get("buffered_events", 0)
        buf_size = stats.get("buffer_size", 0)
        by_type = stats.get("events_by_type", {}) or {}

        lines.append(
            f"  总事件数: {C_GREEN}{BOLD}{total}{RESET}    "
            f"缓冲: {C_WHITE}{buffered}/{buf_size}{RESET}"
        )

        max_count = max((by_type.get(t, 0) for t in EVENT_COLORS), default=0)
        bar_max = 20
        for etype in EVENT_COLORS:  # 固定顺序输出
            cnt = int(by_type.get(etype, 0))
            color = EVENT_COLORS[etype]
            label = EVENT_LABELS.get(etype, etype)
            bar_len = int(round(cnt / max_count * bar_max)) if max_count > 0 else 0
            bar = color + "█" * bar_len + RESET + C_GRAY + " " * (bar_max - bar_len) + RESET
            lines.append(
                f"  {color}{_pad_right(label, 4)}{RESET} {bar} {color}{cnt}{RESET}"
            )

        latest_type = stats.get("latest_event_type")
        if latest_type:
            lcolor = EVENT_COLORS.get(latest_type, RESET)
            llabel = EVENT_LABELS.get(latest_type, latest_type)
            lines.append(f"  {DIM}最近事件类型: {lcolor}{llabel}{RESET}")
        return "\n".join(lines)

    def _render_village(self, village: Dict[str, Any], err: Optional[str]) -> str:
        """渲染村庄状态区块（聚合指标 + 每 NPC 记忆概览）。"""
        lines = [self._section_title("村庄状态", C_GREEN)]
        if err:
            lines.append(f"  {C_RED}✗ {err}{RESET}")
            return "\n".join(lines)
        if not village:
            lines.append(f"  {DIM}(无村庄数据){RESET}")
            return "\n".join(lines)

        items = [(k, v) for k, v in village.items() if isinstance(v, dict)]
        n = len(items)
        total_int = sum(v.get("total_interactions", 0) for _, v in items)
        total_ep = sum(v.get("episodic_count", 0) for _, v in items)
        total_ent = sum(v.get("entity_count", 0) for _, v in items)
        avg_trust = (sum(v.get("reputation_trust", 0) for _, v in items) / n) if n else 0
        avg_kind = (sum(v.get("reputation_kindness", 0) for _, v in items) / n) if n else 0

        lines.append(
            f"  NPC 数: {C_CYAN}{n}{RESET}    总交互: {C_WHITE}{total_int}{RESET}    "
            f"平均信任: {C_GREEN}{avg_trust:.2f}{RESET}    平均友善: {C_GREEN}{avg_kind:.2f}{RESET}"
        )
        lines.append(f"  总情景记忆: {C_WHITE}{total_ep}{RESET}    总实体数: {C_WHITE}{total_ent}{RESET}")

        # embedded 模式额外暴露通信层指标
        if self._embedded:
            try:
                sc = self._scenario
                mode = getattr(sc, "sharing_mode", "?")
                msgs = len(sc.manager.get_message_log())
                pending = len(sc.manager.get_pending_gossip())
                lines.append(
                    f"  信息共享模式: {C_MAGENTA}{mode}{RESET}    "
                    f"结构化消息: {C_WHITE}{msgs}{RESET}    待投递八卦: {C_WHITE}{pending}{RESET}"
                )
            except Exception:  # noqa: BLE001
                pass

        # 每 NPC 记忆/关系概览表
        lines.append("")
        headers = ["NPC", "情绪", "信任", "友善", "情景记忆", "实体数"]
        rows: List[List[str]] = []
        for _, v in items:
            mood = str(v.get("mood", ""))
            rows.append([
                str(v.get("name", "")),
                MOOD_CN.get(mood, mood),
                f"{float(v.get('reputation_trust', 0) or 0):.2f}",
                f"{float(v.get('reputation_kindness', 0) or 0):.2f}",
                str(v.get("episodic_count", 0)),
                str(v.get("entity_count", 0)),
            ])
        col_colors = [C_WHITE, C_YELLOW, C_GREEN, C_GREEN, C_CYAN, C_CYAN]
        lines.append(self._render_table(headers, rows, col_colors))
        return "\n".join(lines)

    def _render_footer(self) -> str:
        """渲染底部控制提示与瞬时反馈。"""
        w = self._width
        filt_label = "全部" if self._filter == "all" else EVENT_LABELS.get(self._filter, self._filter)

        # 面板开关状态标记：● 开启 / ○ 关闭
        def _panel_mark(key: str) -> str:
            return f"{C_GREEN}●{RESET}" if self._panels.get(key) else f"{C_GRAY}○{RESET}"

        controls = (
            f"{C_CYAN}[q]{RESET} 退出    "
            f"{C_CYAN}[f]{RESET} 过滤({C_YELLOW}{filt_label}{RESET})    "
            f"{C_CYAN}[r]{RESET} 刷新    "
            f"{C_CYAN}[c]{RESET} 清屏    "
            f"{C_CYAN}[a]{RESET} 全部"
        )
        panel_line = (
            f"{C_CYAN}[1]{RESET}{_panel_mark('npc')}NPC  "
            f"{C_CYAN}[2]{RESET}{_panel_mark('quest')}任务  "
            f"{C_CYAN}[3]{RESET}{_panel_mark('events')}日志  "
            f"{C_CYAN}[4]{RESET}{_panel_mark('stats')}统计  "
            f"{C_CYAN}[5]{RESET}{_panel_mark('village')}村庄"
        )
        lines = [C_GRAY + "─" * w + RESET, controls, panel_line]
        if self._flash and time.time() < self._flash_until:
            lines.append(f"{C_GREEN}>> {self._flash}{RESET}")
        elif self._last_error and not self._connected:
            lines.append(f"{C_RED}>> 上次错误: {_truncate_display(self._last_error, w - 8)}{RESET}")
        return "\n".join(lines)

    # ── 渲染：整屏 ───────────────────────────────────────────────────

    def _render(self) -> str:
        """渲染整屏内容（不含清屏指令）。"""
        self._width = shutil.get_terminal_size((100, 24)).columns
        self._cache.clear()  # 清空单帧 HTTP 缓存

        # 先取 NPC 状态：若 standalone 模式下连接失败，则短路其余请求以保证响应速度
        npcs, err_npc = self._get_npc_states()
        conn_down = bool(err_npc) and err_npc.startswith("连接失败")

        if conn_down and not self._embedded:
            self._connected = False
            self._last_error = err_npc
            sections = [self._render_header(), ""]
            if self._panels.get("npc", True):
                sections += [self._render_npc_table([], err_npc), ""]
            if self._panels.get("quest", True):
                sections += [self._render_quest({}, err_npc), ""]
            # 连接失败时其余面板也显示错误
            for key, label in [("events", "事件日志"), ("stats", "事件统计"), ("village", "村庄状态")]:
                if self._panels.get(key, False):
                    sections += [f"{C_RED}▼ {label}{RESET}\n  ✗ 连接失败", ""]
            sections.append(self._render_footer())
            return "\n".join(sections)

        # 按需获取数据（仅获取已启用面板所需的数据，减少 HTTP 往返）
        quest, err_quest = (None, None)
        logs, err_logs = (None, None)
        stats, err_stats = (None, None)
        village, err_village = (None, None)

        if self._panels.get("quest", True):
            quest, err_quest = self._get_quest()
        if self._panels.get("events", False):
            logs, err_logs = self._get_logs()
        if self._panels.get("stats", False):
            stats, err_stats = self._get_stats()
        if self._panels.get("village", False):
            village, err_village = self._get_village()

        self._connected = not (err_npc and err_npc.startswith("连接失败"))
        self._last_error = err_npc or err_logs or err_stats or err_village

        sections = [self._render_header(), ""]

        if self._panels.get("npc", True):
            sections += [self._render_npc_table(npcs, err_npc), ""]
        if self._panels.get("quest", True):
            sections += [self._render_quest(quest or {}, err_quest), ""]
        if self._panels.get("events", False):
            sections += [self._render_events(logs or [], err_logs), ""]
        if self._panels.get("stats", False):
            sections += [self._render_stats(stats or {}, err_stats), ""]
        if self._panels.get("village", False):
            sections += [self._render_village(village or {}, err_village), ""]

        sections.append(self._render_footer())
        return "\n".join(sections)

    def _draw(self, frame: str) -> None:
        """清屏并输出一帧。"""
        out = [CLEAR_SCREEN + CURSOR_HOME, frame, ERASE_TO_END]
        sys.stdout.write("\n".join(out))
        sys.stdout.flush()

    def _set_flash(self, msg: str) -> None:
        """设置底部瞬时提示（约 3 秒后自动消失）。"""
        self._flash = msg
        self._flash_until = time.time() + 3.0

    # ── 按键处理 ─────────────────────────────────────────────────────

    def _handle_key(self, key: str) -> bool:
        """处理一个按键。

        :return: 是否需要立即重绘（True=立即重绘，False=继续等待）。
        """
        k = (key or "").lower()
        if k == "q":
            self._running = False
            self._set_flash("正在退出...")
            return False
        if k == "f":
            try:
                idx = FILTER_CYCLE.index(self._filter)
            except ValueError:
                idx = 0
            self._filter = FILTER_CYCLE[(idx + 1) % len(FILTER_CYCLE)]
            label = "全部" if self._filter == "all" else EVENT_LABELS.get(self._filter, self._filter)
            self._set_flash(f"过滤器切换 → {label}")
            return True
        if k == "r":
            self._set_flash("已强制刷新")
            return True
        if k == "c":
            self._set_flash("屏幕已清空")
            return True
        # 面板开关：数字键 1-5 切换单个面板，a 全部开/关
        panel_keys = {"1": "npc", "2": "quest", "3": "events", "4": "stats", "5": "village"}
        panel_labels = {"npc": "NPC状态", "quest": "任务进度", "events": "事件日志", "stats": "事件统计", "village": "村庄状态"}
        if k in panel_keys:
            pname = panel_keys[k]
            self._panels[pname] = not self._panels[pname]
            state = "开启" if self._panels[pname] else "关闭"
            self._set_flash(f"{panel_labels[pname]} → {state}")
            return True
        if k == "a":
            all_on = all(self._panels.values())
            for pname in self._panels:
                self._panels[pname] = not all_on
            self._set_flash("全部面板 → " + ("开启" if not all_on else "仅默认"))
            return True
        # 其它按键忽略
        return False

    # ── 主循环 ───────────────────────────────────────────────────────

    def run(self) -> None:
        """启动仪表盘主循环，阻塞直到用户按 q 退出。"""
        _enable_windows_ansi()
        self._running = True
        kb = KeyboardListener()
        kb.start()
        sys.stdout.write(HIDE_CURSOR)
        sys.stdout.flush()
        try:
            while self._running:
                try:
                    frame = self._render()
                except Exception as e:  # noqa: BLE001  渲染异常不致退出
                    frame = f"{C_RED}渲染异常: {e}{RESET}"
                self._draw(frame)

                # 等待下一次刷新，期间响应按键
                next_tick = time.time() + self._interval
                while time.time() < next_tick and self._running:
                    key = kb.get_key(timeout=0.2)
                    if key is None:
                        continue
                    redraw = self._handle_key(key)
                    if redraw:
                        break  # 立即重绘
        finally:
            kb.stop()
            sys.stdout.write(SHOW_CURSOR + CURSOR_HOME + CLEAR_SCREEN + ERASE_TO_END)
            sys.stdout.flush()
            print(f"{C_GREEN}BrainaryMAS 调试仪表盘已退出。{RESET}")


# ── 命令行入口 ───────────────────────────────────────────────────────

def main(argv: Optional[List[str]] = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(
        prog="python -m brainary_mas.cli.debug_dashboard",
        description="BrainaryMAS CLI 实时调试仪表盘 — 终端实时监控 NPC 游戏系统",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help=f"API 服务器端口（默认 {DEFAULT_PORT}）")
    parser.add_argument("--host", default="localhost",
                        help="API 服务器主机（默认 localhost）")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL,
                        help=f"刷新间隔秒数（默认 {DEFAULT_INTERVAL}）")
    parser.add_argument("--filter", default="all",
                        help=f"事件过滤类型: {', '.join(FILTER_CYCLE)}（默认 all）")
    parser.add_argument("--panels", default="npc,quest",
                        help="默认显示的面板，逗号分隔: npc,quest,events,stats,village（默认 npc,quest）")
    args = parser.parse_args(argv)

    dashboard = DebugDashboard(
        port=args.port,
        host=args.host,
        interval=args.interval,
        event_filter=args.filter,
    )
    # 应用面板配置
    valid_panels = {"npc", "quest", "events", "stats", "village"}
    requested = {p.strip() for p in args.panels.split(",") if p.strip()}
    for pname in valid_panels:
        dashboard._panels[pname] = pname in requested
    try:
        dashboard.run()
    except KeyboardInterrupt:
        print(f"\n{C_YELLOW}已中断。{RESET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
