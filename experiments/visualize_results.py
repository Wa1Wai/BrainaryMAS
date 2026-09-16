"""
visualize_results.py — 实验结果可视化

生成对比图表，展示 Brainary 记忆系统带来的提升。
需要安装 matplotlib。
"""
import json
import os
from typing import Any, Dict, List


def load_results(path: str = "experiments/output/experiment_results.json") -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


from experiments.run_comparison import ExperimentResult

def _dicts_to_results(data: list) -> list:
    """将dict列表转回ExperimentResult对象"""
    return [ExperimentResult(**d) for d in data]

def print_text_chart(results: Dict[str, Any]):
    """打印文字版的对比图表（无需 matplotlib）"""
    data = results.get("results", {})
    summary = results.get("summary", {})

    # 每轮交互的多样性变化
    print("=" * 60)
    print("  回应多样性变化（值越高 = 对话越丰富）")
    print("=" * 60)

    baseline_data = _dicts_to_results(data.get("baseline", []))
    brainary_data = _dicts_to_results(data.get("brainary", []))

    if baseline_data and brainary_data:
        # 按 NPC 分组
        npc_names = set(r.npc_name for r in baseline_data)
        for npc_name in sorted(npc_names):
            b_vals = [r.response_variety for r in baseline_data if r.npc_name == npc_name]
            br_vals = [r.response_variety for r in brainary_data if r.npc_name == npc_name]

            print(f"\n  [{npc_name}]")
            print(f"    Baseline: {sum(b_vals)/len(b_vals):.3f}  {'#' * int(sum(b_vals)/len(b_vals)*20)}")
            print(f"    Brainary: {sum(br_vals)/len(br_vals):.3f}  {'#' * int(sum(br_vals)/len(br_vals)*20)}")

    # 个性化得分对比
    print()
    print("=" * 60)
    print("  个性化得分（值越高 = 记忆运用越多）")
    print("=" * 60)

    if baseline_data and brainary_data:
        for npc_name in sorted(set(r.npc_name for r in baseline_data)):
            b_vals = [r.personalization for r in baseline_data if r.npc_name == npc_name]
            br_vals = [r.personalization for r in brainary_data if r.npc_name == npc_name]

            print(f"\n  [{npc_name}]")
            b_avg = sum(b_vals) / len(b_vals)
            br_avg = sum(br_vals) / len(br_vals)
            print(f"    Baseline: {b_avg:.3f}  {'#' * int(b_avg * 100)}")
            print(f"    Brainary: {br_avg:.3f}  {'#' * int(br_avg * 100)}")

    # 信任度演化
    print()
    print("=" * 60)
    print("  信任度演化（Brainary模式下 NPC对玩家的态度变化）")
    print("=" * 60)

    if brainary_data:
        for npc_name in sorted(set(r.npc_name for r in brainary_data)):
            br_vals = [(r.round, r.reputation_trust)
                       for r in brainary_data if r.npc_name == npc_name
                       and r.player_action == "谢谢你"]
            if br_vals:
                trust_values = [v[1] for v in br_vals]
                print(f"  [{npc_name}]: ", end="")
                for t in trust_values:
                    bar = "#" * max(1, int((t + 1) * 10))
                    print(f"[{t:.2f}]", end=" ")
                print()

    # 摘要
    print()
    print("=" * 60)
    print("  AB 对比摘要")
    print("=" * 60)

    for mode in ["baseline", "brainary"]:
        if mode in summary:
            d = summary[mode]
            label = "Baseline（无记忆）" if mode == "baseline" else "Brainary（三层记忆）"
            print(f"\n  [{label}]")
            for k, v in d.items():
                print(f"    {k}: {v}")

    if "improvement" in summary:
        print(f"\n  [Brainary 提升效果]")
        for k, v in summary["improvement"].items():
            print(f"    {k}: {v}")

    print()


def generate_chart_image(results: Dict[str, Any], output_path: str = "experiments/output/chart.png"):
    """生成图表图像（需要 matplotlib）"""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
    except ImportError:
        print("需要安装 matplotlib 才能生成图表图像：pip install matplotlib")
        return

    data = results.get("results", {})
    summary = results.get("summary", {})

    fig, axes = plt.subplots(2, 2, figsize=(12, 10))
    fig.suptitle("BrainaryMAS AB 对比实验结果", fontsize=16)

    # 1. 回应多样性对比
    ax1 = axes[0, 0]
    baseline_data = _dicts_to_results(data.get("baseline", []))
    brainary_data = _dicts_to_results(data.get("brainary", []))

    if baseline_data and brainary_data:
        npc_names = sorted(set(r.npc_name for r in baseline_data))
        x = np.arange(len(npc_names))
        width = 0.35

        b_means = [np.mean([r.response_variety for r in baseline_data if r.npc_name == n]) for n in npc_names]
        br_means = [np.mean([r.response_variety for r in brainary_data if r.npc_name == n]) for n in npc_names]

        ax1.bar(x - width/2, b_means, width, label="Baseline", color="#FF6B6B")
        ax1.bar(x + width/2, br_means, width, label="Brainary", color="#4ECDC4")
        ax1.set_xticks(x)
        ax1.set_xticklabels(npc_names)
        ax1.set_ylabel("回应多样性")
        ax1.set_title("回应多样性对比")
        ax1.legend()

    # 2. 个性化得分对比
    ax2 = axes[0, 1]
    if baseline_data and brainary_data:
        b_pers = [np.mean([r.personalization for r in baseline_data if r.npc_name == n]) for n in npc_names]
        br_pers = [np.mean([r.personalization for r in brainary_data if r.npc_name == n]) for n in npc_names]

        ax2.bar(x - width/2, b_pers, width, label="Baseline", color="#FF6B6B")
        ax2.bar(x + width/2, br_pers, width, label="Brainary", color="#4ECDC4")
        ax2.set_xticks(x)
        ax2.set_xticklabels(npc_names)
        ax2.set_ylabel("个性化得分")
        ax2.set_title("个性化程度对比")
        ax2.legend()

    # 3. 信任度演化
    ax3 = axes[1, 0]
    if brainary_data:
        for npc_name in npc_names:
            br_trust = [(r.round, r.reputation_trust)
                        for r in brainary_data if r.npc_name == npc_name]
            if br_trust:
                rounds = sorted(set(r[0] for r in br_trust))
                trust_by_round = []
                for r in rounds:
                    vals = [v[1] for v in br_trust if v[0] == r]
                    trust_by_round.append(np.mean(vals))
                ax3.plot(range(len(trust_by_round)), trust_by_round, marker="o", label=npc_name)
        ax3.set_xlabel("对话轮次")
        ax3.set_ylabel("信任度")
        ax3.set_title("Brainary 模式下 NPC 信任度演化")
        ax3.legend()

    # 4. 摘要文本
    ax4 = axes[1, 1]
    ax4.axis("off")
    summary_text = "AB 对比摘要\n\n"
    for mode in ["baseline", "brainary"]:
        if mode in summary:
            label = "Baseline(无记忆)" if mode == "baseline" else "Brainary(有记忆)"
            summary_text += f"[{label}]\n"
            for k, v in summary[mode].items():
                summary_text += f"  {k}: {v}\n"
            summary_text += "\n"
    if "improvement" in summary:
        summary_text += "[Brainary提升]\n"
        for k, v in summary["improvement"].items():
            summary_text += f"  {k}: {v}\n"
    ax4.text(0.1, 0.5, summary_text, fontsize=10, verticalalignment="center",
             fontfamily="monospace")

    plt.tight_layout()
    plt.savefig(output_path, dpi=150, bbox_inches="tight")
    print(f"图表已保存到: {output_path}")


if __name__ == "__main__":
    results = load_results()
    print_text_chart(results)
    generate_chart_image(results)
