#!/usr/bin/env python3
"""
test_runner.py -- BrainaryMAS 交互式 CLI 测试运行器

终端交互式测试工具，开发者可一键运行各类测试模块。

功能：
  1. 交互式中文菜单（带 ANSI 彩色格式）
  2. 命令行参数支持（--all, --module=name）
  3. 进度条与彩色实时报告
  4. 失败测试详情展示
  5. 汇总表格（通过/失败/耗时）

用法：
  python -m brainary_mas.cli.test_runner                  # 交互式菜单
  python -m brainary_mas.cli.test_runner --all             # 运行全部测试
  python -m brainary_mas.cli.test_runner --module=dialogue # 运行指定模块

可用模块名称：all, dialogue, memory, quest, gossip, boundary, origin, referral, api
"""
from __future__ import annotations

import os
import sys
import time
import argparse
import importlib.util
import traceback
import unicodedata
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

# ════════════════════════════════════════════════════════════
#  Windows 控制台兼容性设置
# ════════════════════════════════════════════════════════════
if sys.platform == "win32":
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        # 启用虚拟终端处理，支持 ANSI 颜色码（Windows 10+）
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)
    except Exception:
        pass
    # 设置控制台输出编码为 UTF-8，确保中文正常显示
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


# ════════════════════════════════════════════════════════════
#  ANSI 颜色常量
# ════════════════════════════════════════════════════════════
class C:
    """ANSI 颜色转义码常量"""
    GREEN = "\033[92m"      # 绿色（通过）
    RED = "\033[91m"        # 红色（失败）
    YELLOW = "\033[93m"     # 黄色（警告）
    BLUE = "\033[94m"       # 蓝色（信息）
    CYAN = "\033[96m"       # 青色（标题/边框）
    MAGENTA = "\033[95m"    # 品红（强调）
    BOLD = "\033[1m"        # 粗体
    DIM = "\033[2m"         # 暗淡
    RESET = "\033[0m"       # 重置


# ════════════════════════════════════════════════════════════
#  终端显示宽度辅助函数
# ════════════════════════════════════════════════════════════
def _display_width(s: str) -> int:
    """计算字符串在终端中的显示宽度

    中文字符（全角）占 2 列，英文/半角字符占 1 列。
    用于在混合中英文的对齐场景中计算实际显示宽度。
    """
    width = 0
    for ch in s:
        if unicodedata.east_asian_width(ch) in ('W', 'F'):
            width += 2
        else:
            width += 1
    return width


def _pad_right(s: str, width: int) -> str:
    """将字符串右填充空格到指定显示宽度"""
    current = _display_width(s)
    return s + ' ' * max(0, width - current)


# ════════════════════════════════════════════════════════════
#  盒子绘制辅助函数
# ════════════════════════════════════════════════════════════
INNER_WIDTH = 48  # 菜单边框内部宽度（═ 的数量）

# 盒子绘制字符常量（避免在 f-string 表达式中使用反斜杠转义）
_TL = "\u2554"   # ╔ 左上角
_TR = "\u2557"   # ╗ 右上角
_BL = "\u255a"   # ╚ 左下角
_BR = "\u255d"   # ╝ 右下角
_ML = "\u2560"   # ╠ 左分隔
_MR = "\u2563"   # ╣ 右分隔
_V  = "\u2551"   # ║ 竖线
_H  = "\u2550"   # ═ 双横线
_DASH = "\u2500" # ─ 单横线
_HEAVY = "\u2501"# ━ 粗横线


def _box_top() -> str:
    """生成盒子顶边：╔═══...═══╗"""
    return _TL + _H * INNER_WIDTH + _TR


def _box_bottom() -> str:
    """生成盒子底边：╚═══...═══╝"""
    return _BL + _H * INNER_WIDTH + _BR


def _box_separator() -> str:
    """生成盒子分隔线：╠═══...═══╣"""
    return _ML + _H * INNER_WIDTH + _MR


def _box_line(content: str) -> str:
    """生成盒子内容行：║  内容  ║（自动填充到 INNER_WIDTH）"""
    return _V + _pad_right(content, INNER_WIDTH) + _V


# ════════════════════════════════════════════════════════════
#  进度条
# ════════════════════════════════════════════════════════════
def print_progress_bar(current: int, total: int, width: int = 30,
                       label: str = "") -> None:
    """打印文本进度条

    参数:
        current: 当前进度（已完成的数量）
        total:   总数量
        width:   进度条字符宽度
        label:   进度条后的标签文字
    """
    if total <= 0:
        return
    filled = int(width * current / total)
    bar = '\u2588' * filled + '\u2591' * (width - filled)
    percent = int(100 * current / total)
    label_part = f"  {label}" if label else ""
    # 每次打印占一行，清晰展示进度推进过程
    print(f"  {C.CYAN}[{bar}]{C.RESET} {current}/{total} ({percent}%){label_part}")


# ════════════════════════════════════════════════════════════
#  测试套件（兼容现有测试函数，增强报告功能）
# ════════════════════════════════════════════════════════════
class TestSuite:
    """增强版测试套件

    兼容 tests/test_one_click.py 和 tests/test_api_server.py 中的测试函数。
    这些测试函数接收一个 suite 参数，并调用 suite.check()、suite.assert_in()
    等方法进行断言。

    增强功能：
      - 捕获每个检查结果用于汇总报告
      - 记录每个模块的耗时
      - 实时彩色输出（绿色 ✓ / 红色 ✗）
    """

    def __init__(self):
        self.passed: int = 0          # 总通过数
        self.failed: int = 0          # 总失败数
        self.results: List[Dict[str, Any]] = []   # 所有检查结果
        self.current_module: str = ""             # 当前正在运行的模块名
        self.module_stats: List[Dict[str, Any]] = []  # 各模块统计信息
        self._module_start: float = 0.0
        self._module_passed: int = 0
        self._module_failed: int = 0

    def section(self, title: str) -> None:
        """打印测试模块标题"""
        self.current_module = title
        self._module_start = time.time()
        self._module_passed = 0
        self._module_failed = 0
        print()
        print(f"  {C.CYAN}{_HEAVY * 60}{C.RESET}")
        print(f"  {C.BOLD}{C.CYAN}  {title}{C.RESET}")
        print(f"  {C.CYAN}{_HEAVY * 60}{C.RESET}")

    def check(self, desc: str, condition: Any, detail: str = "") -> None:
        """断言并打印结果（核心方法）

        参数:
            desc:      测试描述
            condition: 断言条件（真值表示通过）
            detail:    失败时的详情信息
        """
        ok = bool(condition)
        if ok:
            self.passed += 1
            self._module_passed += 1
            print(f"    {C.GREEN}\u2713{C.RESET} {desc}")
        else:
            self.failed += 1
            self._module_failed += 1
            print(f"    {C.RED}\u2717{C.RESET} {desc}")
            if detail:
                for line in str(detail).split("\n"):
                    print(f"        {C.RED}{line}{C.RESET}")

        # 捕获结果用于汇总报告
        self.results.append({
            "module": self.current_module,
            "description": desc,
            "passed": ok,
            "detail": str(detail) if detail else "",
        })

    def assert_in(self, desc: str, needle: Any, haystack: Any) -> None:
        """断言 needle 包含在 haystack 中"""
        if isinstance(haystack, str):
            ok = needle in haystack
        elif isinstance(haystack, (list, tuple, dict)):
            ok = needle in haystack
        else:
            ok = False
        if ok:
            self.check(desc, True)
        else:
            shown = str(haystack)[:150]
            self.check(desc, False, f"\u671f\u671b\u5305\u542b: '{needle}'\n\u5b9e\u9645\u5185\u5bb9: {shown}")

    def assert_not_in(self, desc: str, needle: Any, haystack: Any) -> None:
        """断言 needle 不包含在 haystack 中"""
        if isinstance(haystack, str):
            ok = needle not in haystack
        elif isinstance(haystack, (list, tuple, dict)):
            ok = needle not in haystack
        else:
            ok = True
        if ok:
            self.check(desc, True)
        else:
            self.check(desc, False,
                       f"\u671f\u671b\u4e0d\u5305\u542b: '{needle}'\n\u5b9e\u9645\u5185\u5bb9: {str(haystack)[:150]}")

    def assert_equal(self, desc: str, actual: Any, expected: Any) -> None:
        """断言相等"""
        if actual == expected:
            self.check(desc, True)
        else:
            self.check(desc, False, f"\u671f\u671b: '{expected}'\n\u5b9e\u9645: '{actual}'")

    def assert_gt(self, desc: str, actual: Any, threshold: Any) -> None:
        """断言大于"""
        if actual > threshold:
            self.check(desc, True)
        else:
            self.check(desc, False, f"\u671f\u671b > {threshold}\n\u5b9e\u9645: {actual}")

    def assert_true(self, desc: str, condition: Any, detail: str = "") -> None:
        """断言为真"""
        self.check(desc, condition, detail)

    def run(self, name: str, func: Callable) -> None:
        """运行一个测试模块

        参数:
            name: 模块显示名称
            func: 测试函数，接收 suite 参数
        """
        self.section(name)
        try:
            func(self)
        except Exception as e:
            self.failed += 1
            self._module_failed += 1
            error_msg = f"[\u5f02\u5e38] {type(e).__name__}: {e}"
            print(f"    {C.RED}\u2717 {error_msg}{C.RESET}")
            # 捕获异常信息用于失败详情
            self.results.append({
                "module": name,
                "description": error_msg,
                "passed": False,
                "detail": traceback.format_exc(),
            })
        # 记录模块统计
        elapsed = time.time() - self._module_start
        self.module_stats.append({
            "name": name,
            "passed": self._module_passed,
            "failed": self._module_failed,
            "duration": elapsed,
        })

    def summary(self) -> bool:
        """打印简要汇总，返回是否全部通过"""
        total = self.passed + self.failed
        rate = (self.passed / total * 100) if total > 0 else 0
        all_pass = self.failed == 0
        status_color = C.GREEN if all_pass else C.RED
        status_text = "\u5168\u90e8\u901a\u8fc7" if all_pass else "\u5b58\u5728\u5931\u8d25"

        print()
        print(f"  {C.CYAN}\u2554{_H * 60}\u2557{C.RESET}")
        print(f"  {C.CYAN}\u2551{C.RESET}  {C.BOLD}\u6d4b\u8bd5\u7ed3\u679c\u6c47\u603b{C.RESET}"
              f"{'':>46}  {C.CYAN}\u2551{C.RESET}")
        print(f"  {C.CYAN}\u2560{_H * 60}\u2563{C.RESET}")
        print(f"  {C.CYAN}\u2551{C.RESET}  {C.GREEN}\u901a\u8fc7 (Passed): {self.passed:<42}{C.CYAN}\u2551{C.RESET}")
        print(f"  {C.CYAN}\u2551{C.RESET}  {C.RED if self.failed else C.GREEN}"
              f"\u5931\u8d25 (Failed): {self.failed:<43}{C.CYAN}\u2551{C.RESET}")
        print(f"  {C.CYAN}\u2551{C.RESET}  {C.YELLOW}\u603b\u8ba1 (Total):  {total:<43}{C.CYAN}\u2551{C.RESET}")
        print(f"  {C.CYAN}\u2551{C.RESET}  {C.BOLD}\u901a\u8fc7\u7387: {rate:.1f}%{'':<43}{C.CYAN}\u2551{C.RESET}")
        print(f"  {C.CYAN}\u2551{C.RESET}  {status_color}{C.BOLD}  \u72b6\u6001: {status_text}{C.RESET}"
              f"{'':>40}  {C.CYAN}\u2551{C.RESET}")
        print(f"  {C.CYAN}\u255a{_H * 60}\u255d{C.RESET}")
        return all_pass


# ════════════════════════════════════════════════════════════
#  模块加载（从 tests/ 目录动态导入测试文件）
# ════════════════════════════════════════════════════════════
_project_root = Path(__file__).resolve().parents[2]
_mod_cache: Dict[str, Any] = {}


def _ensure_path() -> None:
    """确保项目根目录在 sys.path 中，以便正确导入 brainary_mas 包"""
    root_str = str(_project_root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)


def _load_test_file(filename: str, module_name: str) -> Any:
    """通过文件路径动态加载测试模块（带缓存）

    参数:
        filename:   tests/ 目录下的文件名
        module_name: 注册到 sys.modules 的模块名

    返回:
        加载后的 Python 模块对象

    异常安全：如果 exec_module 失败，从 sys.modules 中移除半成品模块，
    避免后续 import 拿到残缺对象。同时仅缓存成功加载的模块。
    """
    if module_name in _mod_cache:
        return _mod_cache[module_name]

    _ensure_path()
    filepath = _project_root / "tests" / filename
    if not filepath.exists():
        raise FileNotFoundError(f"\u6d4b\u8bd5\u6587\u4ef6\u4e0d\u5b58\u5728: {filepath}")

    spec = importlib.util.spec_from_file_location(module_name, filepath)
    if spec is None or spec.loader is None:
        raise ImportError(f"\u65e0\u6cd5\u4e3a {filepath} \u521b\u5efa\u6a21\u5757\u89c4\u683c")
    module = importlib.util.module_from_spec(spec)
    try:
        sys.modules[module_name] = module  # exec_module 前注册，让模块内可自引用
        spec.loader.exec_module(module)
    except Exception:
        # 加载失败：清理 sys.modules 中的残缺模块，防止后续 import 拿到半成品
        sys.modules.pop(module_name, None)
        raise
    _mod_cache[module_name] = module
    return module


def _load_one_click() -> Any:
    """加载 tests/test_one_click.py 模块"""
    return _load_test_file("test_one_click.py", "brainary_test_one_click")


def _load_api_server() -> Any:
    """加载 tests/test_api_server.py 模块"""
    return _load_test_file("test_api_server.py", "brainary_test_api_server")


# ════════════════════════════════════════════════════════════
#  测试模块定义
# ════════════════════════════════════════════════════════════

# 非API测试模块定义（来自 test_one_click.py）
# 每个 dict 包含: key（唯一键）, title（显示标题）, func_name（函数名）
ONE_CLICK_TESTS: List[Dict[str, str]] = [
    {
        "key": "dialogue",
        "title": "\u5bf9\u8bdd\u6d41\u7a0b\u6d4b\u8bd5 (\u95ee\u5019/\u4ea4\u6613/\u7528\u9910/\u4f4f\u5bbf)",
        "func_name": "test_normal_dialogue",
    },
    {
        "key": "memory_recall",
        "title": "\u8bb0\u5fc6\u7cfb\u7edf - \u56de\u5fc6\u529f\u80fd",
        "func_name": "test_memory_recall",
    },
    {
        "key": "trust",
        "title": "\u8bb0\u5fc6\u7cfb\u7edf - \u4fe1\u4efb\u5ea6\u53d8\u5316",
        "func_name": "test_trust_changes",
    },
    {
        "key": "mood",
        "title": "\u8bb0\u5fc6\u7cfb\u7edf - \u60c5\u7eea\u66f4\u65b0",
        "func_name": "test_mood_updates",
    },
    {
        "key": "quest",
        "title": "\u4efb\u52a1\u63a8\u8fdb (\u957f\u8001->\u94c1\u5320->\u5546\u4eba->\u94c1\u5320)",
        "func_name": "test_quest_progression",
    },
    {
        "key": "gossip",
        "title": "\u516b\u5366\u4f20\u64ad",
        "func_name": "test_gossip_propagation",
    },
    {
        "key": "boundary",
        "title": "\u8fb9\u754c\u60c5\u51b5 (\u7a7a\u8f93\u5165/\u65e0\u6548NPC/\u8d85\u957f\u8f93\u5165)",
        "func_name": "test_boundary_cases",
    },
    {
        "key": "origin",
        "title": "\u6765\u5386\u68c0\u6d4b (\u6211\u4ece\u5c71\u4e2d\u6765)",
        "func_name": "test_origin_detection",
    },
    {
        "key": "referral",
        "title": "\u8f6c\u4ecb\u6d41\u7a0b (\u94c1\u624b\u8ba9\u6211\u6765\u7684)",
        "func_name": "test_referral_flow",
    },
]

# 菜单分组：菜单选项键 -> 对应的测试键列表
MENU_GROUPS: Dict[str, List[str]] = {
    "dialogue": ["dialogue"],
    "memory": ["memory_recall", "trust", "mood"],
    "quest": ["quest"],
    "gossip": ["gossip"],
    "boundary": ["boundary"],
    "origin": ["origin"],
    "referral": ["referral"],
}

# API测试模块定义（来自 test_api_server.py）
API_TESTS: List[Dict[str, str]] = [
    {"title": "\u57fa\u7840\u7aef\u70b9 (health/docs/npcs/status/quest)", "func_name": "test_basic_endpoints"},
    {"title": "\u5bf9\u8bdd\u7aef\u70b9 (talk)", "func_name": "test_talk_endpoint_wrapper"},
    {"title": "\u5b8c\u6574\u4efb\u52a1\u6d41\u7a0b (\u957f\u8001->\u94c1\u5320->\u5546\u4eba->\u94c1\u5320)", "func_name": "test_quest_flow_via_api"},
    {"title": "\u5bf9\u8bdd\u5386\u53f2\u6301\u4e45\u5316", "func_name": "test_conversation_history"},
    {"title": "\u5b58\u6863/\u8bfb\u6863\u529f\u80fd", "func_name": "test_save_load"},
    {"title": "\u65b0\u5efa\u6e38\u620f\u529f\u80fd", "func_name": "test_new_game"},
    {"title": "404 \u548c\u9519\u8bef\u8def\u7531", "func_name": "test_error_routes"},
    {"title": "\u6765\u5386\u68c0\u6d4b (\u901a\u8fc7 API)", "func_name": "test_origin_detection_via_api"},
    {"title": "\u8f6c\u4ecb\u6d41\u7a0b (\u901a\u8fc7 API)", "func_name": "test_referral_flow_via_api"},
]

# 菜单项定义：(序号, 模块键, 显示文字)
MENU_ITEMS: List[Tuple[str, str, str]] = [
    ("1", "all",      "\u8fd0\u884c\u5168\u90e8\u6d4b\u8bd5 (\u4e00\u952e\u6d4b\u8bd5)"),
    ("2", "dialogue", "\u5bf9\u8bdd\u6d41\u7a0b\u6d4b\u8bd5"),
    ("3", "memory",   "\u8bb0\u5fc6\u7cfb\u7edf\u6d4b\u8bd5"),
    ("4", "quest",    "\u4efb\u52a1\u63a8\u8fdb\u6d4b\u8bd5"),
    ("5", "gossip",   "\u516b\u5366\u4f20\u64ad\u6d4b\u8bd5"),
    ("6", "boundary", "\u8fb9\u754c\u60c5\u51b5\u6d4b\u8bd5"),
    ("7", "origin",   "\u6765\u5386\u68c0\u6d4b\u6d4b\u8bd5"),
    ("8", "referral", "\u8f6c\u4ecb\u6d41\u7a0b\u6d4b\u8bd5"),
    ("9", "api",      "API \u96c6\u6210\u6d4b\u8bd5"),
    ("0", "exit",     "\u9000\u51fa"),
]

# 命令行 --module 可用的模块名
VALID_CLI_MODULES = ["all", "dialogue", "memory", "quest", "gossip",
                     "boundary", "origin", "referral", "api"]


# ════════════════════════════════════════════════════════════
#  横幅与菜单打印
# ════════════════════════════════════════════════════════════
def print_banner() -> None:
    """打印程序横幅"""
    _title = "  " + C.BOLD + "BrainaryMAS \u6d4b\u8bd5\u8fd0\u884c\u5668" + C.RESET
    _subtitle = "  " + C.DIM + "Test Runner" + C.RESET
    print()
    print(f"  {C.CYAN}{_box_top()}{C.RESET}")
    print(f"  {C.CYAN}{_box_line(_title)}{C.RESET}")
    print(f"  {C.CYAN}{_box_line(_subtitle)}{C.RESET}")
    print(f"  {C.CYAN}{_box_separator()}{C.RESET}")


def print_menu() -> None:
    """打印交互式菜单"""
    for num, _, label in MENU_ITEMS:
        print(f"  {C.CYAN}{_box_line(f'  {num}. {label}')}{C.RESET}")
    print(f"  {C.CYAN}{_box_bottom()}{C.RESET}")
    print()


# ════════════════════════════════════════════════════════════
#  测试运行函数
# ════════════════════════════════════════════════════════════
def _get_one_click_func(func_name: str) -> Callable:
    """从 test_one_click.py 获取指定测试函数"""
    mod = _load_one_click()
    if not hasattr(mod, func_name):
        raise AttributeError(f"test_one_click.py \u4e2d\u672a\u627e\u5230\u51fd\u6570: {func_name}")
    return getattr(mod, func_name)


def _get_api_func(func_name: str) -> Callable:
    """从 test_api_server.py 获取指定测试函数"""
    mod = _load_api_server()
    if not hasattr(mod, func_name):
        raise AttributeError(f"test_api_server.py \u4e2d\u672a\u627e\u5230\u51fd\u6570: {func_name}")
    return getattr(mod, func_name)


def _run_one_click_tests(suite: TestSuite, test_keys: List[str]) -> None:
    """运行指定的 test_one_click.py 测试模块

    为每次运行创建全新的 GameScenario 实例（由测试函数内部的
    create_scenario() 完成），确保测试之间互不干扰。
    """
    for key in test_keys:
        test_def = next((t for t in ONE_CLICK_TESTS if t["key"] == key), None)
        if test_def is None:
            continue
        func = _get_one_click_func(test_def["func_name"])
        suite.run(test_def["title"], func)

    # 清理临时目录
    try:
        mod = _load_one_click()
        if hasattr(mod, "cleanup"):
            mod.cleanup()
    except Exception:
        pass


def _run_api_tests(suite: TestSuite) -> bool:
    """运行 API 集成测试

    自动启动测试服务器（端口 18099），运行所有 API 测试模块，
    完成后自动关闭服务器并清理临时目录。

    返回:
        True 表示服务器启动成功并完成测试；
        False 表示服务器启动失败。
    """
    print(f"\n  {C.YELLOW}\u6b63\u5728\u542f\u52a8 API \u6d4b\u8bd5\u670d\u52a1\u5668...{C.RESET}")
    try:
        mod = _load_api_server()
    except Exception as e:
        print(f"  {C.RED}\u52a0\u8f7d test_api_server.py \u5931\u8d25: {e}{C.RESET}")
        return False

    try:
        if not mod.start_server():
            print(f"  {C.RED}{C.BOLD}\u670d\u52a1\u5668\u542f\u52a8\u5931\u8d25\uff0c\u65e0\u6cd5\u8fd0\u884c API \u6d4b\u8bd5\u3002{C.RESET}")
            return False
    except Exception as e:
        print(f"  {C.RED}\u670d\u52a1\u5668\u542f\u52a8\u5f02\u5e38: {e}{C.RESET}")
        return False

    print(f"  {C.GREEN}\u670d\u52a1\u5668\u5df2\u542f\u52a8{C.RESET}")
    print()

    try:
        for test_def in API_TESTS:
            func = _get_api_func(test_def["func_name"])
            suite.run(test_def["title"], func)
    finally:
        print(f"\n  {C.YELLOW}\u6b63\u5728\u5173\u95ed API \u6d4b\u8bd5\u670d\u52a1\u5668...{C.RESET}")
        try:
            mod.stop_server()
        except Exception:
            pass
        print(f"  {C.GREEN}\u670d\u52a1\u5668\u5df2\u5173\u95ed\u3002{C.RESET}")

    return True


def run_by_menu_key(menu_key: str) -> Tuple[int, float]:
    """根据菜单键运行测试

    参数:
        menu_key: 菜单选项对应的键（all/dialogue/memory/quest/gossip/
                  boundary/origin/referral/api）

    返回:
        (exit_code, duration) 元组
    """
    suite = TestSuite()
    start_time = time.time()

    # 构建要运行的模块列表和是否包含 API 测试
    test_keys: List[str] = []
    include_api = False

    if menu_key == "all":
        # 运行全部：所有 one-click 测试 + API 测试
        test_keys = [t["key"] for t in ONE_CLICK_TESTS]
        include_api = True
    elif menu_key == "api":
        # 仅 API 测试
        include_api = True
    elif menu_key in MENU_GROUPS:
        test_keys = MENU_GROUPS[menu_key]
    else:
        print(f"  {C.RED}\u672a\u77e5\u6a21\u5757\u952e: {menu_key}{C.RESET}")
        return 1, 0.0

    # 计算总模块数用于进度条
    total_modules = len(test_keys) + (1 if include_api else 0)
    completed = 0

    # 运行 one-click 测试
    if test_keys:
        for key in test_keys:
            test_def = next((t for t in ONE_CLICK_TESTS if t["key"] == key), None)
            if test_def is None:
                continue
            print_progress_bar(completed, total_modules,
                               label=f"\u5373\u5c06\u8fd0\u884c: {test_def['title'][:20]}")
            try:
                func = _get_one_click_func(test_def["func_name"])
                suite.run(test_def["title"], func)
            except Exception as e:
                print(f"  {C.RED}\u52a0\u8f7d\u6d4b\u8bd5\u6a21\u5757\u5931\u8d25: {e}{C.RESET}")
            completed += 1

        # 清理临时目录
        try:
            mod = _load_one_click()
            if hasattr(mod, "cleanup"):
                mod.cleanup()
        except Exception:
            pass

    # 运行 API 测试
    if include_api:
        print_progress_bar(completed, total_modules, label="\u5373\u5c06\u8fd0\u884c: API \u96c6\u6210\u6d4b\u8bd5")
        _run_api_tests(suite)
        completed += 1

    # 打印最终进度条
    print_progress_bar(total_modules, total_modules, label="\u5b8c\u6210")

    duration = time.time() - start_time

    # 打印详细汇总报告
    print_summary_table(suite, duration)
    print_failure_details(suite)

    # 简要状态
    print()
    if suite.failed == 0:
        print(f"  {C.GREEN}{C.BOLD}\u6240\u6709\u6d4b\u8bd5\u901a\u8fc7\uff01{C.RESET}")
    else:
        print(f"  {C.RED}{C.BOLD}\u5b58\u5728\u5931\u8d25\u7684\u6d4b\u8bd5\uff0c\u8bf7\u68c0\u67e5\u4e0a\u65b9\u8f93\u51fa\u3002{C.RESET}")
    print()

    return (0 if suite.failed == 0 else 1), duration


# ════════════════════════════════════════════════════════════
#  汇总报告打印
# ════════════════════════════════════════════════════════════
def print_summary_table(suite: TestSuite, duration: float) -> None:
    """打印汇总报告表格

    包含每个模块的通过/失败/耗时统计，以及总计和通过率。
    """
    total = suite.passed + suite.failed
    rate = (suite.passed / total * 100) if total > 0 else 0

    print()
    print(f"  {C.CYAN}\u2554{_H * 62}\u2557{C.RESET}")
    print(f"  {C.CYAN}\u2551{C.RESET}  {C.BOLD}\u6d4b\u8bd5\u7ed3\u679c\u6c47\u603b\u62a5\u544a{C.RESET}"
          f"{'':>46}  {C.CYAN}\u2551{C.RESET}")
    print(f"  {C.CYAN}\u2560{_H * 62}\u2563{C.RESET}")

    # 表头（中文列名需定义为变量，避免 f-string 表达式中出现反斜杠转义）
    _hdr_mod = "\u6a21\u5757"    # 模块
    _hdr_pass = "\u901a\u8fc7"   # 通过
    _hdr_fail = "\u5931\u8d25"   # 失败
    _hdr_time = "\u8017\u65f6"   # 耗时
    header = f"  {_hdr_mod:<28}{_hdr_pass:>6}{_hdr_fail:>6}{_hdr_time:>10}"
    print(f"  {C.CYAN}\u2551{C.RESET}{C.BOLD}{header}{C.RESET}  {C.CYAN}\u2551{C.RESET}")
    print(f"  {C.CYAN}\u2551{C.RESET}  {_DASH * 58}  {C.CYAN}\u2551{C.RESET}")

    # 各模块统计
    for stat in suite.module_stats:
        name_display = stat["name"][:26]
        name_padded = _pad_right(name_display, 28)
        p = stat["passed"]
        f = stat["failed"]
        p_plain = f"{p:>6}"
        f_plain = f"{f:>6}"
        d_plain = f"{stat['duration']:.2f}s".rjust(10)
        if f > 0:
            f_colored = f"{C.RED}{f_plain}{C.RESET}"
        else:
            f_colored = f"{C.GREEN}{f_plain}{C.RESET}"
        line_colored = (f"  {name_padded}"
                        f"{C.GREEN}{p_plain}{C.RESET}"
                        f"{f_colored}"
                        f"{C.YELLOW}{d_plain}{C.RESET}")
        print(f"  {C.CYAN}\u2551{C.RESET}{line_colored}  {C.CYAN}\u2551{C.RESET}")

    # 分隔线
    print(f"  {C.CYAN}\u2560{_H * 62}\u2563{C.RESET}")

    # 总计行
    _total_label = "\u603b\u8ba1"  # 总计
    total_p = f"{suite.passed:>6}"
    total_f = f"{suite.failed:>6}"
    total_d = f"{duration:.2f}s"
    total_d_str = f"{total_d:>10}"
    total_line = (f"  {_pad_right(_total_label, 28)}"
                  f"{C.BOLD}{C.GREEN}{total_p}{C.RESET}"
                  f"{C.BOLD}{C.RED if suite.failed else C.GREEN}{total_f}{C.RESET}"
                  f"{C.BOLD}{C.YELLOW}{total_d_str}{C.RESET}")
    print(f"  {C.CYAN}\u2551{C.RESET}{total_line}  {C.CYAN}\u2551{C.RESET}")

    # 通过率
    _rate_label = f"  \u901a\u8fc7\u7387: {rate:.1f}%"
    rate_padded = _pad_right(_rate_label, 58)
    print(f"  {C.CYAN}\u2551{C.RESET}{C.BOLD}{rate_padded}{C.RESET}  {C.CYAN}\u2551{C.RESET}")

    # 状态
    all_pass = suite.failed == 0
    status_color = C.GREEN if all_pass else C.RED
    status_text = "\u5168\u90e8\u901a\u8fc7" if all_pass else "\u5b58\u5728\u5931\u8d25"
    _status_label = f"  \u72b6\u6001: {status_text}"
    status_padded = _pad_right(_status_label, 58)
    print(f"  {C.CYAN}\u2551{C.RESET}{status_color}{C.BOLD}{status_padded}{C.RESET}  {C.CYAN}\u2551{C.RESET}")

    print(f"  {C.CYAN}\u255a{_H * 62}\u255d{C.RESET}")


def print_failure_details(suite: TestSuite) -> None:
    """打印失败测试的详细信息

    遍历所有检查结果，对失败的项打印模块名、描述和错误详情。
    """
    failures = [r for r in suite.results if not r["passed"]]
    if not failures:
        return

    _h62 = _H * 62
    _d58 = _DASH * 58
    print()
    print(f"  {C.RED}{_TL}{_h62}{_TR}{C.RESET}")
    print(f"  {C.RED}{_V}{C.RESET}  {C.BOLD}\u5931\u8d25\u6d4b\u8bd5\u8be6\u60c5{C.RESET}"
          f"{'':>46}  {C.RED}{_V}{C.RESET}")
    print(f"  {C.RED}{_ML}{_h62}{_MR}{C.RESET}")

    for i, fail in enumerate(failures):
        module = fail["module"]
        desc = fail["description"]
        detail = fail["detail"]

        # 模块名和描述
        header = f"  {C.RED}\u2717{C.RESET} [{module}] {desc}"
        print(f"  {C.RED}{_V}{C.RESET}{header}")
        # 截断过长的详情
        if detail:
            detail_lines = detail.split("\n")
            for line in detail_lines[:5]:  # 最多显示5行详情
                if line.strip():
                    print(f"  {C.RED}{_V}{C.RESET}    {C.DIM}{line[:80]}{C.RESET}")
            if len(detail_lines) > 5:
                print(f"  {C.RED}{_V}{C.RESET}    {C.DIM}... ({len(detail_lines) - 5} \u884c\u7701\u7565){C.RESET}")

        # 模块间分隔
        if i < len(failures) - 1:
            print(f"  {C.RED}{_V}{C.RESET}  {_d58}")

    print(f"  {C.RED}{_BL}{_h62}{_BR}{C.RESET}")


# ════════════════════════════════════════════════════════════
#  交互式菜单循环
# ════════════════════════════════════════════════════════════
def interactive_loop() -> int:
    """交互式菜单主循环

    显示菜单、读取用户输入、执行对应测试模块。
    返回退出码（0=正常退出）。
    """
    while True:
        print_banner()
        print_menu()

        try:
            choice = input(f"  {C.BOLD}{C.CYAN}\u8bf7\u9009\u62e9 [0-9]: {C.RESET}").strip()
        except (EOFError, KeyboardInterrupt):
            print(f"\n  {C.YELLOW}\u5df2\u9000\u51fa\u3002{C.RESET}")
            return 0

        # 查找菜单项
        menu_map = {num: key for num, key, _ in MENU_ITEMS}
        if choice not in menu_map:
            print(f"\n  {C.RED}\u65e0\u6548\u9009\u62e9\uff0c\u8bf7\u8f93\u5165 0-9 \u7684\u6570\u5b57\u3002{C.RESET}")
            print(f"\n  {C.DIM}\u6309 Enter \u952e\u7ee7\u7eed...{C.RESET}")
            try:
                input()
            except (EOFError, KeyboardInterrupt):
                pass
            continue

        menu_key = menu_map[choice]

        # 退出
        if menu_key == "exit":
            print(f"\n  {C.YELLOW}{C.BOLD}\u518d\u89c1\uff01{C.RESET}")
            print()
            return 0

        # 运行选中的测试模块
        selected_label = next(
            (lbl for num, _, lbl in MENU_ITEMS if num == choice), menu_key
        )
        print(f"\n  {C.BOLD}{C.BLUE}\u5f00\u59cb\u8fd0\u884c: {selected_label}{C.RESET}")

        try:
            run_by_menu_key(menu_key)
        except Exception as e:
            print(f"\n  {C.RED}{C.BOLD}\u8fd0\u884c\u8fc7\u7a0b\u4e2d\u53d1\u751f\u5f02\u5e38:{C.RESET}")
            print(f"  {C.RED}{type(e).__name__}: {e}{C.RESET}")
            traceback.print_exc()

        # 等待用户确认后返回菜单
        print(f"  {C.DIM}\u6309 Enter \u952e\u8fd4\u56de\u83dc\u5355...{C.RESET}")
        try:
            input()
        except (EOFError, KeyboardInterrupt):
            print(f"\n  {C.YELLOW}\u5df2\u9000\u51fa\u3002{C.RESET}")
            return 0


# ════════════════════════════════════════════════════════════
#  命令行参数解析与主函数
# ════════════════════════════════════════════════════════════
def main() -> int:
    """主函数：解析命令行参数并执行对应操作

    支持的参数：
      --all             : 非交互式运行全部测试
      --module=NAME     : 非交互式运行指定模块
      (无参数)           : 启动交互式菜单

    返回:
        0 表示全部通过，1 表示存在失败或错误
    """
    parser = argparse.ArgumentParser(
        description="BrainaryMAS \u4ea4\u4e92\u5f0f CLI \u6d4b\u8bd5\u8fd0\u884c\u5668",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
\u793a\u4f8b:
  python -m brainary_mas.cli.test_runner                  # \u4ea4\u4e92\u5f0f\u83dc\u5355
  python -m brainary_mas.cli.test_runner --all             # \u8fd0\u884c\u5168\u90e8\u6d4b\u8bd5
  python -m brainary_mas.cli.test_runner --module=dialogue # \u8fd0\u884c\u5bf9\u8bdd\u6d41\u7a0b\u6d4b\u8bd5
  python -m brainary_mas.cli.test_runner --module=api      # \u8fd0\u884c API \u96c6\u6210\u6d4b\u8bd5

\u53ef\u7528\u6a21\u5757: all, dialogue, memory, quest, gossip, boundary, origin, referral, api
""",
    )
    parser.add_argument(
        "--all", action="store_true",
        help="\u975e\u4ea4\u4e92\u5f0f\u8fd0\u884c\u5168\u90e8\u6d4b\u8bd5",
    )
    parser.add_argument(
        "--module", type=str, default=None,
        help="\u975e\u4ea4\u4e92\u5f0f\u8fd0\u884c\u6307\u5b9a\u6a21\u5757 "
             "(all/dialogue/memory/quest/gossip/boundary/origin/referral/api)",
    )

    args = parser.parse_args()

    # --all 模式
    if args.all:
        _d50 = _DASH * 50
        print(f"\n  {C.BOLD}{C.CYAN}\u8fd0\u884c\u5168\u90e8\u6d4b\u8bd5\uff08\u975e\u4ea4\u4e92\u5f0f\uff09{C.RESET}")
        print(f"  {C.DIM}{_d50}{C.RESET}")
        exit_code, _ = run_by_menu_key("all")
        return exit_code

    # --module 模式
    if args.module is not None:
        module_name = args.module.strip().lower()
        if module_name not in VALID_CLI_MODULES:
            print(f"\n  {C.RED}\u9519\u8bef: \u672a\u77e5\u6a21\u5757 '{module_name}'{C.RESET}")
            print(f"  {C.YELLOW}\u53ef\u7528\u6a21\u5757: {', '.join(VALID_CLI_MODULES)}{C.RESET}")
            return 1

        _d50 = _DASH * 50
        print(f"\n  {C.BOLD}{C.CYAN}\u8fd0\u884c\u6a21\u5757: {module_name}{C.RESET}")
        print(f"  {C.DIM}{_d50}{C.RESET}")
        exit_code, _ = run_by_menu_key(module_name)
        return exit_code

    # 交互式模式
    return interactive_loop()


if __name__ == "__main__":
    sys.exit(main())
