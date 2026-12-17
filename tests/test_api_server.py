#!/usr/bin/env python3
"""
test_api_server.py -- BrainaryMAS API 集成测试

测试内容：
  1. 启动 API 服务器（后台线程）
  2. 测试所有 API 端点（/api/health, /api/npcs, /api/talk, /api/quest,
     /api/status, /api/save, /api/load, /api/newgame, /api/docs）
  3. 通过 API 测试完整任务流程
  4. 测试对话历史持久化
  5. 测试存档/读档功能

运行方式：python tests/test_api_server.py
"""
import os
import sys
import json
import time
import tempfile
import shutil
import threading
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer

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
#  全局状态
# ════════════════════════════════════════════════════════════
_server = None
_server_thread = None
_base_url = ""
_tmpdir = None


# ════════════════════════════════════════════════════════════
#  服务器管理
# ════════════════════════════════════════════════════════════
def start_server():
    """在后台线程启动 API 服务器，使用临时目录"""
    global _server, _server_thread, _base_url, _tmpdir

    _tmpdir = tempfile.mkdtemp(prefix="brainary_api_test_")

    # 导入 api_server 模块
    import brainary_mas.api_server as api_server

    # 创建场景并注入到 api_server 全局变量
    from brainary_mas.demo.scenario import GameScenario
    scenario = GameScenario(store_dir=_tmpdir, use_llm=False, sharing_mode="abstract")
    api_server._scenario = scenario

    # 创建服务器实例（不使用 run_server，直接操作）
    port = 18099  # 使用固定高端口避免冲突
    _server = ThreadingHTTPServer(("127.0.0.1", port), api_server.APIHandler)
    _server.daemon_threads = True

    _base_url = f"http://127.0.0.1:{port}"

    # 在后台线程中运行
    _server_thread = threading.Thread(
        target=_server.serve_forever,
        kwargs={"poll_interval": 0.5},
        daemon=True,
    )
    _server_thread.start()

    # 等待服务器就绪
    for _ in range(50):
        try:
            urllib.request.urlopen(f"{_base_url}/api/health", timeout=0.5)
            return True
        except Exception:
            time.sleep(0.1)

    # 最后再试一次
    try:
        urllib.request.urlopen(f"{_base_url}/api/health", timeout=2)
        return True
    except Exception as e:
        print(f"  {C.RED}服务器启动失败: {e}{C.RESET}")
        return False


def stop_server():
    """停止服务器并清理"""
    global _server, _server_thread, _tmpdir
    if _server:
        _server.shutdown()
        _server.server_close()
    if _tmpdir:
        shutil.rmtree(_tmpdir, ignore_errors=True)


# ════════════════════════════════════════════════════════════
#  HTTP 请求辅助函数
# ════════════════════════════════════════════════════════════
def api_get(path, timeout=10):
    """发送 GET 请求，返回解析后的 JSON"""
    url = f"{_base_url}{path}"
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data


def api_post(path, body=None, timeout=10):
    """发送 POST 请求，返回解析后的 JSON"""
    url = f"{_base_url}{path}"
    payload = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data


def api_get_status(path, timeout=10):
    """发送 GET 请求，返回 (status_code, json_data)"""
    url = f"{_base_url}{path}"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return resp.status, data
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8")
        try:
            data = json.loads(body)
        except Exception:
            data = {"raw": body}
        return e.code, data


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
                for line in str(detail).split("\n"):
                    print(f"        {C.RED}{line}{C.RESET}")

    def assert_in(self, desc, needle, haystack):
        """断言 needle 在 haystack 中"""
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
            self.check(desc, False, f"期望包含: '{needle}'\n实际内容: {shown}")

    def assert_not_in(self, desc, needle, haystack):
        """断言 needle 不在 haystack 中"""
        if isinstance(haystack, str):
            ok = needle not in haystack
        elif isinstance(haystack, (list, tuple, dict)):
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
        print(f"  {C.CYAN}║{C.RESET}  {C.BOLD}API 集成测试结果汇总{C.RESET}{'':>34}  {C.CYAN}║{C.RESET}")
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
#  测试模块 1: 基础端点
# ════════════════════════════════════════════════════════════
def test_health_endpoint(suite):
    """测试 /api/health 健康检查"""
    data = api_get("/api/health")
    suite.assert_equal("健康检查 - status 为 ok", data.get("status"), "ok")
    suite.assert_true("健康检查 - scenario_ready 为 True",
                      data.get("scenario_ready") is True,
                      f"scenario_ready={data.get('scenario_ready')}")


def test_docs_endpoint(suite):
    """测试 /api/docs API 文档"""
    data = api_get("/api/docs")
    suite.assert_in("API文档 - 含 name 字段", "name", data)
    suite.assert_in("API文档 - name 为 BrainaryMAS API", "BrainaryMAS", data.get("name", ""))
    suite.assert_in("API文档 - 含 endpoints 列表", "endpoints", data)
    suite.assert_gt("API文档 - endpoints 数量 > 5",
                    len(data.get("endpoints", [])), 5)

    # 检查关键端点都在文档中
    paths = [ep.get("path", "") for ep in data.get("endpoints", [])]
    suite.assert_in("API文档 - 含 /api/talk", "/api/talk", paths)
    suite.assert_in("API文档 - 含 /api/health", "/api/health", paths)
    suite.assert_in("API文档 - 含 /api/save", "/api/save", paths)
    suite.assert_in("API文档 - 含 /api/load", "/api/load", paths)


def test_npcs_endpoint(suite):
    """测试 /api/npcs NPC 列表"""
    data = api_get("/api/npcs")
    suite.assert_in("NPC列表 - 含 npcs 字段", "npcs", data)
    npcs = data.get("npcs", [])
    suite.assert_equal("NPC列表 - 4 个 NPC", len(npcs), 4)

    # 检查每个 NPC 的字段
    npc_ids = [n.get("id") for n in npcs]
    suite.assert_in("NPC列表 - 含 iron_hand", "iron_hand", npc_ids)
    suite.assert_in("NPC列表 - 含 lily", "lily", npc_ids)
    suite.assert_in("NPC列表 - 含 zhao", "zhao", npc_ids)
    suite.assert_in("NPC列表 - 含 marcus", "marcus", npc_ids)

    # 检查 NPC 信息完整性
    for npc in npcs:
        nid = npc.get("id", "")
        suite.assert_true(f"NPC {nid} - 含 name", bool(npc.get("name")))
        suite.assert_true(f"NPC {nid} - 含 title", bool(npc.get("title")))
        suite.assert_true(f"NPC {nid} - 含 greeting", bool(npc.get("greeting")))


def test_status_endpoint(suite):
    """测试 /api/status 村庄状态"""
    data = api_get("/api/status")
    suite.assert_true("村庄状态 - 返回字典", isinstance(data, dict))
    suite.assert_in("村庄状态 - 含 iron_hand", "iron_hand", data)
    suite.assert_in("村庄状态 - 含 lily", "lily", data)

    # 检查 NPC 状态字段
    iron = data.get("iron_hand", {})
    suite.assert_in("村庄状态 - 铁手含 name", "name", iron)
    suite.assert_in("村庄状态 - 铁手含 mood", "mood", iron)
    suite.assert_in("村庄状态 - 铁手含 total_interactions", "total_interactions", iron)


def test_quest_endpoint(suite):
    """测试 /api/quest 任务状态"""
    # 先新建游戏，避免读到上一次运行遗留的任务进度
    api_post("/api/newgame", {})

    data = api_get("/api/quest")
    suite.assert_in("任务状态 - 含 hint 字段", "hint", data)
    suite.assert_in("任务状态 - 含 status 字段", "status", data)

    # 任务线共 3 步（ask_blacksmith → buy_supplies → return_supplies），初始应显示 0/3
    status = data.get("status", "")
    suite.assert_in("任务状态 - 初始 0/3", "0/3", status)

    # hint 应非空
    suite.assert_true("任务状态 - hint 非空", bool(data.get("hint", "")))


# ════════════════════════════════════════════════════════════
#  测试模块 2: 对话端点
# ════════════════════════════════════════════════════════════
def test_talk_endpoint(suite):
    """测试 /api/talk 对话端点"""
    # 正常对话
    data = api_post("/api/talk", {"npc": "lily", "message": "你好"})
    suite.assert_in("对话 - 返回含 reply", "reply", data)
    suite.assert_true("对话 - reply 非空", bool(data.get("reply", "")))
    suite.assert_in("对话 - 返回含 mood", "mood", data)
    suite.assert_in("对话 - 返回含 notice", "notice", data)
    suite.assert_in("对话 - 返回含 gossip_spread", "gossip_spread", data)

    # 用 NPC 中文名对话
    data2 = api_post("/api/talk", {"npc": "铁手", "message": "你好"})
    suite.assert_true("对话 - 中文名铁手有效", bool(data2.get("reply", "")))

    # 交易对话
    data3 = api_post("/api/talk", {"npc": "zhao", "message": "买东西"})
    reply3 = data3.get("reply", "")
    suite.assert_in("对话 - 交易提及药水", "药水", reply3)
    suite.assert_in("对话 - 交易提及干粮", "干粮", reply3)

    # 用餐对话
    data4 = api_post("/api/talk", {"npc": "lily", "message": "有什么吃的"})
    reply4 = data4.get("reply", "")
    suite.assert_true("对话 - 用餐含食物信息",
                      any(k in reply4 for k in ("炖肉", "面包", "汤", "麦酒", "菜")),
                      f"未提及食物: {reply4[:80]}")


def test_talk_error_handling(suite):
    """测试 /api/talk 错误处理"""
    # 缺少 npc 参数
    code, data = _try_post("/api/talk", {"message": "你好"})
    suite.assert_equal("对话错误 - 缺少npc返回400", code, 400)

    # 缺少 message 参数
    code2, data2 = _try_post("/api/talk", {"npc": "lily"})
    suite.assert_equal("对话错误 - 缺少message返回400", code2, 400)

    # 无效 NPC
    data3 = api_post("/api/talk", {"npc": "invalid_npc", "message": "你好"})
    reply3 = data3.get("reply", "")
    suite.assert_in("对话错误 - 无效NPC提示找不到", "找不到", reply3)


def _try_post(path, body=None, timeout=10):
    """发送 POST 请求，返回 (status_code, json_data)，不抛异常"""
    url = f"{_base_url}{path}"
    payload = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return resp.status, data
    except urllib.error.HTTPError as e:
        body_resp = e.read().decode("utf-8")
        try:
            data = json.loads(body_resp)
        except Exception:
            data = {"raw": body_resp}
        return e.code, data


# ════════════════════════════════════════════════════════════
#  测试模块 3: 通过 API 测试完整任务流程
# ════════════════════════════════════════════════════════════
def test_quest_flow_via_api(suite):
    """通过 API 测试完整任务流程：长老引路 -> 铁匠 -> 商人 -> 铁匠

    任务线为 3 步，长老马库斯只引路、不占用任务步骤。
    """

    # 先新建游戏确保干净状态
    api_post("/api/newgame", {})

    # 初始任务状态
    quest_data = api_get("/api/quest")
    suite.assert_in("任务流程 - 初始 0/3", "0/3", quest_data.get("status", ""))

    # 引路: 找马库斯长老（不推进任务）
    r1 = api_post("/api/talk", {"npc": "marcus", "message": "有什么任务"})
    suite.assert_in("任务引路 - 回复提及铁手", "铁手", r1.get("reply", ""))
    suite.assert_in("任务引路 - 通知含铁手", "铁手", r1.get("notice", ""))

    quest1 = api_get("/api/quest")
    suite.assert_in("任务引路 - 进度仍为 0/3", "0/3", quest1.get("status", ""))

    # 步骤 1: 找铁手确认需求
    r2 = api_post("/api/talk", {"npc": "iron_hand", "message": "我来帮你修复工具"})
    suite.assert_in("任务步骤1 - 回复提及老赵", "老赵", r2.get("reply", ""))
    suite.assert_in("任务步骤1 - 回复提及绳索", "绳索", r2.get("reply", ""))

    quest2 = api_get("/api/quest")
    suite.assert_in("任务步骤1 - 进度推进到 1/3", "1/3", quest2.get("status", ""))

    # 步骤 2: 找老赵购买补给
    api_post("/api/talk", {"npc": "zhao", "message": "我要买绳索和松油"})

    quest3 = api_get("/api/quest")
    suite.assert_in("任务步骤2 - 进度推进到 2/3", "2/3", quest3.get("status", ""))

    # 步骤 3: 回去找铁手交付材料
    r4 = api_post("/api/talk", {"npc": "iron_hand", "message": "我带来了绳索和松油"})
    suite.assert_in("任务步骤3 - 回复含完成确认", "修好", r4.get("reply", ""))

    quest4 = api_get("/api/quest")
    suite.assert_in("任务步骤3 - 进度推进到 3/3", "3/3", quest4.get("status", ""))
    suite.assert_in("任务步骤3 - 显示已完成", "已完成", quest4.get("status", ""))


# ════════════════════════════════════════════════════════════
#  测试模块 4: 对话历史持久化
# ════════════════════════════════════════════════════════════
def test_conversation_history(suite):
    """测试对话历史的记录和获取"""
    # 新建游戏
    api_post("/api/newgame", {})

    # 初始历史应为空
    hist = api_get("/api/history")
    histories = hist.get("histories", {})
    suite.assert_true("对话历史 - 初始为空", len(histories) == 0 or all(
        len(v) == 0 for v in histories.values()
    ))

    # 与莉莉对话
    r1 = api_post("/api/talk", {"npc": "lily", "message": "你好"})
    r2 = api_post("/api/talk", {"npc": "lily", "message": "住店"})

    # 获取历史
    hist2 = api_get("/api/history")
    histories2 = hist2.get("histories", {})
    suite.assert_in("对话历史 - 含 lily 记录", "lily", histories2)
    lily_hist = histories2.get("lily", [])
    suite.assert_equal("对话历史 - lily 有 2 条记录", len(lily_hist), 2)

    # 验证记录内容
    if lily_hist:
        first = lily_hist[0]
        suite.assert_in("对话历史 - 记录含 player", "player", first)
        suite.assert_in("对话历史 - 记录含 npc", "npc", first)
        suite.assert_equal("对话历史 - 第一条 player 内容", first.get("player"), "你好")
        suite.assert_in("对话历史 - 记录含 timestamp", "timestamp", first)

    # 与另一个 NPC 对话
    api_post("/api/talk", {"npc": "zhao", "message": "买东西"})

    hist3 = api_get("/api/history")
    histories3 = hist3.get("histories", {})
    suite.assert_in("对话历史 - 含 zhao 记录", "zhao", histories3)
    suite.assert_in("对话历史 - lily 记录仍存在", "lily", histories3)

    # 验证历史不会跨 NPC 混淆
    zhao_hist = histories3.get("zhao", [])
    lily_hist3 = histories3.get("lily", [])
    suite.assert_equal("对话历史 - zhao 有 1 条记录", len(zhao_hist), 1)
    suite.assert_equal("对话历史 - lily 仍有 2 条记录", len(lily_hist3), 2)


# ════════════════════════════════════════════════════════════
#  测试模块 5: 存档/读档功能
# ════════════════════════════════════════════════════════════
def test_save_load(suite):
    """测试存档和读档功能"""
    # 新建游戏
    api_post("/api/newgame", {})

    # 进行一些对话
    api_post("/api/talk", {"npc": "marcus", "message": "有什么任务"})
    api_post("/api/talk", {"npc": "iron_hand", "message": "我来帮你修复工具"})

    # 获取当前任务进度（长老引路 + 铁手确认需求 = 1/3）
    quest_before = api_get("/api/quest")
    suite.assert_in("存档前 - 任务进度 1/3", "1/3", quest_before.get("status", ""))

    # 获取当前历史
    hist_before = api_get("/api/history")
    histories_before = hist_before.get("histories", {})
    total_before = sum(len(v) for v in histories_before.values())
    suite.assert_equal("存档前 - 有 2 条对话历史", total_before, 2)

    # 创建存档
    save_result = api_post("/api/save", {"name": "测试存档"})
    # create_save 返回 id 字段（list_saves 会额外添加 save_id 字段）
    save_id = save_result.get("save_id") or save_result.get("id", "")
    suite.assert_true("存档 - 返回含存档ID", bool(save_id),
                      f"返回内容: {save_result}")
    suite.assert_in("存档 - 返回含 name", "name", save_result)
    suite.assert_equal("存档 - name 为测试存档", save_result.get("name"), "测试存档")
    suite.assert_in("存档 - 含 message_count", "message_count", save_result)
    suite.assert_equal("存档 - message_count 为 2", save_result.get("message_count"), 2)

    # 列出存档
    saves = api_get("/api/saves")
    suite.assert_in("存档列表 - 含 saves 字段", "saves", saves)
    save_list = saves.get("saves", [])
    suite.assert_gt("存档列表 - 至少 1 个存档", len(save_list), 0)

    # 找到我们的存档（list_saves 返回 save_id 字段）
    found = [s for s in save_list
             if s.get("save_id") == save_id or s.get("id") == save_id]
    suite.assert_equal("存档列表 - 找到刚创建的存档", len(found), 1)
    if found:
        suite.assert_equal("存档列表 - 存档名称正确",
                           found[0].get("name"), "测试存档")

    # 继续对话，改变状态
    api_post("/api/talk", {"npc": "zhao", "message": "我要买绳索和松油"})
    quest_after = api_get("/api/quest")
    suite.assert_in("存档后继续 - 任务进度 2/3", "2/3", quest_after.get("status", ""))

    # 加载存档（恢复到 1/3 状态）
    load_result = api_post("/api/load", {"save_id": save_id})
    suite.assert_equal("读档 - 返回 status ok", load_result.get("status"), "ok")

    # 验证任务状态已恢复
    quest_loaded = api_get("/api/quest")
    suite.assert_in("读档后 - 任务恢复到 1/3", "1/3", quest_loaded.get("status", ""))

    # 验证对话历史已恢复
    hist_loaded = api_get("/api/history")
    histories_loaded = hist_loaded.get("histories", {})
    total_loaded = sum(len(v) for v in histories_loaded.values())
    suite.assert_equal("读档后 - 对话历史恢复为 2 条", total_loaded, 2)

    # 清理：删除存档
    del_result = api_post("/api/delete_save", {"save_id": save_id})
    suite.assert_equal("删除存档 - 返回 status ok", del_result.get("status"), "ok")

    # 验证存档已删除
    saves_after = api_get("/api/saves")
    save_list_after = saves_after.get("saves", [])
    found_after = [s for s in save_list_after
                   if s.get("save_id") == save_id or s.get("id") == save_id]
    suite.assert_equal("删除存档 - 存档已不存在", len(found_after), 0)


# ════════════════════════════════════════════════════════════
#  测试模块 6: 新建游戏功能
# ════════════════════════════════════════════════════════════
def test_new_game(suite):
    """测试新建游戏功能"""
    # 先进行一些对话，并推进一次任务（找铁手确认需求）
    api_post("/api/talk", {"npc": "lily", "message": "你好"})
    api_post("/api/talk", {"npc": "marcus", "message": "有什么任务"})
    api_post("/api/talk", {"npc": "iron_hand", "message": "我来帮你修复工具"})

    # 验证有对话历史
    hist_before = api_get("/api/history")
    histories_before = hist_before.get("histories", {})
    total_before = sum(len(v) for v in histories_before.values())
    suite.assert_gt("新建游戏前 - 有对话历史", total_before, 0)

    # 验证任务进度非零
    quest_before = api_get("/api/quest")
    suite.assert_not_in("新建游戏前 - 任务进度非零",
                        "0/3", quest_before.get("status", ""))

    # 新建游戏
    result = api_post("/api/newgame", {})
    suite.assert_equal("新建游戏 - 返回 status ok", result.get("status"), "ok")

    # 验证对话历史已清空
    hist_after = api_get("/api/history")
    histories_after = hist_after.get("histories", {})
    total_after = sum(len(v) for v in histories_after.values())
    suite.assert_equal("新建游戏后 - 对话历史清空", total_after, 0)

    # 验证任务进度重置
    quest_after = api_get("/api/quest")
    suite.assert_in("新建游戏后 - 任务重置为 0/3", "0/3", quest_after.get("status", ""))

    # 验证 NPC 状态重置
    status = api_get("/api/status")
    for npc_id in ("iron_hand", "lily", "zhao", "marcus"):
        npc_info = status.get(npc_id, {})
        suite.assert_equal(f"新建游戏后 - {npc_id} 交互次数归零",
                           npc_info.get("total_interactions", -1), 0)


# ════════════════════════════════════════════════════════════
#  测试模块 7: 404 和错误路由
# ════════════════════════════════════════════════════════════
def test_error_routes(suite):
    """测试 404 和错误路由"""
    # 不存在的 GET 端点
    code, data = api_get_status("/api/nonexistent")
    suite.assert_equal("404测试 - 不存在端点返回404", code, 404)

    # 不存在的 POST 端点
    code2, data2 = _try_post("/api/nonexistent", {"test": 1})
    suite.assert_equal("404测试 - POST不存在端点返回404", code2, 404)

    # /api/quest/details 应返回结构化任务详情
    data3 = api_get("/api/quest/details")
    suite.assert_in("任务详情 - 含 quests 字段", "quests", data3)
    quests = data3.get("quests", [])
    suite.assert_gt("任务详情 - 至少 1 个任务", len(quests), 0)
    if quests:
        main_quest = quests[0]
        suite.assert_in("任务详情 - 含 title", "title", main_quest)
        suite.assert_in("任务详情 - 含 steps", "steps", main_quest)
        suite.assert_in("任务详情 - 含 current_index", "current_index", main_quest)
        suite.assert_in("任务详情 - 含 total_steps", "total_steps", main_quest)
        suite.assert_in("任务详情 - 含 completed", "completed", main_quest)


# ════════════════════════════════════════════════════════════
#  测试模块 8: 来历检测（通过 API）
# ════════════════════════════════════════════════════════════
def test_origin_detection_via_api(suite):
    """通过 API 测试来历检测"""
    api_post("/api/newgame", {})

    # 对莉莉说"我从山中来"
    r = api_post("/api/talk", {"npc": "lily", "message": "我从山中来"})
    reply = r.get("reply", "")
    suite.assert_in("API来历检测 - 回复含'你从'", "你从", reply)
    suite.assert_not_in("API来历检测 - 回复不含'我从山'", "我从山", reply)

    # 对长老说同样的话
    r2 = api_post("/api/talk", {"npc": "marcus", "message": "我从山中来"})
    reply2 = r2.get("reply", "")
    suite.assert_in("API来历检测 - 长老回复含'你从'", "你从", reply2)


# ════════════════════════════════════════════════════════════
#  测试模块 9: 转介流程（通过 API）
# ════════════════════════════════════════════════════════════
def test_referral_flow_via_api(suite):
    """通过 API 测试转介流程

    长老不在任务线的任何步骤里，转介话术只给出指引，不推进任务进度。
    """
    api_post("/api/newgame", {})

    # 初始任务状态
    quest0 = api_get("/api/quest")
    suite.assert_in("API转介 - 初始 0/3", "0/3", quest0.get("status", ""))

    # 对马库斯说"铁手让我来的"
    r = api_post("/api/talk", {"npc": "marcus", "message": "铁手让我来的"})
    reply = r.get("reply", "")
    suite.assert_in("API转介 - 回复含'铁手'", "铁手", reply)
    suite.assert_in("API转介 - 通知含'铁手'", "铁手", r.get("notice", ""))

    # 长老只引路，不推进任务进度
    quest1 = api_get("/api/quest")
    suite.assert_in("API转介 - 进度仍为 0/3", "0/3", quest1.get("status", ""))


# ════════════════════════════════════════════════════════════
#  主函数
# ════════════════════════════════════════════════════════════
def main():
    # 打印标题
    print()
    print(f"  {C.CYAN}╔{'═' * 60}╗{C.RESET}")
    print(f"  {C.CYAN}║{C.RESET}  {C.BOLD}BrainaryMAS API 集成测试{C.RESET}{'':>33}  {C.CYAN}║{C.RESET}")
    print(f"  {C.CYAN}║{C.RESET}  {C.DIM}API Integration Test Suite{C.RESET}{'':>30}  {C.CYAN}║{C.RESET}")
    print(f"  {C.CYAN}╠{'═' * 60}╣{C.RESET}")
    print(f"  {C.CYAN}║{C.RESET}  {C.DIM}端点: /api/health, /api/npcs, /api/talk, ...{C.RESET}{'':>12}  {C.CYAN}║{C.RESET}")
    print(f"  {C.CYAN}║{C.RESET}  {C.DIM}模式: Brainary (含记忆) | 抽象传播{C.RESET}{'':>24}  {C.CYAN}║{C.RESET}")
    print(f"  {C.CYAN}╚{'═' * 60}╝{C.RESET}")

    # 启动服务器
    print()
    print(f"  {C.YELLOW}正在启动 API 服务器...{C.RESET}")
    if not start_server():
        print(f"  {C.RED}{C.BOLD}服务器启动失败，无法继续测试。{C.RESET}")
        print()
        return 1

    print(f"  {C.GREEN}服务器已启动: {_base_url}{C.RESET}")
    print()

    suite = TestSuite()

    try:
        # 运行所有测试模块
        suite.run("模块 1: 基础端点 (health/docs/npcs/status/quest)", test_basic_endpoints)
        suite.run("模块 2: 对话端点 (talk)", test_talk_endpoint_wrapper)
        suite.run("模块 3: 完整任务流程 (长老->铁匠->商人->铁匠)", test_quest_flow_via_api)
        suite.run("模块 4: 对话历史持久化", test_conversation_history)
        suite.run("模块 5: 存档/读档功能", test_save_load)
        suite.run("模块 6: 新建游戏功能", test_new_game)
        suite.run("模块 7: 404 和错误路由", test_error_routes)
        suite.run("模块 8: 来历检测 (通过 API)", test_origin_detection_via_api)
        suite.run("模块 9: 转介流程 (通过 API)", test_referral_flow_via_api)
    finally:
        # 停止服务器
        print()
        print(f"  {C.YELLOW}正在关闭 API 服务器...{C.RESET}")
        stop_server()
        print(f"  {C.GREEN}服务器已关闭。{C.RESET}")

    # 打印汇总
    all_pass = suite.summary()

    print()
    if all_pass:
        print(f"  {C.GREEN}{C.BOLD}所有 API 测试通过！{C.RESET}")
    else:
        print(f"  {C.RED}{C.BOLD}存在失败的测试，请检查上方输出。{C.RESET}")
    print()

    return 0 if all_pass else 1


# ════════════════════════════════════════════════════════════
#  包装函数（合并多个子测试为一个模块）
# ════════════════════════════════════════════════════════════
def test_basic_endpoints(suite):
    """基础端点测试"""
    test_health_endpoint(suite)
    test_docs_endpoint(suite)
    test_npcs_endpoint(suite)
    test_status_endpoint(suite)
    test_quest_endpoint(suite)


def test_talk_endpoint_wrapper(suite):
    """对话端点测试"""
    test_talk_endpoint(suite)
    test_talk_error_handling(suite)


if __name__ == "__main__":
    sys.exit(main())
