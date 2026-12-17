"""Zero-dependency HTTP API server for BrainaryMAS.

Features:
  - ThreadingHTTPServer for concurrent requests
  - Pre-initialize scenario before serving
  - Save/Load/New Game system with multiple save slots
  - Per-NPC conversation history persistence
  - Light, eye-friendly UI theme with larger fonts
  - Main menu with save directory
  - Interactive quest panel (hints only shown on progression, not every message)
  - NPC personality hidden behind click-to-view details
  - Formatted API docs page (browser-friendly HTML)
  - Real-time debug dashboard at /debug (live logs + statistics)
  - Game event logging system (dialogue, quest, memory, gossip, save, errors)
"""
from __future__ import annotations
import json, sys, os, signal, threading, traceback, time
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from brainary_mas.utils.game_logger import game_logger

_scenario = None
_scenario_lock = threading.Lock()
# 业务操作锁：保护 talk_to / save / load / newgame 等写操作，防止并发竞态
_business_lock = threading.Lock()


def _get_scenario():
    global _scenario
    if _scenario is None:
        with _scenario_lock:
            if _scenario is None:
                from brainary_mas.demo.scenario import GameScenario
                root = Path(__file__).resolve().parents[1]
                store = root / ".brainary_store"
                store.mkdir(parents=True, exist_ok=True)
                print("  [初始化] 正在加载游戏场景...", flush=True)
                _scenario = GameScenario(store_dir=str(store), sharing_mode="realistic")
                print("  [初始化] 场景加载完成", flush=True)
    return _scenario


def _preinit():
    """Pre-initialize scenario in a background thread."""
    t = threading.Thread(target=_get_scenario, daemon=True)
    t.start()
    return t


# ── API Documentation ────────────────────────────────────
API_DOCS = {
    "name": "BrainaryMAS API",
    "version": "2.0",
    "description": "遗忘之村 — 多智能体 NPC 对话系统 API（含存档系统）",
    "endpoints": [
        {"method": "GET",  "path": "/",                   "desc": "游戏前端页面"},
        {"method": "GET",  "path": "/api/docs",           "desc": "API 文档（JSON）"},
        {"method": "GET",  "path": "/api/health",         "desc": "健康检查"},
        {"method": "GET",  "path": "/api/npcs",           "desc": "获取 NPC 列表"},
        {"method": "GET",  "path": "/api/quest",          "desc": "获取当前任务状态"},
        {"method": "GET",  "path": "/api/quest/details",  "desc": "获取任务详情（结构化）"},
        {"method": "GET",  "path": "/api/player",         "desc": "获取玩家状态（金币、背包、交易记录）"},
        {"method": "GET",  "path": "/api/shop",           "desc": "获取NPC商店信息（商品列表、价格、任务套装），参数 npc=NPC_ID"},
        {"method": "GET",  "path": "/api/mode",           "desc": "获取当前运行模式与信息共享模式"},
        {"method": "GET",  "path": "/api/status",         "desc": "获取村庄状态"},
        {"method": "GET",  "path": "/api/history",        "desc": "获取所有对话历史"},
        {"method": "GET",  "path": "/api/saves",          "desc": "获取存档列表"},
        {"method": "POST", "path": "/api/talk",           "desc": "与 NPC 对话", "body": {"npc": "lily", "message": "你好"}},
        {"method": "POST", "path": "/api/save",           "desc": "创建存档", "body": {"name": "我的存档"}},
        {"method": "POST", "path": "/api/load",           "desc": "加载存档", "body": {"save_id": "save_xxx"}},
        {"method": "POST", "path": "/api/newgame",        "desc": "新建游戏"},
        {"method": "POST", "path": "/api/delete_save",    "desc": "删除存档", "body": {"save_id": "save_xxx"}},
        {"method": "POST", "path": "/api/reset",          "desc": "重置场景（兼容旧接口）"},
        {"method": "POST", "path": "/api/mode",           "desc": "切换运行模式（brainary/baseline）", "body": {"mode": "baseline"}},
        {"method": "POST", "path": "/api/sharing",        "desc": "切换信息共享模式（abstract/realistic）", "body": {"sharing": "realistic"}},
        {"method": "POST", "path": "/api/buy",            "desc": "商店购买单个商品", "body": {"npc": "zhao", "item": "绳索"}},
        {"method": "POST", "path": "/api/buy_bundle",     "desc": "商店购买任务套装", "body": {"npc": "zhao", "bundle": "repair_bundle"}},
        {"method": "GET",  "path": "/debug",              "desc": "开发者调试面板（实时日志与数据可视化）"},
        {"method": "GET",  "path": "/api/debug",          "desc": "获取最近日志（JSON，支持 count 和 type 参数）"},
        {"method": "GET",  "path": "/api/debug/stats",    "desc": "获取日志统计信息"},
    ],
}


# ── API Docs HTML Page ────────────────────────────────────
def _build_docs_html() -> str:
    """Build a formatted HTML page for API documentation."""
    endpoints_html = ""
    for ep in API_DOCS["endpoints"]:
        method_cls = "get" if ep["method"] == "GET" else "post"
        body_str = ""
        if "body" in ep:
            body_str = f'<div class="body-example"><span class="label">Body:</span> <code>{json.dumps(ep["body"], ensure_ascii=False)}</code></div>'
        endpoints_html += f'''<div class="endpoint-card">
          <div class="endpoint-header">
            <span class="method method-{method_cls}">{ep["method"]}</span>
            <code class="path">{ep["path"]}</code>
          </div>
          <div class="endpoint-desc">{ep["desc"]}</div>
          {body_str}
        </div>'''
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BrainaryMAS API 文档</title>
<style>
:root{{--bg:#f5f2ed;--panel:#fff;--card:#faf7f2;--text:#5c5852;--muted:#8a857e;
--accent:#a07b5c;--accent2:#6b8e8e;--red:#c47b6c;--green:#6b9e7e;
--border:#e2ddd4;--mono:"Courier New","Consolas",monospace;--sans:"Segoe UI","Microsoft YaHei",sans-serif}}
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:var(--sans);background:var(--bg);color:var(--text);padding:40px 20px;min-height:100vh}}
.container{{max-width:860px;margin:0 auto}}
.header{{text-align:center;margin-bottom:40px;padding-bottom:24px;border-bottom:2px solid var(--border)}}
.header h1{{font-size:28px;font-weight:300;color:var(--accent);letter-spacing:4px;margin-bottom:8px}}
.header .version{{font-size:14px;color:var(--muted);font-family:var(--mono)}}
.header .desc{{font-size:16px;color:var(--text);margin-top:12px}}
.endpoint-card{{background:var(--panel);border:1px solid var(--border);border-radius:6px;padding:18px 22px;margin-bottom:12px;transition:box-shadow .2s}}
.endpoint-card:hover{{box-shadow:0 2px 12px rgba(92,88,82,.08)}}
.endpoint-header{{display:flex;align-items:center;gap:12px;margin-bottom:8px}}
.method{{padding:4px 12px;font-size:13px;font-weight:bold;font-family:var(--mono);letter-spacing:1px;border-radius:3px}}
.method-get{{background:rgba(107,142,142,.12);color:var(--accent2);border:1px solid var(--accent2)}}
.method-post{{background:rgba(196,123,108,.1);color:var(--red);border:1px solid var(--red)}}
.path{{font-family:var(--mono);font-size:15px;color:var(--text);font-weight:bold}}
.endpoint-desc{{font-size:15px;color:var(--muted);margin-bottom:6px}}
.body-example{{font-size:13px;color:var(--muted);margin-top:8px;padding:8px 12px;background:var(--card);border-radius:4px;border:1px solid var(--border)}}
.body-example .label{{font-weight:bold;color:var(--accent)}}
.body-example code{{font-family:var(--mono);color:var(--text)}}
.footer{{text-align:center;margin-top:40px;padding-top:20px;border-top:1px solid var(--border);font-size:13px;color:var(--muted)}}
.footer a{{color:var(--accent);text-decoration:none}}
.footer a:hover{{text-decoration:underline}}
</style>
</head>
<body>
<div class="container">
  <div class="header">
    <h1>{API_DOCS["name"]}</h1>
    <div class="version">v{API_DOCS["version"]}</div>
    <div class="desc">{API_DOCS["description"]}</div>
  </div>
  {endpoints_html}
  <div class="footer">
    <a href="/">&larr; 返回游戏</a> &nbsp;|&nbsp; BrainaryMAS API Server
  </div>
</div>
</body>
</html>"""


# ── HTML 模板 ────────────────────────────────────────────
# 前端页面与调试面板原先以 r-string 内嵌在本文件里（约 1740 行 HTML/CSS/JS），
# 与路由、业务逻辑混在一起。现外置到 brainary_mas/web/templates/，
# 本文件只保留路由与业务调用。
_WEB_TEMPLATES = Path(__file__).resolve().parent / "web" / "templates"


def _load_template(name: str) -> str:
    """读取 web/templates 下的 HTML 模板。"""
    return (_WEB_TEMPLATES / name).read_text(encoding="utf-8")


# ── Debug Dashboard HTML ──────────────────────────────────
def _build_debug_html() -> str:
    """返回实时调试面板页面（模板见 web/templates/debug.html）。"""
    return _load_template("debug.html")


# ── Frontend HTML ────────────────────────────────────────
ROOT_HTML = _load_template("root.html")


class APIHandler(BaseHTTPRequestHandler):
    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, content, status=200):
        body = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, message, status=500):
        self._json({"error": message}, status)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,DELETE,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        p = urlparse(self.path)
        try:
            if p.path == "/" or p.path == "/index.html":
                return self._html(ROOT_HTML)
            if p.path == "/debug":
                return self._html(_build_debug_html())
            if p.path == "/api" or p.path == "/api/docs":
                # Browser navigation sends Accept: text/html; JS fetch sends */*
                accept = self.headers.get("Accept", "")
                if "text/html" in accept and "application/json" not in accept:
                    return self._html(_build_docs_html())
                return self._json(API_DOCS)
            if p.path == "/api/health":
                return self._json({"status": "ok", "scenario_ready": _scenario is not None})
            if p.path == "/api/npcs":
                sc = _get_scenario()
                return self._json({"npcs": sc.get_npc_list()})
            if p.path == "/api/status":
                sc = _get_scenario()
                return self._json(sc.manager.get_village_status())
            if p.path == "/api/quest":
                sc = _get_scenario()
                return self._json({"hint": sc.quest.hint(), "status": sc.quest.status_line()})
            if p.path == "/api/quest/details":
                sc = _get_scenario()
                return self._json({"quests": sc.quest.get_quest_details()})
            if p.path == "/api/player":
                sc = _get_scenario()
                return self._json(sc.get_player_state())
            if p.path == "/api/shop":
                sc = _get_scenario()
                qs = parse_qs(p.query)
                npc_id = qs.get("npc", [""])[0]
                shop = sc.get_shop(npc_id)
                if shop is None:
                    return self._json({"error": "该NPC没有商店"}, 404)
                return self._json(shop)
            if p.path == "/api/mode":
                sc = _get_scenario()
                return self._json({"mode": sc.current_mode, "sharing": sc.sharing_mode})
            if p.path == "/api/history":
                sc = _get_scenario()
                return self._json({"histories": sc.get_all_chat_history()})
            if p.path == "/api/saves":
                sc = _get_scenario()
                return self._json({"saves": sc.list_saves()})
            if p.path == "/api/debug":
                qs = parse_qs(p.query)
                count = int(qs.get("count", ["50"])[0])
                etype = qs.get("type", [""])[0]
                return self._json({"logs": game_logger.get_recent_logs(count=count, event_type=etype or None)})
            if p.path == "/api/debug/stats":
                return self._json(game_logger.get_stats())
            return self._json({"error": "not found", "path": p.path}, 404)
        except Exception as e:
            traceback.print_exc()
            game_logger.log_error("GET " + p.path, str(e))
            return self._error(str(e), 500)

    def do_POST(self):
        p = urlparse(self.path)
        try:
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length else {}
            if p.path == "/api/talk":
                npc = body.get("npc", "")
                msg = body.get("message", "")
                if not npc or not msg:
                    return self._json({"error": "npc and message required"}, 400)
                sc = _get_scenario()
                with _business_lock:
                    result = sc.talk_to(npc, msg)
                if isinstance(result, dict):
                    reply = result.get("reply", "")
                    mood = result.get("mood", "")
                    notice = result.get("notice", "")
                    gossip_spread = result.get("gossip_spread", [])
                    # Log dialogue event
                    game_logger.log_dialogue(npc, msg, reply, mood, "")
                    # Log quest progression if notice is present
                    if notice:
                        game_logger.log_quest("progress", notice[:50], npc, True)
                    # Log gossip spread
                    if gossip_spread:
                        game_logger.log_gossip(npc, gossip_spread, "quest_event")
                    return self._json({
                        "reply": reply,
                        "notice": notice,
                        "mood": mood,
                        "gossip_spread": gossip_spread,
                        "gold": result.get("gold", 0),
                        "inventory": result.get("inventory", {}),
                    })
                return self._json({"reply": str(result), "notice": "", "mood": "", "gossip_spread": []})
            if p.path == "/api/save":
                sc = _get_scenario()
                name = body.get("name", "")
                with _business_lock:
                    result = sc.create_save(name)
                game_logger.log_save("save", name or "未命名", result.get("success", True))
                return self._json(result)
            if p.path == "/api/load":
                sc = _get_scenario()
                save_id = body.get("save_id", "")
                if not save_id:
                    return self._json({"error": "save_id required"}, 400)
                with _business_lock:
                    result = sc.load_save(save_id)
                game_logger.log_save("load", save_id, result.get("success", True))
                return self._json(result)
            if p.path == "/api/newgame":
                sc = _get_scenario()
                with _business_lock:
                    result = sc.new_game()
                game_logger.log_save("newgame", "", True)
                return self._json(result)
            if p.path == "/api/delete_save":
                sc = _get_scenario()
                save_id = body.get("save_id", "")
                if not save_id:
                    return self._json({"error": "save_id required"}, 400)
                with _business_lock:
                    result = sc.delete_save(save_id)
                game_logger.log_save("delete", save_id, result.get("success", True))
                return self._json(result)
            if p.path == "/api/reset":
                global _scenario
                with _scenario_lock:
                    _scenario = None
                _preinit()
                game_logger.log_save("reset", "", True)
                return self._json({"status": "reset"})
            if p.path == "/api/mode":
                sc = _get_scenario()
                mode = body.get("mode", "")
                if mode in ("brainary", "baseline"):
                    with _business_lock:
                        sc.switch_mode(mode)
                    game_logger.log_quest("mode_switch", f"模式切换: {mode}", "", True)
                    return self._json({"status": "ok", "mode": sc.current_mode})
                return self._json({"error": "invalid mode"}, 400)
            if p.path == "/api/sharing":
                sc = _get_scenario()
                sharing = body.get("sharing", "")
                if sharing in ("abstract", "realistic"):
                    with _business_lock:
                        sc.switch_sharing_mode(sharing)
                    game_logger.log_quest("sharing_switch", f"信息共享切换: {sharing}", "", True)
                    return self._json({"status": "ok", "sharing": sc.sharing_mode})
                return self._json({"error": "invalid sharing mode"}, 400)
            if p.path == "/api/buy":
                npc_id = body.get("npc", "")
                item_name = body.get("item", "")
                if not npc_id or not item_name:
                    return self._json({"error": "npc and item required"}, 400)
                sc = _get_scenario()
                with _business_lock:
                    result = sc.buy_item(npc_id, item_name)
                game_logger.log_quest("purchase",
                                      f"商店购买: {item_name} (NPC: {npc_id})",
                                      npc_id, "error" not in result)
                return self._json(result)
            if p.path == "/api/buy_bundle":
                npc_id = body.get("npc", "")
                bundle_id = body.get("bundle", "")
                if not npc_id or not bundle_id:
                    return self._json({"error": "npc and bundle required"}, 400)
                sc = _get_scenario()
                with _business_lock:
                    result = sc.buy_bundle(npc_id, bundle_id)
                game_logger.log_quest("purchase",
                                      f"商店购买套装: {bundle_id} (NPC: {npc_id})",
                                      npc_id, "error" not in result)
                return self._json(result)
            return self._json({"error": "not found", "path": p.path}, 404)
        except Exception as e:
            traceback.print_exc()
            game_logger.log_error("POST " + p.path, str(e))
            return self._error(str(e), 500)

    def log_message(self, format, *args):
        pass  # Suppress default logging


def run_server(port: int = 8080):
    print(f"\n  BrainaryMAS API: http://localhost:{port}")
    print(f"  浏览器打开 http://localhost:{port} 开始游戏")
    print(f"  API 文档: http://localhost:{port}/api/docs")
    print(f"  调试面板: http://localhost:{port}/debug")
    print(f"  按 Ctrl+C 停止\n")

    # Pre-initialize scenario in background
    _preinit()

    server = ThreadingHTTPServer(("0.0.0.0", port), APIHandler)
    server.daemon_threads = True

    # Graceful shutdown via signal — only register when running in the main thread.
    # In --debug mode, run_server() is called inside a background thread where
    # signal.signal() raises ValueError. We fall back to KeyboardInterrupt there.
    def _shutdown(signum, frame):
        print("\n  正在关闭服务器...", flush=True)
        threading.Thread(target=server.shutdown, daemon=True).start()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT, _shutdown)
        signal.signal(signal.SIGTERM, _shutdown)

    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        print("  服务器已停止。")


if __name__ == "__main__":
    run_server()
