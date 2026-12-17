#!/usr/bin/env python3
"""
test_one_click.py -- BrainaryMAS 综合一键测试脚本

测试内容：
  1. 正常对话流程（问候、交易、用餐、住宿）
  2. 边界情况（空输入、无效NPC、超长输入）
  3. 记忆系统（回忆、信任变化、情绪更新）
  4. 任务推进（完整任务流：长老 -> 铁匠 -> 商人 -> 铁匠）
  5. 八卦传播
  6. 来历检测（"我从山中来"应为玩家来历，而非NPC来历）
  7. 转介流程（"铁手让我来的"触发任务）

运行方式：python tests/test_one_click.py
"""
import os
import sys
import tempfile
import shutil

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# ── Windows 控制台 ANSI 颜色支持 ──
if sys.platform == "win32":
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)
    except Exception:
        pass


# ════════════════════════════════════════════════════════════
#  颜色常量
# ════════════════════════════════════════════════════════════
class C:
    GREEN = "\033[92m"
    RED = "\033[91m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    CYAN = "\033[96m"
    MAGENTA = "\033[95m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RESET = "\033[0m"


# ════════════════════════════════════════════════════════════
#  辅助函数
# ════════════════════════════════════════════════════════════
_tmpdirs = []


def create_scenario():
    """创建一个全新的 GameScenario 实例（使用临时目录、关闭LLM、抽象传播模式）"""
    from brainary_mas.demo.scenario import GameScenario
    tmpdir = tempfile.mkdtemp(prefix="brainary_test_")
    _tmpdirs.append(tmpdir)
    return GameScenario(store_dir=tmpdir, use_llm=False, sharing_mode="abstract")


def cleanup():
    """清理所有临时目录"""
    for d in _tmpdirs:
        try:
            shutil.rmtree(d, ignore_errors=True)
        except Exception:
            pass


# ════════════════════════════════════════════════════════════
#  测试套件
# ════════════════════════════════════════════════════════════
class TestSuite:
    """带彩色输出的测试套件"""

    def __init__(self):
        self.passed = 0
        self.failed = 0

    def section(self, title):
        """打印测试模块标题"""
        print()
        print(f"  {C.CYAN}{'━' * 60}{C.RESET}")
        print(f"  {C.BOLD}{C.CYAN}  {title}{C.RESET}")
        print(f"  {C.CYAN}{'━' * 60}{C.RESET}")

    def check(self, desc, condition, detail=""):
        """断言并打印结果"""
        if condition:
            self.passed += 1
            print(f"    {C.GREEN}✓{C.RESET} {desc}")
        else:
            self.failed += 1
            print(f"    {C.RED}✗{C.RESET} {desc}")
            if detail:
                for line in detail.split("\n"):
                    print(f"        {C.RED}{line}{C.RESET}")

    def assert_in(self, desc, needle, haystack):
        """断言 needle 在 haystack 中"""
        if isinstance(haystack, str):
            ok = needle in haystack
        elif isinstance(haystack, (list, tuple)):
            ok = needle in haystack
        else:
            ok = False
        if ok:
            self.check(desc, True)
        else:
            shown = str(haystack)[:150]
            self.check(desc, False, f"期望包含: '{needle}'\n实际内容: {shown}")

    def assert_not_in(self, desc, needle, haystack):
        """断言 needle 不在 haystack 中"""
        if isinstance(haystack, str):
            ok = needle not in haystack
        elif isinstance(haystack, (list, tuple)):
            ok = needle not in haystack
        else:
            ok = True
        if ok:
            self.check(desc, True)
        else:
            self.check(desc, False, f"期望不包含: '{needle}'\n实际内容: {str(haystack)[:150]}")

    def assert_equal(self, desc, actual, expected):
        """断言相等"""
        if actual == expected:
            self.check(desc, True)
        else:
            self.check(desc, False, f"期望: '{expected}'\n实际: '{actual}'")

    def assert_gt(self, desc, actual, threshold):
        """断言大于"""
        if actual > threshold:
            self.check(desc, True)
        else:
            self.check(desc, False, f"期望 > {threshold}\n实际: {actual}")

    def assert_true(self, desc, condition, detail=""):
        """断言为真"""
        self.check(desc, condition, detail)

    def run(self, name, func):
        """运行一个测试模块"""
        self.section(name)
        try:
            func(self)
        except Exception as e:
            self.failed += 1
            print(f"    {C.RED}✗ [异常] {type(e).__name__}: {e}{C.RESET}")
            import traceback
            traceback.print_exc()

    def summary(self):
        """打印汇总报告"""
        total = self.passed + self.failed
        rate = (self.passed / total * 100) if total > 0 else 0
        all_pass = self.failed == 0
        status_color = C.GREEN if all_pass else C.RED
        status_text = "全部通过" if all_pass else "存在失败"

        print()
        print(f"  {C.CYAN}╔{'═' * 60}╗{C.RESET}")
        print(f"  {C.CYAN}║{C.RESET}  {C.BOLD}测试结果汇总{C.RESET}{'':>38}  {C.CYAN}║{C.RESET}")
        print(f"  {C.CYAN}╠{'═' * 60}╣{C.RESET}")
        print(f"  {C.CYAN}║{C.RESET}  {C.GREEN}通过 (Passed): {self.passed:<42}{C.CYAN}║{C.RESET}")
        print(f"  {C.CYAN}║{C.RESET}  {C.RED if self.failed else C.GREEN}失败 (Failed): {self.failed:<43}{C.CYAN}║{C.RESET}")
        print(f"  {C.CYAN}║{C.RESET}  {C.YELLOW}总计 (Total):  {total:<43}{C.CYAN}║{C.RESET}")
        print(f"  {C.CYAN}║{C.RESET}  {C.BOLD}通过率: {rate:.1f}%{'':<43}{C.CYAN}║{C.RESET}")
        print(f"  {C.CYAN}║{C.RESET}{'':>60}  {C.CYAN}║{C.RESET}")
        print(f"  {C.CYAN}║{C.RESET}  {status_color}{C.BOLD}  状态: {status_text}{C.RESET}{'':>40}  {C.CYAN}║{C.RESET}")
        print(f"  {C.CYAN}╚{'═' * 60}╝{C.RESET}")
        return all_pass


# ════════════════════════════════════════════════════════════
#  测试模块 1: 正常对话流程
# ════════════════════════════════════════════════════════════
def test_normal_dialogue(suite):
    """测试正常对话流程：问候、交易、用餐、住宿"""
    scenario = create_scenario()

    # --- 问候每个 NPC ---
    npc_names = ["铁手", "莉莉", "老赵", "马库斯"]
    for name in npc_names:
        r = scenario.talk_to(name, "你好")
        suite.assert_true(f"问候 {name} - 返回非空", bool(r.get("reply", "")),
                          f"reply 为空")
        suite.assert_in(f"问候 {name} - 含有效回复", "，", r.get("reply", ""))

    # --- 交易（老赵） ---
    r = scenario.talk_to("老赵", "买东西")
    reply = r.get("reply", "")
    suite.assert_in("交易 - 提及商品", "药水", reply)
    suite.assert_in("交易 - 提及干粮", "干粮", reply)

    # --- 用餐（莉莉） ---
    r = scenario.talk_to("莉莉", "有什么吃的")
    reply = r.get("reply", "")
    suite.assert_true("用餐 - 含食物信息", any(k in reply for k in ("炖肉", "面包", "汤", "麦酒", "菜")),
                      f"未提及食物: {reply[:80]}")

    # --- 住宿（莉莉） ---
    r = scenario.talk_to("莉莉", "单人间多少钱")
    reply = r.get("reply", "")
    suite.assert_in("住宿 - 含价格信息", "10", reply)
    suite.assert_in("住宿 - 含房间类型", "单人间", reply)


# ════════════════════════════════════════════════════════════
#  测试模块 2: 边界情况
# ════════════════════════════════════════════════════════════
def test_boundary_cases(suite):
    """测试边界情况：空输入、无效NPC、超长输入"""
    scenario = create_scenario()

    # --- 空输入 ---
    r = scenario.talk_to("莉莉", "")
    suite.assert_true("空输入 - 不崩溃", isinstance(r, dict) and "reply" in r,
                      "返回格式异常")
    suite.assert_true("空输入 - 返回非空回复", bool(r.get("reply", "")),
                      "reply 为空")

    # --- 无效 NPC ---
    r = scenario.talk_to("不存在的人", "你好")
    reply = r.get("reply", "")
    suite.assert_in("无效NPC - 提示找不到", "找不到", reply)

    # --- 超长输入 ---
    long_input = "我想了解一下这个村子的情况" * 200  # 约 2400 字符
    r = scenario.talk_to("莉莉", long_input)
    suite.assert_true("超长输入 - 不崩溃", isinstance(r, dict) and "reply" in r,
                      "返回格式异常")
    suite.assert_true("超长输入 - 返回非空回复", bool(r.get("reply", "")),
                      "reply 为空")


# ════════════════════════════════════════════════════════════
#  测试模块 3: 记忆系统 - 回忆
# ════════════════════════════════════════════════════════════
def test_memory_recall(suite):
    """测试记忆系统的回忆功能"""
    scenario = create_scenario()

    # 先说一句话
    scenario.talk_to("莉莉", "住店")

    # 再问"我刚才说了什么"
    r = scenario.talk_to("莉莉", "我刚才说了什么")
    reply = r.get("reply", "")
    suite.assert_in("回忆 - 包含之前内容", "住店", reply)

    # 测试多轮记忆
    scenario.talk_to("老赵", "买药水")
    scenario.talk_to("老赵", "买干粮")
    r = scenario.talk_to("老赵", "我刚才说了什么")
    reply = r.get("reply", "")
    suite.assert_true("回忆 - 多轮记忆有效", any(k in reply for k in ("药水", "干粮")),
                      f"未回忆出之前内容: {reply[:80]}")


# ════════════════════════════════════════════════════════════
#  测试模块 4: 记忆系统 - 信任度变化
# ════════════════════════════════════════════════════════════
def test_trust_changes(suite):
    """测试信任度随交互变化"""
    scenario = create_scenario()
    iron = scenario.manager.get_agent("iron_hand")

    # 初始信任度为 0
    initial = iron.memory.semantic.reputation.trust_level
    suite.assert_equal("信任度 - 初始为 0", round(initial, 4), 0.0)

    # 正面交互 -> 信任度上升
    scenario.talk_to("铁手", "你好")  # "你好" 是正面关键词
    after_pos = iron.memory.semantic.reputation.trust_level
    suite.assert_gt("信任度 - 正面交互后上升", after_pos, initial)

    # 负面交互 -> 信任度下降
    scenario.talk_to("铁手", "滚")  # "滚" 是负面关键词
    after_neg = iron.memory.semantic.reputation.trust_level
    suite.assert_gt("信任度 - 负面交互后下降", after_pos, after_neg)

    # 友善度也应变化
    kindness = iron.memory.semantic.reputation.kindness_score
    suite.assert_gt("友善度 - 交互后非零", kindness, 0.0)


# ════════════════════════════════════════════════════════════
#  测试模块 5: 记忆系统 - 情绪更新
# ════════════════════════════════════════════════════════════
def test_mood_updates(suite):
    """测试 NPC 情绪随交互更新"""
    scenario = create_scenario()

    # 帮助意愿 -> 感激
    r = scenario.talk_to("铁手", "我来帮你")
    suite.assert_equal("情绪 - 帮助意愿 -> 感激", r.get("mood", ""), "感激")

    # 感谢 -> 高兴
    r = scenario.talk_to("莉莉", "谢谢")
    suite.assert_equal("情绪 - 感谢 -> 高兴", r.get("mood", ""), "高兴")

    # 威胁 -> 警惕
    r = scenario.talk_to("老赵", "威胁你")
    suite.assert_equal("情绪 - 威胁 -> 警惕", r.get("mood", ""), "警惕")

    # 负面言语 -> 警惕
    scenario2 = create_scenario()
    r = scenario2.talk_to("马库斯", "滚")
    suite.assert_equal("情绪 - 负面言语 -> 警惕", r.get("mood", ""), "警惕")


# ════════════════════════════════════════════════════════════
#  测试模块 6: 任务推进（完整流程）
# ════════════════════════════════════════════════════════════
def test_quest_progression(suite):
    """测试完整任务流程：长老引路 -> 铁匠 -> 商人 -> 铁匠

    任务线为 3 步（ask_blacksmith → buy_supplies → return_supplies）。
    长老马库斯只负责引路，不占用任务步骤，因此找他不会推进进度。
    """
    scenario = create_scenario()
    quest = scenario.quest

    # 初始状态
    suite.assert_equal("任务 - 初始进度 0/3", quest.main.current_index, 0)
    suite.assert_true("任务 - 初始未完成", not quest.main.completed)

    # 引路: 找马库斯长老 —— 不推进任务，但通知应指向铁手
    r = scenario.talk_to("马库斯", "有什么任务")
    suite.assert_equal("任务引路 - 进度仍为 0", quest.main.current_index, 0)
    suite.assert_in("任务引路 - 通知指向铁手", "铁手", r.get("notice", ""))

    # 步骤 1: 找铁手确认需求
    r = scenario.talk_to("铁手", "我来帮你修复工具")
    suite.assert_equal("任务步骤1 - 进度推进到 1", quest.main.current_index, 1)
    suite.assert_in("任务步骤1 - 回复提及老赵", "老赵", r.get("reply", ""))
    suite.assert_in("任务步骤1 - 回复提及材料", "绳索", r.get("reply", ""))

    # 步骤 2: 找老赵购买补给
    r = scenario.talk_to("老赵", "我要买绳索和松油")
    suite.assert_equal("任务步骤2 - 进度推进到 2", quest.main.current_index, 2)

    # 步骤 3: 回去找铁手交付材料
    r = scenario.talk_to("铁手", "我带来了绳索和松油")
    suite.assert_equal("任务步骤3 - 进度推进到 3", quest.main.current_index, 3)
    suite.assert_true("任务步骤3 - 任务完成", quest.main.completed)
    suite.assert_in("任务步骤3 - 回复含完成确认", "修好", r.get("reply", ""))

    # 验证任务状态文本
    status = quest.status_line()
    suite.assert_in("任务状态 - 显示已完成", "已完成", status)
    suite.assert_in("任务状态 - 显示 3/3", "3/3", status)


# ════════════════════════════════════════════════════════════
#  测试模块 7: 八卦传播
# ════════════════════════════════════════════════════════════
def test_gossip_propagation(suite):
    """测试 NPC 之间的八卦信息传播"""
    scenario = create_scenario()

    # 任务步骤 1（找铁手确认需求）推进时触发 gossip
    r = scenario.talk_to("铁手", "我来帮你修复工具")
    gossip_spread = r.get("gossip_spread", [])
    suite.assert_true("八卦 - 任务推进时触发传播", len(gossip_spread) > 0,
                      "gossip_spread 为空")

    # 抽象模式下，铁手的连接（莉莉、老赵）应收到消息；铁手本人是发送者
    suite.assert_in("八卦 - 莉莉收到消息", "莉莉", gossip_spread)
    suite.assert_in("八卦 - 老赵收到消息", "老赵", gossip_spread)

    # 验证接收者的语义记忆已更新
    lily = scenario.manager.get_agent("lily")
    suite.assert_gt("八卦 - 莉莉语义记忆有世界事件",
                    len(lily.memory.semantic.world_events), 0)

    zhao = scenario.manager.get_agent("zhao")
    suite.assert_gt("八卦 - 老赵语义记忆有世界事件",
                    len(zhao.memory.semantic.world_events), 0)

    # 步骤 2（找老赵购买补给）不触发 gossip；步骤 3 交付时再次触发
    scenario.talk_to("老赵", "我要买绳索和松油")
    r2 = scenario.talk_to("铁手", "我带来了绳索和松油")
    gossip_spread2 = r2.get("gossip_spread", [])
    suite.assert_true("八卦 - 第二次任务推进触发传播", len(gossip_spread2) > 0,
                      "gossip_spread 为空")

    # 铁手的连接是莉莉和老赵
    suite.assert_in("八卦 - 铁手传播到莉莉", "莉莉", gossip_spread2)
    suite.assert_in("八卦 - 铁手传播到老赵", "老赵", gossip_spread2)

    # 验证消息日志已记录 gossip
    msg_log = scenario.manager.get_message_log()
    gossip_msgs = [m for m in msg_log if m.get("task_type") == "gossip_spread"]
    suite.assert_gt("八卦 - 消息日志有记录", len(gossip_msgs), 0)


# ════════════════════════════════════════════════════════════
#  测试模块 8: 来历检测
# ════════════════════════════════════════════════════════════
def test_origin_detection(suite):
    """测试来历检测："我从山中来"应为玩家来历，NPC回应应针对玩家"""
    scenario = create_scenario()

    # 对莉莉说"我从山中来"
    r = scenario.talk_to("莉莉", "我从山中来")
    reply = r.get("reply", "")

    # NPC 应该回应玩家（"你从..."），而非自称从山上来（"我从..."）
    suite.assert_in("来历 - 回复含'你从'（针对玩家）", "你从", reply)
    suite.assert_not_in("来历 - 回复不含'我从山'（NPC不抢话）", "我从山", reply)
    suite.assert_in("来历 - 回复含'山中'（识别出来历）", "山", reply)

    # 对长老说同样的话
    scenario2 = create_scenario()
    r2 = scenario2.talk_to("马库斯", "我从山中来")
    reply2 = r2.get("reply", "")
    suite.assert_in("来历 - 长老回复含'你从'", "你从", reply2)
    suite.assert_not_in("来历 - 长老回复不含'我从山'", "我从山", reply2)

    # 测试另一种来历表述
    scenario3 = create_scenario()
    r3 = scenario3.talk_to("老赵", "我是从城里来的")
    reply3 = r3.get("reply", "")
    suite.assert_in("来历 - '城里'表述含'你从'", "你从", reply3)
    suite.assert_in("来历 - '城里'表述含'城'", "城", reply3)

    # 测试"我从山上下来"
    scenario4 = create_scenario()
    r4 = scenario4.talk_to("铁手", "我从山上下来")
    reply4 = r4.get("reply", "")
    suite.assert_in("来历 - '从山上下来'含'你从'", "你从", reply4)
    suite.assert_not_in("来历 - '从山上下来'不含'我从山'", "我从山", reply4)

    # 验证意图分类
    from brainary_mas.utils.llm_client import DialoguePolicy
    intent, slot = DialoguePolicy.classify("我从山中来", {})
    suite.assert_equal("来历 - 意图分类为 origin", intent, "origin")
    suite.assert_equal("来历 - 提取出来历值", slot, "山中")

    intent2, slot2 = DialoguePolicy.classify("我是从城里来的", {})
    suite.assert_equal("来历 - '城里'意图为 origin", intent2, "origin")
    suite.assert_equal("来历 - '城里'提取值", slot2, "城里")


# ════════════════════════════════════════════════════════════
#  测试模块 9: 转介流程
# ════════════════════════════════════════════════════════════
def test_referral_flow(suite):
    """测试转介流程："铁手让我来的"对长老应给出任务指引

    长老不在任务线的任何步骤里（3 步均在铁手与老赵之间），因此转介话术
    不会推进任务进度，但应给出指向铁手的任务提示。
    """
    scenario = create_scenario()
    quest = scenario.quest

    # 初始状态
    suite.assert_equal("转介 - 初始进度 0", quest.main.current_index, 0)

    # 对马库斯说"铁手让我来的"
    r = scenario.talk_to("马库斯", "铁手让我来的")
    reply = r.get("reply", "")

    # 长老只引路，不推进任务进度
    suite.assert_equal("转介 - 长老不推进任务进度", quest.main.current_index, 0)
    suite.assert_in("转介 - 回复含'铁手'", "铁手", reply)
    suite.assert_in("转介 - 通知含任务提示", "铁手", r.get("notice", ""))

    # 验证意图分类
    from brainary_mas.utils.llm_client import DialoguePolicy
    intent, _ = DialoguePolicy.classify("铁手让我来的", {})
    suite.assert_equal("转介 - 意图分类为 quest", intent, "quest")

    # 测试其他转介表述：同样给出指引，但不推进进度
    for phrase in ("铁手说让我找你", "铁匠让我来的"):
        other = create_scenario()
        result = other.talk_to("马库斯", phrase)
        suite.assert_equal(f"转介 - '{phrase}' 不推进进度",
                           other.quest.main.current_index, 0)
        suite.assert_in(f"转介 - '{phrase}' 通知指向铁手",
                        "铁手", result.get("notice", ""))


# ════════════════════════════════════════════════════════════
#  主函数
# ════════════════════════════════════════════════════════════
def main():
    # 打印标题
    print()
    print(f"  {C.CYAN}╔{'═' * 60}╗{C.RESET}")
    print(f"  {C.CYAN}║{C.RESET}  {C.BOLD}BrainaryMAS 综合一键测试{C.RESET}{'':>31}  {C.CYAN}║{C.RESET}")
    print(f"  {C.CYAN}║{C.RESET}  {C.DIM}One-Click Comprehensive Test Suite{C.RESET}{'':>28}  {C.CYAN}║{C.RESET}")
    print(f"  {C.CYAN}╠{'═' * 60}╣{C.RESET}")
    print(f"  {C.CYAN}║{C.RESET}  {C.DIM}NPC: 铁手/莉莉/老赵/马库斯{C.RESET}{'':>32}  {C.CYAN}║{C.RESET}")
    print(f"  {C.CYAN}║{C.RESET}  {C.DIM}模式: Brainary (含记忆) | 抽象传播{C.RESET}{'':>24}  {C.CYAN}║{C.RESET}")
    print(f"  {C.CYAN}╚{'═' * 60}╝{C.RESET}")

    suite = TestSuite()

    # 运行所有测试模块
    suite.run("模块 1: 正常对话流程 (问候/交易/用餐/住宿)", test_normal_dialogue)
    suite.run("模块 2: 边界情况 (空输入/无效NPC/超长输入)", test_boundary_cases)
    suite.run("模块 3: 记忆系统 - 回忆功能", test_memory_recall)
    suite.run("模块 4: 记忆系统 - 信任度变化", test_trust_changes)
    suite.run("模块 5: 记忆系统 - 情绪更新", test_mood_updates)
    suite.run("模块 6: 任务推进 (长老->铁匠->商人->铁匠)", test_quest_progression)
    suite.run("模块 7: 八卦传播", test_gossip_propagation)
    suite.run("模块 8: 来历检测 (我从山中来)", test_origin_detection)
    suite.run("模块 9: 转介流程 (铁手让我来的)", test_referral_flow)

    # 打印汇总
    all_pass = suite.summary()

    # 清理临时目录
    cleanup()

    print()
    if all_pass:
        print(f"  {C.GREEN}{C.BOLD}所有测试通过！{C.RESET}")
    else:
        print(f"  {C.RED}{C.BOLD}存在失败的测试，请检查上方输出。{C.RESET}")
    print()

    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
