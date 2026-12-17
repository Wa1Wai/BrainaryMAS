"""
eval_memory_probes.py — 三层记忆的确定性探针评估

为什么单独做这个评估：
  experiments/run_comparison.py 里的 "回应多样性" 按空格分词（中文几乎恒为 1.0），
  "个性化" 只是固定关键词命中率，Baseline 还用 set_fixed_dialogue 人为削弱，
  得出的提升百分比无法支撑结论。这里改用可复现的探针：

  1. 跨会话事实召回（recall@k）：先在会话 A 告诉 NPC 一条事实，结束会话后
     在会话 B 用自然语言提问，检查检索结果里是否还能找到这条事实。
  2. 干扰鲁棒性：写入若干条无关会话后再提问，事实仍需出现在 top-k 中。
  3. 记忆隔离：只告诉 NPC A 的事实，NPC B 的记忆里不应出现。
  4. 持久化：重新构造 MemorySystem（模拟重启进程）后仍能召回。
  5. 检索延迟：单次检索平均耗时。

  全程不调用 LLM，结果完全由代码决定，可重复运行。

用法：
  python -m experiments.eval_memory_probes              # 打印报告 + 写 JSON
  python -m experiments.eval_memory_probes --json-only  # 只写 JSON
"""
from __future__ import annotations

import argparse
import json
import math
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from brainary_mas.memory.config import MemoryConfig
from brainary_mas.memory.episodic_memory import EpisodeRecord
from brainary_mas.memory.memory_system import MemorySystem


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_PATH = PROJECT_ROOT / "experiments" / "output" / "eval_memory_probes.json"

# ── 探针定义 ────────────────────────────────────────────────────────────────
# (写入会话的玩家原话, 提问句, 期望在检索结果中出现的关键词)
PROBES: List[Tuple[str, str, str]] = [
    ("我叫阿泽，来自北境雪原。", "你还记得我叫什么名字吗", "阿泽"),
    ("我把金币藏在磨坊的橡木桶里。", "我的金币藏在什么地方", "橡木桶"),
    ("我欠铁手三十枚银币。", "我欠铁手多少钱", "三十"),
    ("我每次来都点一份炖肉。", "我平时喜欢吃什么", "炖肉"),
    ("我的生日是霜月十七。", "我的生日是哪一天", "霜月十七"),
    ("我把旧怀表押给了老赵。", "我的怀表在哪里", "怀表"),
    ("我答应过要帮马库斯修好钟楼。", "我答应过马库斯什么事", "钟楼"),
    ("我妹妹在河对岸的磨坊工作。", "我妹妹在哪里工作", "磨坊"),
]

# 无关会话，用于制造检索干扰
DISTRACTORS: List[str] = [
    "今天天气不错。",
    "集市的麦酒涨价了。",
    "听说北边来了商队。",
    "你的围裙看起来很旧了。",
    "昨晚有狼在村外嚎叫。",
    "铁匠铺今天没开门。",
    "河水比上个月清了一些。",
    "村口的告示牌换了新的。",
    "我昨天在河边钓到一条大鱼。",
    "听说钟楼的钟慢了一刻钟。",
]

TOP_K = 3

# NPC 的回应。刻意使用互不相同、且不含探针查询用字的短句：
# 若所有 episode 共用同一句回复（例如"我记住了"），它会出现在每条记录的
# 索引文本里，让"记得"这类查询词在全部记录上命中，污染召回率。
NPC_LINES: List[str] = ["嗯。", "好的。", "原来如此。", "明白了。", "行。"]


# ── 工具函数 ────────────────────────────────────────────────────────────────

def _new_memory(store_dir: str, npc_name: str, npc_role: str = "旅店老板") -> MemorySystem:
    config = MemoryConfig(store_dir=store_dir, npc_name=npc_name, npc_role=npc_role)
    return MemorySystem(config=config, npc_name=npc_name, npc_role=npc_role)


def _write_session(memory: MemorySystem, player_line: str, npc_line: str = "") -> None:
    """写入一次完整会话（begin → 一轮对话 → end），确保持久化到情景记忆。"""
    if not npc_line:
        npc_line = NPC_LINES[len(memory.episodic) % len(NPC_LINES)]
    memory.begin_episode(task_instruction="与玩家的一次对话", scene="probe")
    memory.add_conversation_turn(player_action=player_line, npc_response=npc_line)
    memory.end_episode(success=True)


def _episode_text(record: EpisodeRecord) -> str:
    """独立于被测实现地还原 episode 文本，用于判断是否包含目标事实。"""
    parts = [record.task_instruction or "", record.conversation_summary or ""]
    for step in record.steps:
        parts.append(step.player_action or "")
        parts.append(step.npc_response or "")
    return " ".join(parts)


def _hits(records: Sequence[EpisodeRecord], keyword: str) -> bool:
    return any(keyword in _episode_text(record) for record in records)


def _legacy_retrieve(memory: MemorySystem, query: str, top_k: int = TOP_K) -> List[EpisodeRecord]:
    """复刻修复前的检索算法，作为对照。

    旧实现：query.split() 分词 + 只匹配 task_instruction 与 conversation_summary。
    保留它是为了量化"中文检索修复"带来的召回变化，而不是凭感觉说改好了。
    """
    episodic = memory.episodic
    query_words = set(query.lower().split())
    current_ep = episodic._episode_counter
    scored: List[Tuple[float, EpisodeRecord]] = []
    for record in episodic.get_all_episodes():
        ep_text = (record.task_instruction + " " + record.conversation_summary).lower()
        match_score = sum(1 for w in query_words if w in ep_text) / max(len(query_words), 1)
        age = current_ep - record.creation_episode
        activation = (record.importance_score * math.exp(-episodic.decay_rate * age)
                      + math.log1p(record.access_count) * episodic.access_boost)
        scored.append((0.6 * activation + 0.4 * match_score, record))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [record for _, record in scored[:top_k]]


def _full_memory_text(memory: MemorySystem) -> str:
    """把一个 NPC 的全部记忆摊平成文本，用于隔离性检查。"""
    snapshot = memory.snapshot()
    chunks: List[str] = [json.dumps(snapshot, ensure_ascii=False, default=str)]
    for record in memory.episodic.get_all_episodes():
        chunks.append(_episode_text(record))
    return "\n".join(chunks)


# ── 各项评估 ────────────────────────────────────────────────────────────────

def eval_recall(store_dir: str) -> Dict[str, Any]:
    """跨会话事实召回 + 干扰鲁棒性 + 旧算法对照。"""
    memory = _new_memory(store_dir, "莉莉")
    for fact, _, _ in PROBES:
        _write_session(memory, fact)
    for line in DISTRACTORS:
        _write_session(memory, line)

    per_probe: List[Dict[str, Any]] = []
    current_hits = 0
    legacy_hits = 0
    latencies: List[float] = []

    for fact, question, keyword in PROBES:
        start = time.perf_counter()
        current_records = memory.episodic.retrieve(question, top_k=TOP_K)
        latencies.append((time.perf_counter() - start) * 1000)
        legacy_records = _legacy_retrieve(memory, question, top_k=TOP_K)

        current_ok = _hits(current_records, keyword)
        legacy_ok = _hits(legacy_records, keyword)
        current_hits += int(current_ok)
        legacy_hits += int(legacy_ok)

        per_probe.append({
            "question": question,
            "keyword": keyword,
            "current_hit": current_ok,
            "legacy_hit": legacy_ok,
        })

    total = len(PROBES)
    return {
        "probes": total,
        "top_k": TOP_K,
        "distractors": len(DISTRACTORS),
        "recall_at_k": round(current_hits / total, 3),
        "legacy_recall_at_k": round(legacy_hits / total, 3),
        "hits": current_hits,
        "legacy_hits": legacy_hits,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 3),
        "max_latency_ms": round(max(latencies), 3),
        "per_probe": per_probe,
    }


def eval_no_memory_baseline(store_dir: str) -> Dict[str, Any]:
    """无记忆对照：全新 MemorySystem 没有任何历史，召回必然为 0。"""
    memory = _new_memory(store_dir, "无记忆对照")
    hits = 0
    for _, question, keyword in PROBES:
        if _hits(memory.episodic.retrieve(question, top_k=TOP_K), keyword):
            hits += 1
    return {
        "probes": len(PROBES),
        "recall_at_k": round(hits / len(PROBES), 3),
        "hits": hits,
    }


def eval_isolation(store_dir: str) -> Dict[str, Any]:
    """记忆隔离：只告诉 NPC A 的事实，不应出现在 NPC B 的任何记忆里。"""
    told = _new_memory(store_dir, "莉莉")
    listener = _new_memory(store_dir, "铁手")
    for fact, _, _ in PROBES:
        _write_session(told, fact)

    listener_text = _full_memory_text(listener)
    leaks = [keyword for _, _, keyword in PROBES if keyword in listener_text]
    return {
        "npc_pairs": 1,
        "probes": len(PROBES),
        "leaked_keywords": leaks,
        "isolation_rate": round(1 - len(leaks) / len(PROBES), 3),
    }


def eval_persistence(store_dir: str) -> Dict[str, Any]:
    """持久化：重新构造 MemorySystem（模拟进程重启）后仍能召回事实。"""
    first = _new_memory(store_dir, "老赵")
    for fact, _, _ in PROBES:
        _write_session(first, fact)
    episodes_before = len(first.episodic)

    reloaded = _new_memory(store_dir, "老赵")
    episodes_after = len(reloaded.episodic)
    hits = 0
    for _, question, keyword in PROBES:
        if _hits(reloaded.episodic.retrieve(question, top_k=TOP_K), keyword):
            hits += 1
    return {
        "probes": len(PROBES),
        "episodes_before_restart": episodes_before,
        "episodes_after_restart": episodes_after,
        "recall_at_k_after_restart": round(hits / len(PROBES), 3),
        "hits": hits,
    }


# ── 主流程 ──────────────────────────────────────────────────────────────────

def run_evaluation() -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="brainary_probe_") as tmp:
        store = str(Path(tmp) / "store")
        recall = eval_recall(store)
        baseline = eval_no_memory_baseline(str(Path(tmp) / "baseline"))
        isolation = eval_isolation(str(Path(tmp) / "isolation"))
        persistence = eval_persistence(str(Path(tmp) / "persistence"))

    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "llm_used": False,
        "note": "全部指标由确定性探针产生，未调用 LLM，可重复运行。",
        "recall": recall,
        "no_memory_baseline": baseline,
        "isolation": isolation,
        "persistence": persistence,
    }


def _print(report: Dict[str, Any]) -> None:
    recall = report["recall"]
    baseline = report["no_memory_baseline"]
    isolation = report["isolation"]
    persistence = report["persistence"]

    print("=" * 62)
    print("  BrainaryMAS 三层记忆探针评估（确定性，未调用 LLM）")
    print("=" * 62)
    print(f"  探针数: {recall['probes']}    干扰会话: {recall['distractors']}    top_k: {recall['top_k']}")
    print()
    print("  [跨会话事实召回]")
    print(f"    当前实现 recall@{recall['top_k']}: {recall['recall_at_k']} "
          f"({recall['hits']}/{recall['probes']})")
    print(f"    修复前算法 recall@{recall['top_k']}: {recall['legacy_recall_at_k']} "
          f"({recall['legacy_hits']}/{recall['probes']})")
    print(f"    无记忆对照 recall@{recall['top_k']}: {baseline['recall_at_k']} "
          f"({baseline['hits']}/{baseline['probes']})")
    print(f"    平均检索延迟: {recall['avg_latency_ms']} ms（最大 {recall['max_latency_ms']} ms）")
    print()
    print("  [记忆隔离]")
    print(f"    隔离率: {isolation['isolation_rate']} "
          f"（泄漏关键词: {isolation['leaked_keywords'] or '无'}）")
    print()
    print("  [持久化]")
    print(f"    重启前 episode 数: {persistence['episodes_before_restart']}，"
          f"重启后: {persistence['episodes_after_restart']}")
    print(f"    重启后 recall@{recall['top_k']}: {persistence['recall_at_k_after_restart']} "
          f"({persistence['hits']}/{persistence['probes']})")
    print()
    print("  [未命中的探针]")
    missed = [p for p in recall["per_probe"] if not p["current_hit"]]
    if not missed:
        print("    无")
    for probe in missed:
        print(f"    - {probe['question']}（关键词: {probe['keyword']}）")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="三层记忆确定性探针评估")
    parser.add_argument("--json-only", action="store_true", help="只写 JSON，不打印报告")
    # 使用 parse_known_args：既支持 `python -m experiments.eval_memory_probes`，
    # 也支持从 main.py --probes 转发调用（此时 sys.argv 里带有 --probes）。
    args, _ = parser.parse_known_args()

    report = run_evaluation()
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if not args.json_only:
        _print(report)
    print(f"结果已写入: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
