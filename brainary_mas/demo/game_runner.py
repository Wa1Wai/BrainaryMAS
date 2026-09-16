"""
game_runner.py — "遗忘之村"交互式游戏主入口

纯命令行交互，演示多智能体 NPC 对话系统
支持 Brainary（有记忆）和 Baseline（无记忆）两种模式的对比。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List

from brainary_mas.demo.scenario import GameScenario
from brainary_mas.agent.gossip_protocol import GossipImportance


def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")


def print_header(title: str):
    print()
    print("=" * 60)
    print(f"  {title}")
    print("=" * 60)
    print()


def print_npc_info(npc_list: List[Dict[str, Any]]):
    print_header("遗忘之村 — NPC 列表")
    for i, npc in enumerate(npc_list, 1):
        print(f"  {i}. [{npc['title']}] {npc['name']}")
        print(f"     性格: {npc['personality']}")
        print(f"     开场白: {npc['greeting']}")
        print()


def choose_sharing_mode() -> str:
    """让玩家在开始游戏前选择信息共享方式"""
    print("  请选择 NPC 信息共享方式：")
    print("    1. abstract  抽象传播：社交网络内立即知道")
    print("    2. realistic 真实传播：近距离旁听，远距离延迟听说")
    print()
    choice = input("  共享模式 [1/2，默认2] > ").strip()
    if choice in ("1", "abstract", "抽象"):
        return "abstract"
    return "realistic"


def run_interactive(scenario: GameScenario):
    """运行交互式游戏循环"""
    npc_list = scenario.get_npc_list()
    print_npc_info(npc_list)

    print("  提示：输入 NPC 名字开始对话")
    print("  输入 'mode' 切换模式")
    print("  输入 'share' 切换信息共享方式")
    print("  输入 'quest' 查看当前任务线")
    print("  输入 'status' 查看村庄状态")
    print("  输入 'help' 查看帮助")
    print("  输入 'quit' 退出")
    print()

    while True:
        try:
            cmd = input("  > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n  再见！")
            break

        if not cmd:
            continue

        if cmd == "quit":
            # 结束所有对话
            scenario.manager.end_all_episodes()
            print("  再见，旅行者！")
            break

        elif cmd == "mode":
            if scenario.current_mode == "brainary":
                scenario.switch_mode("baseline")
                scenario.manager.end_all_episodes()
                print("  [系统] 切换到 Baseline 模式（NPC无记忆）")
            else:
                scenario.switch_mode("brainary")
                print("  [系统] 切换到 Brainary 模式（NPC有记忆）")

        elif cmd == "share":
            if scenario.sharing_mode == "abstract":
                scenario.switch_sharing_mode("realistic")
                print("  [系统] 切换到真实传播：近距离旁听，远距离延迟听说")
            else:
                scenario.switch_sharing_mode("abstract")
                print("  [系统] 切换到抽象传播：社交网络内立即知道")

        elif cmd == "status":
            print("\n" + scenario.get_village_report())

        elif cmd == "quest":
            print()
            print(scenario.quest.report())
            print()

        elif cmd == "help":
            print()
            print("  可用命令：")
            print("    <NPC名字>: 与NPC对话")
            print("    mode     : 切换 Brainary/Baseline 模式")
            print("    share    : 切换 abstract/realistic 信息共享方式")
            print("    quest    : 查看当前任务线")
            print("    status   : 查看村庄状态报告")
            print("    help     : 显示本帮助")
            print("    quit     : 退出游戏")
            print()
            print("  对话提示：")
            print("    可以试试说：任务、委托、帮忙修复工具、买绳索和松油、带来了材料")
            print()

        elif cmd in [n["name"] for n in npc_list] or cmd in [n["id"] for n in npc_list]:
            # 开始对话
            npc_name = cmd
            _run_conversation(scenario, npc_name)

        else:
            print(f"  未知命令: {cmd}")
            print("  输入 'help' 查看可用命令")


def _run_conversation(scenario: GameScenario, npc_name: str):
    """与指定 NPC 进行多轮对话"""
    clear_screen()
    npc_info = next((n for n in scenario.get_npc_list()
                     if n["name"] == npc_name or n["id"] == npc_name), None)

    if not npc_info:
        print(f"  找不到 NPC: {npc_name}")
        return

    mode_label = "Brainary记忆" if scenario.current_mode == "brainary" else "Baseline(无记忆)"
    print_header(f"与 [{npc_info['title']}] {npc_info['name']} 对话 [{mode_label}]")

    print(f"  {npc_info['greeting']}")
    print()
    print(f"  当前任务线: {scenario.quest.hint()}")
    print()
    print("  输入你的对话内容（输入 'back' 返回，'end' 结束对话）")
    print()

    while True:
        try:
            player_input = input(f"  你说 > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not player_input:
            continue

        if player_input == "back":
            scenario.end_conversation(npc_name)
            clear_screen()
            print_npc_info(scenario.get_npc_list())
            return

        if player_input == "end":
            scenario.end_conversation(npc_name)
            print(f"  对话结束。")
            break

        # 获取 NPC 回应
        response = scenario.talk_to(npc_name, player_input)
        print(f"  [{npc_info['name']}] {response}")
        notice = scenario.quest.consume_notice()
        if notice:
            print(f"  [任务] {notice}")
        print()


def _save_menu(project_root: Path) -> str:
    """存档管理菜单：返回选择的存档目录路径"""
    import shutil
    saves_dir = project_root / ".brainary_store" / "saves"
    saves_dir.mkdir(parents=True, exist_ok=True)

    # 列出已有存档
    existing = sorted([d.name for d in saves_dir.iterdir() if d.is_dir()], reverse=True)

    print()
    print("  ╔══════════════════════════════════════╗")
    print("  ║         BrainaryMAS 存档管理          ║")
    print("  ╠══════════════════════════════════════╣")
    if existing:
        latest = existing[0]
        print(f"  ║  1. 继续游戏（加载: {latest}） ║")
    else:
        print(f"  ║  1. 继续游戏（暂无存档）            ║")
    print("  ║  2. 新建存档                         ║")
    print("  ║  3. 加载存档                         ║")
    print("  ╚══════════════════════════════════════╝")
    print()

    choice = input("  选择 [1/2/3，默认1] > ").strip() or "1"

    if choice == "1" and existing:
        return str(saves_dir / latest)
    elif choice == "1":
        # No existing saves, create default
        name = "save_001"
        (saves_dir / name).mkdir(parents=True, exist_ok=True)
        return str(saves_dir / name)
    elif choice == "2":
        name = input("  存档名称（默认 save_001）> ").strip() or "save_001"
        # Sanitize name
        import re
        name = re.sub(r'[<>:"/\|?*]', '_', name)[:30]
        path = saves_dir / name
        if path.exists():
            overwrite = input(f"  存档 '{name}' 已存在，覆盖？[y/N] > ").strip().lower()
            if overwrite == "y":
                shutil.rmtree(path)
            else:
                return _save_menu(project_root)
        path.mkdir(parents=True, exist_ok=True)
        return str(path)
    elif choice == "3":
        if not existing:
            print("  没有已保存的存档。")
            return _save_menu(project_root)
        print()
        for i, name in enumerate(existing, 1):
            print(f"  {i}. {name}")
        print()
        pick = input("  选择存档序号 > ").strip()
        try:
            idx = int(pick) - 1
            if 0 <= idx < len(existing):
                return str(saves_dir / existing[idx])
        except:
            pass
        return _save_menu(project_root)
    else:
        return _save_menu(project_root)


def run_demo():
    """运行演示的快捷方式"""
    import shutil
    project_root = Path(__file__).resolve().parents[2]
    fresh = "--new" in sys.argv

    if fresh:
        store_path = project_root / ".brainary_store"
        if store_path.exists():
            shutil.rmtree(store_path)
            print("  记忆已清空，从零开始。")
        store_path.mkdir(parents=True, exist_ok=True)
    else:
        store_path = Path(_save_menu(project_root))

    store_path.mkdir(parents=True, exist_ok=True)
    sharing_mode = choose_sharing_mode()
    print(f"\n  存档: {store_path.name}" + (" (全新)" if fresh else ""))
    scenario = GameScenario(store_dir=str(store_path), sharing_mode=sharing_mode)

    print()
    print("  ╔══════════════════════════════════════════════╗")
    print("  ║                                              ║")
    print("  ║     BrainaryMAS                              ║")
    print("  ║     遗忘之村 — 多智能体NPC对话演示           ║")
    print("  ║                                              ║")
    print("  ║     基于脑启发层次化记忆的                    ║")
    print("  ║     游戏NPC对话系统                          ║")
    print("  ║                                              ║")
    print("  ╚══════════════════════════════════════════════╝")
    print()
    print("  当前模式: Brainary（NPC拥有三层记忆）")
    print(f"  信息共享: {'真实传播' if sharing_mode == 'realistic' else '抽象传播'}")
    print()

    run_interactive(scenario)


def run_auto_demo(sharing_mode: str = "abstract"):
    import shutil
    project_root = Path(__file__).resolve().parents[2]
    store_path = project_root / ".brainary_store"
    fresh = "--new" in sys.argv
    if fresh and store_path.exists():
        shutil.rmtree(store_path)
    store_path.mkdir(parents=True, exist_ok=True)
    import shutil, tempfile
    # 使用临时目录，避免加载之前实验留下的持久化数据
    store_dir = tempfile.mkdtemp(prefix='brainary_demo_')
    print(f'  [使用临时存储: {store_dir}]')
    """自动演示模式：模拟预设的交互序列"""
    import time

    scenario = GameScenario(store_dir=store_dir, use_llm=False, sharing_mode=sharing_mode)

    print_header("BrainaryMAS 自动演示")
    print(f"信息共享模式: {'真实传播' if sharing_mode == 'realistic' else '抽象传播'}")

    print("步骤1: 玩家首次访问村庄（Brainary模式）")
    print("-" * 50)

    npc_list = scenario.get_npc_list()
    for npc in npc_list:
        print(f"\n  拜访 [{npc['title']}] {npc['name']}:")
        # 开始对话
        scenario.manager.get_agent(npc["id"]).memory.begin_episode(
            task_instruction=f"与{npc['name']}初次见面"
        )
        response = scenario.talk_to(npc["name"], "你好")
        print(f"  玩家: 你好")
        print(f"  {npc['name']}: {response}")
        # 结束对话，保存到情景记忆，下次对话才能"记住"
        scenario.manager.get_agent(npc["id"]).memory.end_episode(success=True)
        time.sleep(0.5)

    print()
    print("步骤2: 玩家先找长老接任务")
    print("-" * 50)
    response = scenario.talk_to("马库斯", "有什么任务")
    print(f"  玩家: 有什么任务")
    print(f"  马库斯: {response}")
    scenario.manager.get_agent("marcus").memory.end_episode(success=True)
    time.sleep(0.5)

    print()
    print("步骤3: 按任务线找铁手")
    print("-" * 50)
    response = scenario.talk_to("铁手", "我来帮你修复工具")
    print(f"  玩家: 我来帮你修复工具")
    print(f"  铁手: {response}")
    scenario.manager.get_agent("iron_hand").memory.end_episode(success=True)
    time.sleep(0.5)

    print()
    print("步骤4: 去集市找老赵")
    print("-" * 50)
    response = scenario.talk_to("老赵", "我要买绳索和松油")
    print(f"  玩家: 我要买绳索和松油")
    print(f"  老赵: {response}")
    scenario.manager.get_agent("zhao").memory.end_episode(success=True)
    time.sleep(0.5)

    print()
    print("步骤5: 回去交付材料")
    print("-" * 50)
    response = scenario.talk_to("铁手", "我带来了绳索和松油")
    print(f"  玩家: 我带来了绳索和松油")
    print(f"  铁手: {response}")
    scenario.manager.get_agent("iron_hand").memory.end_episode(success=True)
    time.sleep(0.5)

    print()
    print("步骤6: 住宿支线")
    print("-" * 50)
    response = scenario.talk_to("莉莉", "我要住店")
    print(f"  玩家: 我要住店")
    print(f"  莉莉: {response}")
    response = scenario.talk_to("老赵", "莉莉让我确认干粮送到了吗")
    print(f"  玩家: 莉莉让我确认干粮送到了吗")
    print(f"  老赵: {response}")
    response = scenario.talk_to("莉莉", "老赵说干粮和热汤都齐了")
    print(f"  玩家: 老赵说干粮和热汤都齐了")
    print(f"  莉莉: {response}")
    scenario.manager.get_agent("lily").memory.end_episode(success=True)
    scenario.manager.get_agent("zhao").memory.end_episode(success=True)
    time.sleep(0.5)

    print()
    print("步骤7: 补给支线")
    print("-" * 50)
    response = scenario.talk_to("老赵", "我要买出村补给")
    print(f"  玩家: 我要买出村补给")
    print(f"  老赵: {response}")
    response = scenario.talk_to("马库斯", "出村走哪条路安全")
    print(f"  玩家: 出村走哪条路安全")
    print(f"  马库斯: {response}")
    response = scenario.talk_to("老赵", "按旧路给我配补给")
    print(f"  玩家: 按旧路给我配补给")
    print(f"  老赵: {response}")
    scenario.manager.get_agent("zhao").memory.end_episode(success=True)
    scenario.manager.get_agent("marcus").memory.end_episode(success=True)
    time.sleep(0.5)

    print()
    print("步骤8: 查看村庄记忆演化")
    print("-" * 50)
    print(scenario.get_village_report())
    time.sleep(0.5)

    print()
    print("步骤9: 切换到 Baseline 模式对比")
    print("-" * 50)
    scenario.switch_mode("baseline")
    scenario.manager.reset_all()
    # 重新创建场景
    scenario._setup_village()

    npc_list = scenario.get_npc_list()
    for npc in npc_list:
        response = scenario.talk_to(npc["name"], "你好")
        print(f"  [{npc['title']}] {npc['name']}: {response}")
        time.sleep(0.3)

    print()
    print("对比结论：")
    print("  Baseline模式: 每个NPC都说固定台词，玩家做过什么都不记得")
    print("  Brainary模式: NPC记住玩家的每个行为，对话动态演化")
    print()

    print("演示结束。运行 'python main.py' 进入交互模式")


if __name__ == "__main__":
    import sys
    if "--auto" in sys.argv:
        run_auto_demo()
    else:
        run_demo()
