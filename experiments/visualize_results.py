"""
visualize_results.py — 对照实验结果可视化

读取 ``experiments/output/experiment_results.json``（由 ``run_comparison.py`` 生成），
打印文字版对比，并可选生成 PNG 图表（需要 matplotlib）。

旧版本依赖已被移除的 ``ExperimentResult`` 数据类，且图表画的是不可靠的
"回应多样性 / 个性化"指标；现在改为与新实验一致的指标：跨会话事实召回、
响应延迟、情景记忆条数。

用法：
  python main.py --experiment      # 先生成结果
  python main.py --visualize       # 再可视化
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = PROJECT_ROOT / "experiments" / "output" / "experiment_results.json"
DEFAULT_CHART = PROJECT_ROOT / "experiments" / "output" / "chart.png"


def load_results(path: Path = DEFAULT_PATH) -> Dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(
            f"找不到实验结果：{path}\n请先运行：python main.py --experiment"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def _bar(value: float, scale: float = 20.0) -> str:
    return "#" * max(0, int(value * scale))


def print_text_chart(report: Dict[str, Any]) -> None:
    """打印文字版对比（无需 matplotlib）。"""
    print("=" * 62)
    print("  BrainaryMAS 端到端记忆对照实验")
    print("=" * 62)
    print(f"  生成时间: {report.get('generated_at', '未知')}")
    print(f"  LLM: {'开启' if report.get('llm_used') else '关闭（确定性）'}")
    print(f"  探针数: {report.get('probes', '?')}")
    print()

    for key, label in (("baseline", "Baseline（无记忆）"), ("brainary", "Brainary（三层记忆）")):
        data = report.get(key)
        if not data:
            continue
        print(f"  [{label}]")
        print(f"    跨会话事实召回: {data['fact_recall']} "
              f"({data['hits']}/{data['probes']})  {_bar(data['fact_recall'])}")
        print(f"    平均响应延迟: {data['avg_latency_ms']} ms（最大 {data['max_latency_ms']} ms）")
        print(f"    情景记忆总数: {data['episodic_count_total']}")
        missed = [r for r in data.get("records", []) if not r["hit"]]
        if missed:
            print("    未命中:")
            for r in missed:
                print(f"      - [{r['npc']}] {r['question']}（关键词: {r['keyword']}）")
                print(f"        回复: {r['reply'][:60]}")
        print()

    comparison = report.get("comparison", {})
    if comparison:
        print("  [对比]")
        print(f"    事实召回提升: {comparison.get('fact_recall_delta', 0):+.3f}")
        print(f"    延迟变化: {comparison.get('latency_delta_ms', 0):+.2f} ms")
    print()


def generate_chart_image(report: Dict[str, Any], output_path: Path = DEFAULT_CHART) -> None:
    """生成对比图表（需要 matplotlib）。"""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("需要安装 matplotlib 才能生成图表：pip install matplotlib")
        return

    baseline = report.get("baseline", {})
    brainary = report.get("brainary", {})
    if not baseline or not brainary:
        print("结果不完整，跳过图表生成。")
        return

    fig, axes = plt.subplots(1, 3, figsize=(15, 5))
    fig.suptitle("BrainaryMAS 端到端记忆对照实验", fontsize=15)

    labels = ["Baseline", "Brainary"]
    colors = ["#FF6B6B", "#4ECDC4"]

    # 1. 跨会话事实召回
    ax = axes[0]
    values = [baseline["fact_recall"], brainary["fact_recall"]]
    ax.bar(labels, values, color=colors)
    for i, v in enumerate(values):
        ax.text(i, v + 0.02, f"{v:.3f}", ha="center")
    ax.set_ylim(0, 1.1)
    ax.set_ylabel("recall")
    ax.set_title("跨会话事实召回")

    # 2. 平均响应延迟
    ax = axes[1]
    values = [baseline["avg_latency_ms"], brainary["avg_latency_ms"]]
    ax.bar(labels, values, color=colors)
    for i, v in enumerate(values):
        ax.text(i, v + max(values) * 0.02, f"{v:.2f} ms", ha="center")
    ax.set_ylabel("ms")
    ax.set_title("平均响应延迟")

    # 3. 情景记忆条数
    ax = axes[2]
    values = [baseline["episodic_count_total"], brainary["episodic_count_total"]]
    ax.bar(labels, values, color=colors)
    for i, v in enumerate(values):
        ax.text(i, v + max(values) * 0.02, str(v), ha="center")
    ax.set_ylabel("episodes")
    ax.set_title("情景记忆条数")

    plt.tight_layout()
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(output_path, dpi=150, bbox_inches="tight")
    print(f"图表已保存到: {output_path}")


if __name__ == "__main__":
    data = load_results()
    print_text_chart(data)
    generate_chart_image(data)
