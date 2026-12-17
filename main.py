#!/usr/bin/env python3
"""
BrainaryMAS

Usage:
  python main.py              交互式游戏模式（加载已有存档）
  python main.py --new        清空记忆，全新开始
  python main.py --auto       自动演示模式
  python main.py --api         启动HTTP API服务（端口8080）
  python main.py --api --debug 启动API服务 + CLI实时调试面板（服务器后台运行，面板前台显示）
  python main.py --monitor     仅启动CLI调试面板（连接已运行的服务器）
  python main.py --test        启动CLI交互式测试运行器
  python main.py --test --all  非交互式运行全部测试
  python main.py --probes      运行确定性记忆探针评估（不调用 LLM）
  python main.py --experiment  运行端到端记忆对照实验（Baseline vs Brainary）
  python main.py --experiment3 生成实验三运行日志（多智能体编排）
  python main.py --visualize   可视化最近一次对照实验结果
"""
import sys
import os
import time
import threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _get_port():
    """从命令行参数解析端口号"""
    port = 8080
    for a in sys.argv:
        if a.startswith("--port="):
            port = int(a.split("=")[1])
    return port


def _start_server_background(port: int) -> threading.Thread:
    """在后台线程启动 API 服务器"""
    from brainary_mas.api_server import run_server
    server_thread = threading.Thread(
        target=run_server,
        args=(port,),
        daemon=True,
    )
    server_thread.start()
    # 等待服务器启动
    time.sleep(2)
    return server_thread


def main():
    # ── 测试模式 ──────────────────────────────────────────────────────
    if "--test" in sys.argv:
        from brainary_mas.cli.test_runner import main as test_main
        test_main()
        return

    # ── 评估与实验入口 ────────────────────────────────────────────────
    # 早期版本缺少这些参数，run_all_tests.py 却调用了 --experiment / --experiment3，
    # 调用会落到交互模式并卡住。
    if "--probes" in sys.argv:
        from experiments.eval_memory_probes import main as probes_main
        probes_main()
        return

    if "--experiment" in sys.argv:
        from experiments.run_comparison import run_experiment
        run_experiment(use_llm="--llm" in sys.argv)
        return

    if "--experiment3" in sys.argv:
        from experiments.experiment3_core import run_experiment3
        run_experiment3()
        return

    if "--visualize" in sys.argv:
        from experiments.visualize_results import generate_chart_image, load_results, print_text_chart
        results = load_results()
        print_text_chart(results)
        generate_chart_image(results)
        return

    # ── 仅调试面板模式（连接已运行的服务器） ──────────────────────────
    if "--monitor" in sys.argv:
        from brainary_mas.cli.debug_dashboard import main as dashboard_main
        dashboard_main()
        return

    # ── API 服务模式 ──────────────────────────────────────────────────
    if "--api" in sys.argv:
        port = _get_port()

        # --debug 模式：后台启动 API 服务，前台运行 CLI 调试面板
        if "--debug" in sys.argv:
            print(f"  [调试模式] 正在后台启动 API 服务器 (端口 {port})...")
            _start_server_background(port)
            print(f"  [调试模式] 服务器已启动，正在启动 CLI 调试面板...")
            time.sleep(0.5)

            from brainary_mas.cli.debug_dashboard import DebugDashboard
            dashboard = DebugDashboard(port=port, host="localhost", interval=2)
            try:
                dashboard.run()
            except KeyboardInterrupt:
                print("\n  [调试模式] 调试面板已退出，服务器将自动关闭。")
        else:
            from brainary_mas.api_server import run_server
            run_server(port=port)

    elif "--auto" in sys.argv:
        from brainary_mas.demo.game_runner import run_auto_demo
        sharing_mode = "realistic" if "--realistic" in sys.argv else "abstract"
        run_auto_demo(sharing_mode=sharing_mode)
    else:
        from brainary_mas.demo.game_runner import run_demo
        run_demo()


if __name__ == "__main__":
    main()
