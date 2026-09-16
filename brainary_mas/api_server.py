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


# ── Debug Dashboard HTML ──────────────────────────────────
def _build_debug_html() -> str:
    """Build a real-time debug dashboard page."""
    return r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BrainaryMAS Debug Dashboard</title>
<style>
:root{--bg:#f5f2ed;--panel:#fff;--card:#faf7f2;--text:#5c5852;--muted:#8a857e;
--accent:#a07b5c;--accent2:#6b8e8e;--red:#c47b6c;--green:#6b9e7e;--orange:#c4956a;
--border:#e2ddd4;--mono:"Courier New","Consolas",monospace;--sans:"Segoe UI","Microsoft YaHei",sans-serif}
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:var(--sans);background:var(--bg);color:var(--text);padding:20px}
.header{display:flex;align-items:center;justify-content:space-between;margin-bottom:20px;padding-bottom:16px;border-bottom:2px solid var(--border)}
.header h1{font-size:22px;font-weight:300;color:var(--accent);letter-spacing:3px}
.header .links a{color:var(--accent);text-decoration:none;font-size:14px;margin-left:16px}
.header .links a:hover{text-decoration:underline}
.layout{display:grid;grid-template-columns:1fr 2fr;gap:16px;max-width:1400px;margin:0 auto}
.stats-panel{background:var(--panel);border:1px solid var(--border);border-radius:6px;padding:20px}
.stats-panel h2{font-size:16px;color:var(--accent);margin-bottom:16px;letter-spacing:2px}
.stat-item{display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--border);font-size:14px}
.stat-item:last-child{border-bottom:none}
.stat-item .label{color:var(--muted)}
.stat-item .value{font-family:var(--mono);font-weight:bold;color:var(--text)}
.event-type-chart{margin-top:16px}
.event-bar{display:flex;align-items:center;gap:8px;margin-bottom:6px;font-size:13px}
.event-bar .name{width:80px;color:var(--muted);font-family:var(--mono)}
.event-bar .bar{flex:1;height:18px;background:var(--card);border-radius:3px;overflow:hidden;border:1px solid var(--border)}
.event-bar .fill{height:100%;transition:width .5s}
.event-bar .count{width:40px;text-align:right;font-family:var(--mono);font-weight:bold}
.log-panel{background:var(--panel);border:1px solid var(--border);border-radius:6px;padding:20px;display:flex;flex-direction:column;max-height:80vh}
.log-panel h2{font-size:16px;color:var(--accent);margin-bottom:16px;letter-spacing:2px;display:flex;align-items:center;gap:10px}
.log-panel h2 .live-dot{width:8px;height:8px;background:var(--green);border-radius:50%;animation:pulse 2s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.3}}
.log-list{flex:1;overflow-y:auto;font-family:var(--mono);font-size:13px}
.log-entry{padding:8px 12px;margin-bottom:4px;border-left:3px solid var(--border);background:var(--card);border-radius:0 4px 4px 0;transition:all .2s}
.log-entry:hover{background:var(--bg)}
.log-entry .time{color:var(--muted);font-size:11px}
.log-entry .type{display:inline-block;padding:1px 8px;font-size:11px;font-weight:bold;border-radius:3px;margin:0 6px}
.log-entry.dialogue{border-left-color:var(--accent2)}
.log-entry.dialogue .type{background:rgba(107,142,142,.12);color:var(--accent2)}
.log-entry.quest{border-left-color:var(--accent)}
.log-entry.quest .type{background:rgba(160,123,92,.12);color:var(--accent)}
.log-entry.memory{border-left-color:var(--green)}
.log-entry.memory .type{background:rgba(107,158,126,.12);color:var(--green)}
.log-entry.gossip{border-left-color:var(--orange)}
.log-entry.gossip .type{background:rgba(196,149,106,.12);color:var(--orange)}
.log-entry.save{border-left-color:#6b8e8e}
.log-entry.save .type{background:rgba(107,142,142,.12);color:#6b8e8e}
.log-entry.error{border-left-color:var(--red)}
.log-entry.error .type{background:rgba(196,123,108,.1);color:var(--red)}
.log-entry.npc_state{border-left-color:var(--muted)}
.log-entry.npc_state .type{background:rgba(138,133,126,.12);color:var(--muted)}
.log-entry .summary{color:var(--text);font-size:13px;margin-top:2px}
.log-entry .details{color:var(--muted);font-size:12px;margin-top:2px;white-space:pre-wrap;word-break:break-all}
.filter-bar{display:flex;gap:8px;margin-bottom:12px;flex-wrap:wrap}
.filter-btn{padding:4px 12px;font-size:12px;border:1px solid var(--border);background:var(--card);color:var(--muted);cursor:pointer;border-radius:3px;font-family:var(--mono);transition:all .2s}
.filter-btn:hover{border-color:var(--accent);color:var(--accent)}
.filter-btn.active{background:var(--accent);color:#fff;border-color:var(--accent)}
</style>
</head>
<body>
<div class="header">
  <h1>Debug Dashboard</h1>
  <div class="links"><a href="/">&larr; 返回游戏</a><a href="/api/docs">API 文档</a></div>
</div>
<div class="layout">
  <div class="stats-panel">
    <h2>STATISTICS</h2>
    <div id="statsContent">Loading...</div>
    <div class="event-type-chart" id="eventTypeChart"></div>
  </div>
  <div class="log-panel">
    <h2><span class="live-dot"></span> LIVE LOGS</h2>
    <div class="filter-bar" id="filterBar">
      <button class="filter-btn active" data-type="">ALL</button>
      <button class="filter-btn" data-type="dialogue">DIALOGUE</button>
      <button class="filter-btn" data-type="quest">QUEST</button>
      <button class="filter-btn" data-type="memory">MEMORY</button>
      <button class="filter-btn" data-type="gossip">GOSSIP</button>
      <button class="filter-btn" data-type="save">SAVE</button>
      <button class="filter-btn" data-type="error">ERROR</button>
    </div>
    <div class="log-list" id="logList">Loading...</div>
  </div>
</div>
<script>
let currentFilter = "";
async function loadData() {
  try {
    const [statsRes, logsRes] = await Promise.all([
      fetch("/api/debug/stats"), fetch("/api/debug?count=100" + (currentFilter ? "&type=" + currentFilter : ""))
    ]);
    const stats = await statsRes.json();
    const logs = await logsRes.json();
    renderStats(stats);
    renderLogs(logs.logs || []);
  } catch(e) { console.error(e); }
}
function renderStats(s) {
  let html = '<div class="stat-item"><span class="label">Total Events</span><span class="value">' + s.total_events + '</span></div>';
  html += '<div class="stat-item"><span class="label">Buffered</span><span class="value">' + s.buffered_events + '/' + s.buffer_size + '</span></div>';
  if (s.latest_timestamp) {
    html += '<div class="stat-item"><span class="label">Latest Event</span><span class="value">' + s.latest_event_type + '</span></div>';
  }
  html += '<div class="stat-item"><span class="label">Last Update</span><span class="value">' + new Date(s.latest_timestamp * 1000).toLocaleTimeString("zh-CN") + '</span></div>';
  document.getElementById("statsContent").innerHTML = html;
  const types = s.events_by_type || {};
  const maxCount = Math.max(...Object.values(types), 1);
  let chartHtml = "";
  const colors = {dialogue:"#6b8e8e",quest:"#a07b5c",memory:"#6b9e7e",gossip:"#c4956a",save:"#6b8e8e",error:"#c47b6c",npc_state:"#8a857e"};
  for (const [type, count] of Object.entries(types).sort((a,b) => b[1]-a[1])) {
    const pct = (count / maxCount * 100).toFixed(0);
    chartHtml += '<div class="event-bar"><span class="name">' + type.toUpperCase() + '</span><div class="bar"><div class="fill" style="width:' + pct + '%;background:' + (colors[type]||"#8a857e") + '"></div></div><span class="count">' + count + '</span></div>';
  }
  document.getElementById("eventTypeChart").innerHTML = chartHtml || '<div style="color:var(--muted);font-size:13px;padding:8px 0">暂无数据</div>';
}
function renderLogs(logs) {
  if (!logs.length) { document.getElementById("logList").innerHTML = '<div style="color:var(--muted);text-align:center;padding:20px">暂无日志</div>'; return; }
  document.getElementById("logList").innerHTML = logs.map(l => {
    const t = new Date(l.timestamp * 1000).toLocaleTimeString("zh-CN");
    let details = "";
    if (l.details) { for (const [k,v] of Object.entries(l.details)) { details += k + ": " + v + "\\n"; } }
    return '<div class="log-entry ' + l.event_type + '"><span class="time">' + t + '</span><span class="type">' + l.event_type.toUpperCase() + '</span><div class="summary">' + escapeHtml(l.summary) + '</div>' + (details ? '<div class="details">' + escapeHtml(details.trim()) + '</div>' : '') + '</div>';
  }).join("");
}
function escapeHtml(s) { if(!s) return ""; return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;"); }
document.getElementById("filterBar").addEventListener("click", e => {
  if (e.target.classList.contains("filter-btn")) {
    document.querySelectorAll(".filter-btn").forEach(b => b.classList.remove("active"));
    e.target.classList.add("active");
    currentFilter = e.target.dataset.type;
    loadData();
  }
});
loadData();
setInterval(loadData, 2000);
</script>
</body>
</html>"""


# ── Frontend HTML ────────────────────────────────────────
ROOT_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BrainaryMAS - 遗忘之村</title>
<style>
/* ═══════════════════════════════════════════════════════
   LIGHT MODE UI // FORGOTTEN VILLAGE // BRAINARYMAS
   Eye-friendly: low saturation, low contrast, larger fonts
   ═══════════════════════════════════════════════════════ */
:root{
  --bg:#f5f2ed;--bg2:#efebe4;--panel:#ffffff;--card:#faf7f2;--card-hover:#f2eee7;
  --accent:#a07b5c;--accent-hover:#8e6b4e;--accent-light:#a07b5c14;
  --accent2:#6b8e8e;--accent2-light:#6b8e8e14;
  --text:#5c5852;--text-light:#8a857e;--muted:#b5afa6;
  --gold:#a07b5c;--gold-light:#a07b5c10;
  --green:#6b9e7e;--red:#c47b6c;--orange:#c4956a;
  --border:#e2ddd4;--border-light:#ebe7e0;
  --shadow:0 1px 8px rgba(92,88,82,.06);
  --shadow-md:0 2px 16px rgba(92,88,82,.08);
  --radius:4px;--radius-sm:3px;
  --clip:polygon(0 0,calc(100% - 12px) 0,100% 12px,100% 100%,12px 100%,0 calc(100% - 12px));
  --clip-sm:polygon(0 0,calc(100% - 8px) 0,100% 8px,100% 100%,8px 100%,0 calc(100% - 8px));
  --clip-btn:polygon(0 0,calc(100% - 8px) 0,100% 8px,100% 100%,8px 100%,0 calc(100% - 8px));
  --clip-tag:polygon(0 0,100% 0,100% calc(100% - 4px),calc(100% - 4px) 100%,0 100%);
  --mono:"Courier New","SF Mono","Consolas",monospace;
  --sans:"Segoe UI","Microsoft YaHei","Noto Sans SC",sans-serif;
}
*{margin:0;padding:0;box-sizing:border-box}
html,body{height:100%}
body{font-family:var(--sans);background:var(--bg);color:var(--text);height:100vh;overflow:hidden;position:relative}

/* ── Subtle paper texture (very light, eye-friendly) ── */
body::before{content:"";position:fixed;inset:0;background:repeating-linear-gradient(0deg,transparent,transparent 3px,rgba(160,123,92,.006) 3px,rgba(160,123,92,.006) 4px);pointer-events:none;z-index:9999}
/* ── No grid overlay in light mode ── */

/* ── Corner bracket utility ── */
.corner-brackets{position:relative}
.corner-brackets::before,.corner-brackets::after{content:"";position:absolute;width:14px;height:14px;border-color:var(--accent);pointer-events:none;z-index:1}
.corner-brackets::before{top:-1px;left:-1px;border-top:2px solid;border-left:2px solid}
.corner-brackets::after{bottom:-1px;right:-1px;border-bottom:2px solid;border-right:2px solid}

/* ═══ MAIN MENU SCREEN ═══ */
.menu-screen{position:fixed;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;z-index:50;background:radial-gradient(ellipse at 50% 40%,#fdfbf7 0%,#f5f2ed 70%);transition:opacity .5s}
.menu-screen.hidden{opacity:0;pointer-events:none}
.menu-screen::before{content:"";position:absolute;inset:0;background:linear-gradient(135deg,transparent 30%,rgba(160,123,92,.02) 50%,transparent 70%);pointer-events:none}
.menu-screen::after{content:"";position:absolute;top:0;left:0;right:0;height:1px;background:linear-gradient(90deg,transparent 5%,var(--accent) 50%,transparent 95%);opacity:.3}

.menu-card{background:var(--panel);clip-path:var(--clip);padding:52px 56px;box-shadow:var(--shadow-md),inset 0 1px 0 rgba(255,255,255,.03);text-align:center;max-width:480px;width:90%;border:1px solid var(--border);position:relative}
.menu-card::before{content:"";position:absolute;top:0;left:0;right:0;height:2px;background:linear-gradient(90deg,transparent,var(--accent) 30%,var(--accent) 70%,transparent)}
.menu-card::after{content:"";position:absolute;bottom:0;left:0;right:0;height:1px;background:linear-gradient(90deg,transparent,var(--accent2) 30%,var(--accent2) 70%,transparent);opacity:.5}

.menu-card .deco-top{position:absolute;top:8px;left:8px;width:18px;height:18px;border-top:1px solid var(--accent);border-left:1px solid var(--accent);opacity:.6}
.menu-card .deco-bot{position:absolute;bottom:8px;right:8px;width:18px;height:18px;border-bottom:1px solid var(--accent2);border-right:1px solid var(--accent2);opacity:.6}

.menu-card .game-title{font-size:32px;font-weight:300;letter-spacing:12px;margin-bottom:8px;color:var(--accent);text-transform:uppercase;text-shadow:0 0 20px rgba(160,123,92,.12);padding-left:12px}
.menu-card .game-sub{font-size:12px;color:var(--muted);margin-bottom:10px;letter-spacing:4px;font-family:var(--mono)}
.menu-card .game-tag{font-size:11px;color:var(--accent2);margin-bottom:44px;letter-spacing:5px;font-family:var(--mono);opacity:.6}

.menu-btn{display:block;width:100%;padding:18px;margin-bottom:14px;clip-path:var(--clip-btn);border:none;font-size:15px;font-weight:600;cursor:pointer;transition:all .3s;font-family:var(--sans);letter-spacing:3px;position:relative;overflow:hidden;text-transform:uppercase}
.menu-btn::after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,transparent,rgba(255,255,255,.12),transparent);transform:translateX(-100%);transition:transform .6s}
.menu-btn:hover::after{transform:translateX(100%)}
.menu-btn.primary{background:var(--accent);color:#fff}
.menu-btn.primary:hover{background:var(--accent-hover);box-shadow:0 0 16px rgba(160,123,92,.2)}
.menu-btn.secondary{background:transparent;color:var(--accent2);border:1px solid var(--accent2)}
.menu-btn.secondary:hover{background:var(--accent2-light);box-shadow:0 0 12px rgba(107,142,142,.12)}
.menu-btn.danger{background:transparent;color:var(--text-light);border:1px solid var(--border)}
.menu-btn.danger:hover{background:rgba(196,123,108,.06);color:var(--red);border-color:var(--red)}
.menu-btn:disabled{opacity:.4;cursor:default}

/* ── Save List Panel ── */
.save-list-panel{margin-top:24px;text-align:left}
.save-list-panel .panel-title{font-size:13px;font-weight:bold;color:var(--accent);margin-bottom:14px;letter-spacing:3px;font-family:var(--mono);display:flex;align-items:center;gap:8px}
.save-list-panel .panel-title::after{content:"";flex:1;height:1px;background:linear-gradient(90deg,var(--accent),transparent)}
.save-item{background:var(--card);padding:16px 18px;margin-bottom:8px;display:flex;align-items:center;justify-content:space-between;border:1px solid var(--border);transition:all .25s;border-left:2px solid var(--accent2);clip-path:var(--clip-sm);position:relative}
.save-item:hover{border-color:var(--accent);background:var(--card-hover);border-left-color:var(--accent);box-shadow:0 0 8px rgba(160,123,92,.06)}
.save-item .info{flex:1;min-width:0}
.save-item .save-name{font-size:15px;font-weight:bold;color:var(--text)}
.save-item .save-meta{font-size:12px;color:var(--muted);margin-top:4px;font-family:var(--mono);letter-spacing:.5px}
.save-item .save-actions{display:flex;gap:6px;flex-shrink:0}
.save-item .mini-btn{padding:8px 18px;border:1px solid var(--border);background:transparent;color:var(--text-light);font-size:13px;cursor:pointer;transition:all .2s;font-family:var(--mono);letter-spacing:1px;clip-path:var(--clip-sm)}
.save-item .mini-btn:hover{background:var(--accent);color:#fff;border-color:var(--accent)}
.save-item .mini-btn.del:hover{background:var(--red);color:#fff;border-color:var(--red)}
.save-empty{text-align:center;color:var(--muted);font-size:14px;padding:24px;font-family:var(--mono);letter-spacing:1px}

/* ═══ GAME SCREEN ═══ */
.game-screen{display:flex;height:100vh;opacity:0;transition:opacity .5s}
.game-screen.visible{opacity:1}

/* ── Sidebar ── */
.sidebar{width:264px;background:var(--panel);display:flex;flex-direction:column;flex-shrink:0;border-right:1px solid var(--border);position:relative;z-index:5}
.sidebar::after{content:"";position:absolute;top:0;right:0;bottom:0;width:1px;background:linear-gradient(180deg,transparent,var(--accent) 15%,var(--accent2) 85%,transparent);opacity:.2}
.sidebar-header{padding:24px 16px 20px;text-align:center;border-bottom:1px solid var(--border);position:relative}
.sidebar-header::after{content:"";position:absolute;bottom:-1px;left:50%;transform:translateX(-50%);width:40%;height:1px;background:linear-gradient(90deg,transparent,var(--accent),transparent)}
.sidebar-header .logo{font-size:18px;font-weight:300;color:var(--accent);letter-spacing:6px;text-transform:uppercase;padding-left:6px}
.sidebar-header .sub{font-size:11px;color:var(--muted);margin-top:6px;font-family:var(--mono);letter-spacing:3px}
.sidebar-header .sys-tag{font-size:10px;color:var(--accent2);margin-top:3px;font-family:var(--mono);letter-spacing:2px;opacity:.5}
.npc-list{flex:1;overflow-y:auto;padding:10px}
.npc-card{background:var(--card);padding:15px 16px;margin-bottom:7px;cursor:pointer;transition:all .25s;border:1px solid var(--border);border-left:3px solid transparent;display:flex;align-items:center;gap:11px;clip-path:var(--clip-sm);position:relative}
.npc-card:hover{background:var(--card-hover);border-left-color:var(--accent2);transform:translateX(2px);box-shadow:0 0 6px rgba(107,142,142,.06)}
.npc-card.active{border-left-color:var(--accent);background:var(--accent-light);box-shadow:inset 0 0 16px rgba(160,123,92,.04),0 0 8px rgba(160,123,92,.06)}
.npc-card.active::after{content:"";position:absolute;right:0;top:50%;transform:translateY(-50%);width:2px;height:65%;background:var(--accent);box-shadow:0 0 6px rgba(160,123,92,.3)}
.npc-avatar{width:44px;height:44px;display:flex;align-items:center;justify-content:center;font-size:22px;flex-shrink:0;background:var(--bg2);border:1px solid var(--border);clip-path:var(--clip-sm);position:relative}
.npc-info{flex:1;min-width:0}
.npc-info .name{font-size:15px;font-weight:600;margin-bottom:3px;color:var(--text);letter-spacing:.5px}
.npc-info .role{font-size:11px;color:var(--accent2);font-family:var(--mono);letter-spacing:1.5px;text-transform:uppercase}
.npc-info .greeting{font-size:13px;color:var(--text-light);margin-top:3px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.npc-detail-btn{width:26px;height:26px;border:1px solid var(--border);background:transparent;color:var(--muted);cursor:pointer;font-size:12px;display:flex;align-items:center;justify-content:center;flex-shrink:0;transition:all .2s;font-family:var(--mono);font-style:italic;font-weight:bold}
.npc-detail-btn:hover{background:var(--accent2);color:#fff;border-color:var(--accent2)}
.npc-history-badge{font-size:11px;color:var(--accent);margin-top:3px;font-family:var(--mono);letter-spacing:1px;display:inline-block;padding:2px 8px;background:var(--accent-light);border:1px solid var(--accent);clip-path:var(--clip-tag)}

/* ── Main Area ── */
.main{flex:1;display:flex;flex-direction:column;min-width:0;background:var(--bg);position:relative}
.main::before{content:"";position:absolute;top:0;left:0;right:0;height:1px;background:linear-gradient(90deg,transparent,var(--accent2) 20%,var(--accent) 50%,var(--accent2) 80%,transparent);opacity:.25;z-index:1}
.topbar{background:var(--panel);padding:12px 20px;display:flex;align-items:center;gap:12px;border-bottom:1px solid var(--border);flex-shrink:0;position:relative;z-index:2}
.topbar .quest-btn{font-size:14px;color:var(--text-light);flex:1;display:flex;align-items:center;gap:10px;cursor:pointer;padding:11px 18px;transition:all .25s;background:var(--card);border:1px solid var(--border);border-left:2px solid var(--accent);clip-path:var(--clip-sm)}
.topbar .quest-btn:hover{border-color:var(--accent);background:var(--card-hover);color:var(--text);box-shadow:0 0 6px rgba(160,123,92,.06)}
.topbar .quest-btn .icon{font-size:16px;color:var(--accent)}
.topbar .quest-btn .progress-mini{font-size:12px;color:var(--accent);font-weight:bold;margin-left:auto;background:var(--accent-light);padding:3px 10px;font-family:var(--mono);letter-spacing:1px;border:1px solid var(--accent);clip-path:var(--clip-tag)}
.topbar .icon-btn{width:40px;height:40px;border:1px solid var(--border);background:var(--card);color:var(--text-light);cursor:pointer;display:flex;align-items:center;justify-content:center;font-size:17px;transition:all .25s;font-family:inherit;clip-path:var(--clip-sm)}
.topbar .icon-btn:hover{background:var(--accent);color:#fff;border-color:var(--accent)}
.topbar .icon-btn.menu-btn-top{background:var(--accent);color:#fff;border-color:var(--accent)}
.topbar .icon-btn.menu-btn-top:hover{background:var(--accent-hover)}
/* ── Gold & Inventory display in topbar ── */
.topbar .gold-display{display:flex;align-items:center;gap:6px;padding:10px 16px;background:var(--card);border:1px solid var(--border);border-left:2px solid var(--gold);font-size:15px;color:var(--gold);font-weight:bold;font-family:var(--mono);letter-spacing:1px;clip-path:var(--clip-sm);transition:all .25s;cursor:default}
.topbar .gold-display .coin-icon{font-size:17px}
.topbar .gold-display.flash-gain{animation:goldGain .8s ease}
.topbar .gold-display.flash-loss{animation:goldLoss .8s ease}
@keyframes goldGain{0%,100%{background:var(--card);border-left-color:var(--gold)}50%{background:var(--gold-light);border-left-color:var(--green);color:var(--green)}}
@keyframes goldLoss{0%,100%{background:var(--card);border-left-color:var(--gold)}50%{background:rgba(196,123,108,.08);border-left-color:var(--red);color:var(--red)}}
.topbar .inv-btn{width:40px;height:40px;border:1px solid var(--border);background:var(--card);color:var(--text-light);cursor:pointer;display:flex;align-items:center;justify-content:center;font-size:17px;transition:all .25s;font-family:inherit;clip-path:var(--clip-sm);position:relative}
.topbar .inv-btn:hover{background:var(--accent2);color:#fff;border-color:var(--accent2)}
.topbar .inv-btn .inv-badge{position:absolute;top:-4px;right:-4px;background:var(--accent);color:#fff;font-size:10px;font-weight:bold;min-width:16px;height:16px;display:flex;align-items:center;justify-content:center;padding:0 4px;border-radius:8px;font-family:var(--sans)}

/* ── Game Menu Dropdown ── */
.menu-wrapper{position:relative}
.game-menu-dropdown{position:absolute;top:calc(100% + 8px);right:0;background:var(--panel);box-shadow:var(--shadow-md);border:1px solid var(--border);min-width:220px;z-index:300;opacity:0;pointer-events:none;transform:translateY(-8px);transition:all .3s ease;overflow:hidden;clip-path:var(--clip-sm)}
.game-menu-dropdown::before{content:"";position:absolute;top:0;left:0;right:0;height:2px;background:linear-gradient(90deg,var(--accent),var(--accent2))}
.game-menu-dropdown.show{opacity:1;pointer-events:auto;transform:translateY(0)}
.menu-dropdown-header{display:flex;align-items:center;justify-content:space-between;padding:15px 17px 13px;border-bottom:1px solid var(--border);font-size:13px;font-weight:bold;color:var(--accent);letter-spacing:3px;font-family:var(--mono);text-transform:uppercase}
.menu-close{cursor:pointer;color:var(--muted);font-size:20px;line-height:1;padding:2px 4px;transition:all .2s}
.menu-close:hover{color:var(--red)}
.menu-dropdown-item{display:flex;align-items:center;gap:11px;padding:14px 17px;cursor:pointer;font-size:14px;color:var(--text-light);transition:all .2s;border-left:2px solid transparent;letter-spacing:.5px}
.menu-dropdown-item:hover{background:var(--accent-light);color:var(--accent);border-left-color:var(--accent);padding-left:19px}
.menu-dropdown-item.danger:hover{background:rgba(196,123,108,.06);color:var(--red);border-left-color:var(--red)}
.menu-item-icon{font-size:16px;width:20px;text-align:center;flex-shrink:0}
.menu-dropdown-divider{height:1px;background:var(--border);margin:4px 0}

/* ── Chat Area ── */
.chat-area{flex:1;overflow-y:auto;padding:28px 30px;display:flex;flex-direction:column;gap:16px;position:relative}
.chat-area::before{content:"";flex:0}
.msg{max-width:72%;padding:15px 22px;font-size:16px;line-height:1.75;animation:fadeIn .35s ease;word-break:break-word;position:relative}
.msg.npc{align-self:flex-start;background:var(--card);border:1px solid var(--border);border-left:2px solid var(--accent2);clip-path:var(--clip-sm)}
.msg.player{align-self:flex-end;background:var(--accent);color:#fff;border-right:2px solid var(--accent-hover);clip-path:var(--clip-sm);font-weight:500}
.msg .sender{font-size:11px;color:var(--accent2);margin-bottom:6px;font-family:var(--mono);letter-spacing:2px;text-transform:uppercase}
.msg.notice{align-self:center;background:var(--gold-light);color:var(--accent);font-size:14px;padding:11px 24px;max-width:90%;border:1px solid var(--accent);border-left:2px solid var(--accent);clip-path:var(--clip-sm);font-family:var(--mono);letter-spacing:1px}
.msg.system{align-self:center;background:var(--card);color:var(--text-light);font-size:13px;padding:8px 20px;max-width:90%;border:1px solid var(--border);font-family:var(--mono);letter-spacing:1px}
.msg.gossip{align-self:center;background:var(--accent2-light);color:var(--accent2);font-size:14px;padding:11px 24px;max-width:90%;border:1px solid var(--accent2);border-left:2px solid var(--accent2);clip-path:var(--clip-sm);animation:fadeIn .4s ease}
.typing{align-self:flex-start;display:flex;gap:6px;padding:15px 22px;background:var(--card);border:1px solid var(--border);border-left:2px solid var(--accent2);clip-path:var(--clip-sm)}
.typing span{width:8px;height:8px;background:var(--accent);animation:bounce .6s infinite alternate}
.typing span:nth-child(2){animation-delay:.15s}
.typing span:nth-child(3){animation-delay:.3s}
@keyframes bounce{from{opacity:.3;transform:translateY(0)}to{opacity:1;transform:translateY(-5px)}}
@keyframes fadeIn{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:translateY(0)}}

/* ── Input Bar ── */
.input-bar{background:var(--panel);padding:14px 20px;display:flex;gap:12px;border-top:1px solid var(--border);flex-shrink:0;position:relative}
.input-bar::before{content:"";position:absolute;top:0;left:0;right:0;height:1px;background:linear-gradient(90deg,transparent,var(--accent),transparent);opacity:.2}
.input-bar input{flex:1;padding:14px 22px;border:1px solid var(--border);background:var(--bg2);color:var(--text);font-size:16px;outline:none;transition:all .25s;font-family:inherit;clip-path:var(--clip-sm)}
.input-bar input:focus{border-color:var(--accent);background:var(--card);box-shadow:0 0 6px rgba(160,123,92,.08)}
.input-bar input::placeholder{color:var(--muted)}
.input-bar input:disabled{opacity:.5}
.input-bar button{padding:14px 36px;border:none;background:var(--accent);color:#fff;font-size:15px;cursor:pointer;font-weight:bold;transition:all .25s;font-family:inherit;letter-spacing:3px;clip-path:var(--clip-btn);text-transform:uppercase}
.input-bar button:hover:not(:disabled){background:var(--accent-hover);box-shadow:0 0 8px rgba(160,123,92,.15)}
.input-bar button:disabled{opacity:.4;cursor:default}

/* ── Preset Bar (快捷预设) ── */
.preset-bar{background:var(--bg2);padding:8px 20px;display:flex;gap:8px;flex-wrap:wrap;border-top:1px solid var(--border);flex-shrink:0;max-height:0;overflow:hidden;transition:max-height .3s ease,padding .3s ease;padding-top:0;padding-bottom:0}
.preset-bar.show{max-height:120px;padding-top:8px;padding-bottom:8px}
.preset-btn{padding:6px 14px;border:1px solid var(--border);background:var(--card);color:var(--text-light);font-size:13px;cursor:pointer;transition:all .2s;font-family:inherit;clip-path:var(--clip-sm);white-space:nowrap}
.preset-btn:hover{border-color:var(--accent2);color:var(--text);background:var(--card-hover)}
.preset-btn:disabled{opacity:.4;cursor:default}
.preset-btn .num{color:var(--accent2);font-weight:bold;margin-right:4px}

/* ── Auto Demo ── */
.topbar .auto-demo-btn{padding:8px 16px;border:2px solid var(--accent2);background:var(--accent2);color:#fff;font-size:13px;cursor:pointer;transition:all .2s;font-family:inherit;clip-path:var(--clip-sm);white-space:nowrap;font-weight:bold;display:flex;align-items:center;gap:5px;letter-spacing:1px}
.topbar .auto-demo-btn:hover{background:var(--accent);border-color:var(--accent);box-shadow:0 0 8px rgba(107,142,142,.3)}
.topbar .auto-demo-btn.stop{background:#c0584f;border-color:#c0584f;animation:demoPulse 1.5s infinite}
.topbar .auto-demo-btn:disabled{opacity:.4;cursor:default}
@keyframes demoPulse{0%,100%{box-shadow:0 0 4px rgba(192,88,79,.3)}50%{box-shadow:0 0 12px rgba(192,88,79,.5)}}
.auto-demo-status{position:fixed;top:60px;right:20px;z-index:1000;background:var(--card);border:1px solid var(--accent2);border-left:3px solid var(--accent2);padding:10px 18px;font-size:13px;color:var(--text);clip-path:var(--clip-sm);box-shadow:0 4px 16px rgba(0,0,0,.12);display:none;max-width:360px}
.auto-demo-status.show{display:block}
.auto-demo-status .step{color:var(--accent2);font-weight:bold;font-size:12px;margin-bottom:2px}
.auto-demo-status .desc{color:var(--text-light)}

/* ── Menu Mode Selection ── */
.menu-mode-select{margin-bottom:24px;text-align:left}
.menu-mode-select .panel-label{font-size:11px;color:var(--accent2);font-family:var(--mono);letter-spacing:2px;text-transform:uppercase;margin-bottom:8px;margin-top:16px;display:flex;align-items:center;gap:6px}
.menu-mode-select .panel-label::before{content:"";width:3px;height:12px;background:var(--accent2);display:inline-block}
.menu-mode-select .panel-label:first-child{margin-top:0}
.menu-mode-select .mode-toggle-group{display:flex;gap:6px}
.menu-mode-select .mode-toggle{flex:1;padding:12px 8px;border:1px solid var(--border);background:var(--bg2);color:var(--text-light);font-size:13px;cursor:pointer;transition:all .25s;font-family:var(--sans);text-align:center;clip-path:var(--clip-sm);letter-spacing:1px}
.menu-mode-select .mode-toggle:hover{border-color:var(--accent2);color:var(--text);background:var(--card-hover)}
.menu-mode-select .mode-toggle.active{background:var(--accent);color:#fff;border-color:var(--accent);font-weight:600}
.menu-mode-select .mode-hint{font-size:11px;color:var(--muted);margin-top:6px;line-height:1.5}

/* ── Locked mode panel (in-game) ── */
.mode-panel.locked .mode-toggle{cursor:not-allowed;opacity:.7}
.mode-panel.locked .mode-toggle:hover{border-color:var(--border);color:var(--text-light);background:var(--bg2)}
.mode-panel.locked .mode-toggle.active:hover{background:var(--accent);color:#fff;border-color:var(--accent)}
.mode-panel .lock-hint{font-size:10px;color:var(--muted);margin-top:6px;font-family:var(--mono);letter-spacing:1px;display:none}
.mode-panel.locked .lock-hint{display:block}

/* ── Status Bar ── */
.status-bar{background:var(--bg2);padding:9px 20px;font-size:12px;color:var(--muted);display:flex;gap:18px;border-top:1px solid var(--border);flex-shrink:0;overflow-x:auto;white-space:nowrap;font-family:var(--mono);letter-spacing:1px}
.status-bar .item{display:flex;align-items:center;gap:6px}
.status-bar .dot{width:6px;height:6px;background:var(--green);box-shadow:0 0 4px rgba(107,158,126,.3)}
.status-bar .dot.pulse{animation:dotPulse 2s infinite}
@keyframes dotPulse{0%,100%{opacity:1}50%{opacity:.3}}

/* ── Loading Overlay ── */
.loading-overlay{position:fixed;inset:0;background:var(--bg);display:flex;flex-direction:column;align-items:center;justify-content:center;z-index:100;transition:opacity .4s}
.loading-overlay::before{content:"";position:absolute;inset:0;background:radial-gradient(ellipse at 50% 50%,rgba(160,123,92,.03) 0%,transparent 60%)}
.loading-overlay::after{content:"";position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);width:200px;height:200px;border:1px solid var(--border);clip-path:var(--clip);opacity:.2}
.loading-overlay.hidden{opacity:0;pointer-events:none}
.loading-overlay .spinner{width:48px;height:48px;border:2px solid var(--border);border-top-color:var(--accent);border-right-color:var(--accent2);animation:spin .8s linear infinite;position:relative;z-index:1}
.loading-overlay .spinner::after{content:"";position:absolute;inset:5px;border:1px solid var(--border);border-top-color:var(--accent2);animation:spin 1.2s linear infinite reverse}
.loading-overlay .text{margin-top:22px;color:var(--accent);font-size:13px;font-family:var(--mono);letter-spacing:4px;text-transform:uppercase;z-index:1}
.loading-overlay .deco-text{margin-top:8px;color:var(--muted);font-size:11px;font-family:var(--mono);letter-spacing:3px;z-index:1;opacity:.5}
@keyframes spin{to{transform:rotate(360deg)}}

/* ── Modal ── */
.modal-overlay{position:fixed;inset:0;background:rgba(92,88,82,.4);display:flex;align-items:center;justify-content:center;z-index:200;opacity:0;pointer-events:none;transition:opacity .3s;backdrop-filter:blur(4px)}
.modal-overlay.show{opacity:1;pointer-events:auto}
.modal{background:var(--panel);padding:32px;max-width:560px;width:90%;max-height:80vh;overflow-y:auto;border:1px solid var(--border);box-shadow:var(--shadow-md);position:relative;clip-path:var(--clip);animation:modalIn .35s ease}
.modal::before{content:"";position:absolute;top:0;left:0;right:0;height:2px;background:linear-gradient(90deg,transparent,var(--accent) 20%,var(--accent) 80%,transparent)}
.modal::after{content:"";position:absolute;bottom:0;left:0;right:0;height:1px;background:linear-gradient(90deg,transparent,var(--accent2) 20%,var(--accent2) 80%,transparent);opacity:.3}
.modal .modal-corner-tl{position:absolute;top:6px;left:6px;width:16px;height:16px;border-top:1px solid var(--accent);border-left:1px solid var(--accent);opacity:.4;pointer-events:none}
.modal .modal-corner-br{position:absolute;bottom:6px;right:6px;width:16px;height:16px;border-bottom:1px solid var(--accent2);border-right:1px solid var(--accent2);opacity:.4;pointer-events:none}
@keyframes modalIn{from{opacity:0;transform:translateY(12px) scale(.97)}to{opacity:1;transform:translateY(0) scale(1)}}
.modal h3{font-size:15px;color:var(--accent);margin-bottom:22px;letter-spacing:3px;font-family:var(--mono);text-transform:uppercase;display:flex;align-items:center;gap:10px}
.modal h3::after{content:"";flex:1;height:1px;background:linear-gradient(90deg,var(--accent),transparent)}
.modal .close{float:right;cursor:pointer;color:var(--muted);font-size:22px;line-height:1;transition:all .2s;margin-left:10px}
.modal .close:hover{color:var(--red)}

/* ── NPC Detail Modal ── */
.npc-detail{display:flex;flex-direction:column;gap:18px}
.npc-detail .header{display:flex;align-items:center;gap:16px}
.npc-detail .big-avatar{width:60px;height:60px;display:flex;align-items:center;justify-content:center;font-size:30px;background:var(--bg2);border:1px solid var(--border);clip-path:var(--clip-sm);position:relative}
.npc-detail .big-avatar::after{content:"";position:absolute;inset:3px;border:1px solid var(--accent);clip-path:var(--clip-sm);opacity:.3}
.npc-detail .header-text .title{font-size:19px;font-weight:bold;color:var(--text);letter-spacing:.5px}
.npc-detail .header-text .role{font-size:13px;color:var(--accent2);font-family:var(--mono);letter-spacing:2px;text-transform:uppercase;margin-top:3px}
.npc-detail .section{background:var(--card);padding:16px;border:1px solid var(--border);clip-path:var(--clip-sm);position:relative}
.npc-detail .section::before{content:"";position:absolute;top:0;left:0;width:20px;height:1px;background:var(--accent)}
.npc-detail .section .label{font-size:12px;color:var(--muted);margin-bottom:8px;font-weight:bold;letter-spacing:2px;font-family:var(--mono);text-transform:uppercase}
.npc-detail .section .value{font-size:15px;color:var(--text);line-height:1.65}
.npc-detail .personality-tag{display:inline-block;background:var(--accent-light);color:var(--accent);padding:5px 14px;font-size:13px;margin-right:6px;margin-bottom:5px;border:1px solid var(--accent);font-family:var(--mono);letter-spacing:1px;clip-path:var(--clip-tag)}

/* ── Quest Panel Modal ── */
.quest-panel .quest-line{margin-bottom:18px}
.quest-panel .quest-title{font-size:16px;font-weight:bold;color:var(--text);margin-bottom:13px;display:flex;align-items:center;gap:8px;letter-spacing:1px}
.quest-panel .quest-progress-bar{width:100%;height:3px;background:var(--border);overflow:hidden;margin-bottom:15px;position:relative}
.quest-panel .quest-progress-fill{height:100%;background:linear-gradient(90deg,var(--accent),var(--accent-hover));transition:width .4s ease;box-shadow:0 0 6px rgba(160,123,92,.3)}
.quest-step{display:flex;align-items:flex-start;gap:13px;padding:15px 16px;margin-bottom:7px;cursor:pointer;transition:all .25s;border:1px solid var(--border);clip-path:var(--clip-sm)}
.quest-step:hover{background:var(--card-hover);border-color:var(--accent);box-shadow:0 0 6px rgba(160,123,92,.06)}
.quest-step.completed{opacity:.5}
.quest-step.active{background:var(--accent-light);border-color:var(--accent);border-left:2px solid var(--accent);box-shadow:inset 0 0 14px rgba(160,123,92,.03)}
.quest-step.locked{opacity:.4;cursor:default}
.quest-step.locked:hover{background:transparent;border-color:var(--border)}
.quest-step .step-icon{width:28px;height:28px;display:flex;align-items:center;justify-content:center;font-size:13px;flex-shrink:0;font-weight:bold;border:1px solid var(--border);font-family:var(--mono);clip-path:var(--clip-sm)}
.quest-step.completed .step-icon{background:var(--green);color:#fff;border-color:var(--green)}
.quest-step.active .step-icon{background:var(--accent);color:#fff;border-color:var(--accent);animation:pulse 2s infinite}
.quest-step.locked .step-icon{background:var(--border);color:var(--muted)}
@keyframes pulse{0%,100%{box-shadow:0 0 0 0 rgba(160,123,92,.2)}50%{box-shadow:0 0 0 8px rgba(160,123,92,0)}}
.quest-step .step-content{flex:1}
.quest-step .step-title{font-size:15px;font-weight:bold;color:var(--text)}
.quest-step .step-npc{font-size:12px;color:var(--accent2);margin-top:3px;font-family:var(--mono);letter-spacing:1.5px;text-transform:uppercase}
.quest-step .step-instruction{font-size:14px;color:var(--text-light);margin-top:5px;line-height:1.55}
.quest-step .step-hint{font-size:14px;color:var(--accent);margin-top:9px;padding:10px 14px;background:var(--accent-light);border:1px solid var(--accent);display:none;clip-path:var(--clip-sm)}
.quest-step.expanded .step-hint{display:block}

/* ── Status Modal ── */
.status-card{background:var(--card);padding:16px;margin-bottom:10px;border:1px solid var(--border);border-left:2px solid var(--accent2);clip-path:var(--clip-sm);position:relative}
.status-card::before{content:"";position:absolute;top:0;left:0;width:16px;height:1px;background:var(--accent2)}
.status-card .npc-name{font-size:15px;font-weight:bold;margin-bottom:7px;color:var(--text);letter-spacing:.5px}
.status-card .stat-row{font-size:12px;color:var(--muted);margin-bottom:4px;font-family:var(--mono);letter-spacing:1px}
.status-card .mood-tag{display:inline-block;padding:2px 10px;font-size:12px;margin-left:5px;border:1px solid;font-family:var(--mono);letter-spacing:1px;clip-path:var(--clip-tag)}

/* ── API Docs Modal ── */
.api-endpoint{background:var(--card);padding:13px 16px;margin-bottom:7px;font-family:var(--mono);font-size:13px;display:flex;gap:10px;align-items:center;border:1px solid var(--border);clip-path:var(--clip-sm)}
.api-endpoint .method{padding:4px 10px;font-weight:bold;font-size:12px;letter-spacing:1px;clip-path:var(--clip-tag)}
.api-endpoint .method.GET{background:var(--accent2-light);color:var(--accent2);border:1px solid var(--accent2)}
.api-endpoint .method.POST{background:rgba(196,123,108,.1);color:var(--red);border:1px solid var(--red)}

/* ── Save Modal ── */
.save-modal .save-input{width:100%;padding:14px 18px;border:1px solid var(--border);background:var(--bg2);color:var(--text);font-size:16px;margin-bottom:16px;font-family:inherit;outline:none;clip-path:var(--clip-sm);transition:all .25s}
.save-modal .save-input:focus{border-color:var(--accent);box-shadow:0 0 6px rgba(160,123,92,.08)}

/* ── Inventory Modal ── */
.inv-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:10px;margin-bottom:20px}
.inv-slot{background:var(--card);padding:14px;text-align:center;border:1px solid var(--border);border-top:2px solid var(--accent2);clip-path:var(--clip-sm);transition:all .25s}
.inv-slot:hover{border-color:var(--accent);background:var(--card-hover);transform:translateY(-2px)}
.inv-slot .item-icon{font-size:28px;margin-bottom:8px}
.inv-slot .item-name{font-size:13px;color:var(--text);font-weight:bold;margin-bottom:4px}
.inv-slot .item-count{font-size:12px;color:var(--accent);font-family:var(--mono);letter-spacing:1px}
.inv-empty{text-align:center;color:var(--muted);padding:30px;font-size:14px;font-family:var(--mono);letter-spacing:2px}
.gold-log{margin-top:16px;border-top:1px solid var(--border);padding-top:16px}
.gold-log .log-title{font-size:12px;color:var(--accent);font-family:var(--mono);letter-spacing:2px;margin-bottom:10px}
.gold-log .log-item{display:flex;justify-content:space-between;align-items:center;padding:8px 12px;margin-bottom:5px;background:var(--card);border:1px solid var(--border);font-size:13px;clip-path:var(--clip-sm)}
.gold-log .log-item .log-type{font-size:12px;font-family:var(--mono);letter-spacing:1px}
.gold-log .log-item .log-type.income{color:var(--green)}
.gold-log .log-item .log-type.expense{color:var(--red)}
.gold-log .log-item .log-amount{font-weight:bold;font-family:var(--mono)}
.gold-log .log-item .log-amount.income{color:var(--green)}
.gold-log .log-item .log-amount.expense{color:var(--red)}

/* ── Shop Modal ── */
.shop-modal{max-width:520px}
.shop-gold-bar{display:flex;align-items:center;gap:12px;margin-bottom:20px;padding:14px 18px;background:var(--card);border:1px solid var(--border);border-left:2px solid var(--gold);clip-path:var(--clip-sm)}
.shop-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:12px}
.shop-item{background:var(--card);padding:16px 14px;text-align:center;border:1px solid var(--border);border-top:2px solid var(--accent2);clip-path:var(--clip-sm);transition:all .25s;display:flex;flex-direction:column;gap:6px}
.shop-item:hover{border-color:var(--accent);background:var(--card-hover);transform:translateY(-2px)}
.shop-item .shop-icon{font-size:32px;line-height:1}
.shop-item .shop-name{font-size:14px;color:var(--text);font-weight:bold}
.shop-item .shop-desc{font-size:11px;color:var(--muted);line-height:1.4;min-height:30px}
.shop-item .shop-price{font-size:15px;font-weight:bold;color:var(--gold);font-family:var(--mono);letter-spacing:1px}
.shop-item .shop-owned{font-size:11px;color:var(--accent);font-family:var(--mono)}
.shop-item .buy-btn{margin-top:4px;padding:8px 12px;background:var(--accent2);color:#fff;border:none;font-size:13px;font-weight:bold;cursor:pointer;clip-path:var(--clip-sm);transition:all .2s;font-family:inherit}
.shop-item .buy-btn:hover{background:var(--accent)}
.shop-item .buy-btn:disabled{background:var(--border);color:var(--muted);cursor:not-allowed}
.shop-item .buy-btn.owned{background:var(--green);cursor:default}
.shop-bundle{display:flex;align-items:center;gap:12px;padding:14px 16px;background:var(--card);border:1px solid var(--border);border-left:3px solid var(--accent);clip-path:var(--clip-sm);margin-bottom:8px}
.shop-bundle .bundle-icon{font-size:28px}
.shop-bundle .bundle-info{flex:1;text-align:left}
.shop-bundle .bundle-name{font-size:14px;font-weight:bold;color:var(--text)}
.shop-bundle .bundle-desc{font-size:11px;color:var(--muted);margin-top:2px}
.shop-bundle .bundle-price{font-size:16px;font-weight:bold;color:var(--gold);font-family:var(--mono);margin-right:8px}
.shop-bundle .buy-btn{padding:8px 16px;background:var(--accent);color:#fff;border:none;font-size:13px;font-weight:bold;cursor:pointer;clip-path:var(--clip-sm);transition:all .2s;font-family:inherit}
.shop-bundle .buy-btn:hover{opacity:.85}
.shop-bundle .buy-btn:disabled{background:var(--border);color:var(--muted);cursor:not-allowed}
.shop-btn{position:relative}
.shop-btn.active{background:var(--accent2);color:#fff;border-color:var(--accent2)}

/* ── Mode Panel (sidebar settings) ── */
.mode-panel{padding:14px 16px;border-top:1px solid var(--border);background:var(--card);flex-shrink:0}
.mode-panel .panel-label{font-size:11px;color:var(--accent2);font-family:var(--mono);letter-spacing:2px;text-transform:uppercase;margin-bottom:8px;display:flex;align-items:center;gap:6px}
.mode-panel .panel-label::before{content:"";width:3px;height:12px;background:var(--accent2);display:inline-block}
.mode-toggle-group{display:flex;gap:4px;margin-bottom:12px}
.mode-toggle-group:last-child{margin-bottom:0}
.mode-toggle{flex:1;padding:8px 4px;border:1px solid var(--border);background:var(--bg2);color:var(--text-light);font-size:12px;cursor:pointer;transition:all .25s;font-family:var(--sans);text-align:center;clip-path:var(--clip-sm);letter-spacing:1px}
.mode-toggle:hover{border-color:var(--accent2);color:var(--text);background:var(--card-hover)}
.mode-toggle.active{background:var(--accent);color:#fff;border-color:var(--accent);font-weight:600}
.mode-toggle.active:hover{background:var(--accent-hover)}

/* ── Mode indicator in topbar ── */
.topbar .mode-indicator{padding:8px 14px;background:var(--card);border:1px solid var(--border);border-left:2px solid var(--accent2);font-size:12px;color:var(--accent2);font-family:var(--mono);letter-spacing:1px;clip-path:var(--clip-sm);cursor:pointer;transition:all .25s;display:flex;align-items:center;gap:6px}
.topbar .mode-indicator:hover{border-color:var(--accent2);background:var(--card-hover)}
.topbar .mode-indicator .mode-dot{width:6px;height:6px;background:var(--accent2);box-shadow:0 0 4px rgba(107,142,142,.3)}
.topbar .mode-indicator.baseline{border-left-color:var(--orange);color:var(--orange)}
.topbar .mode-indicator.baseline .mode-dot{background:var(--orange);box-shadow:0 0 4px rgba(196,149,106,.3)}

/* ── Scrollbar ── */
::-webkit-scrollbar{width:6px;height:6px}
::-webkit-scrollbar-track{background:var(--bg2)}
::-webkit-scrollbar-thumb{background:var(--border);transition:background .2s}
::-webkit-scrollbar-thumb:hover{background:var(--accent)}

/* ── Responsive ── */
@media(max-width:768px){
  .sidebar{width:200px}
  .msg{max-width:88%}
  .menu-card{padding:36px 30px}
  .status-bar{font-size:9px}
  .menu-card .game-title{font-size:28px;letter-spacing:10px}
  .chat-area{padding:20px 18px}
  .input-bar{padding:10px 14px}
}
</style>
</head>
<body>

<!-- ═══ Loading Overlay ═══ -->
<div class="loading-overlay" id="loadingOverlay">
  <div class="spinner"></div>
  <div class="text" id="loadingText">CONNECTING...</div>
  <div class="deco-text">SYSTEM INITIALIZING</div>
</div>

<!-- ═══ Main Menu Screen ═══ -->
<div class="menu-screen hidden" id="menuScreen">
  <div class="menu-card corner-brackets">
    <div class="deco-top"></div>
    <div class="deco-bot"></div>
    <div class="game-title">遗 忘 之 村</div>
    <div class="game-sub">FORGOTTEN VILLAGE</div>
    <div class="game-tag">// BRAINARYMAS //</div>
    <div class="menu-mode-select">
      <div class="panel-label">运行模式</div>
      <div class="mode-toggle-group">
        <div class="mode-toggle active" id="menuModeBrainary" onclick="menuSwitchMode('brainary')">Brainary</div>
        <div class="mode-toggle" id="menuModeBaseline" onclick="menuSwitchMode('baseline')">Baseline</div>
      </div>
      <div class="mode-hint">Brainary：三层记忆+Gossip传播 | Baseline：无记忆对照组</div>
      <div class="panel-label">信息共享</div>
      <div class="mode-toggle-group">
        <div class="mode-toggle active" id="menuSharingAbstract" onclick="menuSwitchSharing('abstract')">抽象传播</div>
        <div class="mode-toggle" id="menuSharingRealistic" onclick="menuSwitchSharing('realistic')">真实传播</div>
      </div>
      <div class="mode-hint">抽象：即时传播 | 真实：按距离/亲密度延迟传播</div>
    </div>
    <button class="menu-btn primary" onclick="startGame()">▶ 开始游戏</button>
    <button class="menu-btn secondary" onclick="showLoadPanel()">加载存档</button>
    <button class="menu-btn danger" onclick="confirmNewGame()">新建游戏</button>
    <div class="save-list-panel" id="saveListPanel" style="display:none">
      <div class="panel-title">SAVE FILES</div>
      <div id="saveListContent"></div>
    </div>
  </div>
</div>

<!-- ═══ Game Screen ═══ -->
<div class="game-screen" id="gameScreen" style="display:none">

  <div class="sidebar">
    <div class="sidebar-header">
      <div class="logo">遗忘之村</div>
      <div class="sub">FORGOTTEN VILLAGE</div>
      <div class="sys-tag">SYS://ONLINE</div>
    </div>
    <div class="npc-list" id="npcList">
      <div style="text-align:center;padding:20px;color:var(--muted);font-size:12px;font-family:var(--mono);letter-spacing:2px">LOADING...</div>
    </div>
    <div class="mode-panel locked" id="modePanel">
      <div class="panel-label">运行模式</div>
      <div class="mode-toggle-group">
        <div class="mode-toggle active" id="modeBrainary">Brainary</div>
        <div class="mode-toggle" id="modeBaseline">Baseline</div>
      </div>
      <div class="panel-label">信息共享</div>
      <div class="mode-toggle-group">
        <div class="mode-toggle active" id="sharingAbstract">抽象传播</div>
        <div class="mode-toggle" id="sharingRealistic">真实传播</div>
      </div>
      <div class="lock-hint">// 模式已在开始游戏前锁定</div>
    </div>
  </div>

  <div class="main">
    <div class="topbar">
      <div class="quest-btn" onclick="openQuestPanel()">
        <span class="icon">◈</span>
        <span id="questText">加载任务...</span>
        <span class="progress-mini" id="questProgressMini" style="display:none">0/0</span>
      </div>
      <div class="gold-display" id="goldDisplay" title="金币余额">
        <span class="coin-icon">●</span>
        <span id="goldAmount">--</span>
      </div>
      <div class="mode-indicator" id="modeIndicator" title="当前运行模式">
        <span class="mode-dot"></span>
        <span id="modeIndicatorText">Brainary</span>
      </div>
      <button class="auto-demo-btn" id="autoDemoBtn" onclick="toggleAutoDemo()" title="一键自动演示任务流程">
        <span>▶</span><span>自动演示</span>
      </button>
      <button class="inv-btn" onclick="openInventory()" title="背包">
        <span>🎒</span>
        <span class="inv-badge" id="invBadge" style="display:none">0</span>
      </button>
      <button class="inv-btn shop-btn" id="shopBtn" onclick="openShop()" title="商店" style="display:none">
        <span>🏪</span>
      </button>
      <div class="menu-wrapper">
        <button class="icon-btn menu-btn-top" onclick="toggleGameMenu(event)" title="菜单">≡</button>
        <div class="game-menu-dropdown" id="gameMenuDropdown">
          <div class="menu-dropdown-header">
            <span>MENU</span>
            <span class="menu-close" onclick="closeGameMenu()">&times;</span>
          </div>
          <div class="menu-dropdown-item" onclick="closeGameMenu();openSaveModal()">
            <span class="menu-item-icon">▣</span><span>保存游戏</span>
          </div>
          <div class="menu-dropdown-item" onclick="closeGameMenu();openModal('statusModal')">
            <span class="menu-item-icon">◉</span><span>村庄状态</span>
          </div>
          <div class="menu-dropdown-item" onclick="closeGameMenu();openModal('docsModal')">
            <span class="menu-item-icon">◇</span><span>API 文档</span>
          </div>
          <div class="menu-dropdown-item" onclick="window.open('/debug','_blank')">
            <span class="menu-item-icon">⚙</span><span>调试面板</span>
          </div>
          <div class="menu-dropdown-divider"></div>
          <div class="menu-dropdown-item danger" onclick="closeGameMenu();backToMenu()">
            <span class="menu-item-icon">↩</span><span>返回主菜单</span>
          </div>
        </div>
      </div>
    </div>

    <div class="chat-area" id="chatArea">
      <div class="msg notice">SELECT NPC TO START</div>
    </div>

    <div class="preset-bar" id="presetBar">
      <button class="preset-btn" onclick="presetSend('你好')"><span class="num">1</span>打招呼</button>
      <button class="preset-btn" onclick="presetSend('有什么任务')"><span class="num">2</span>问任务</button>
      <button class="preset-btn" onclick="presetSend('我来帮你修复工具')"><span class="num">3</span>接任务</button>
      <button class="preset-btn" onclick="presetSend('买绳索和松油')"><span class="num">4</span>买补给</button>
      <button class="preset-btn" onclick="presetSend('我带来了绳索和松油')"><span class="num">5</span>交付材料</button>
      <button class="preset-btn" onclick="presetSend('打工赚钱')"><span class="num">6</span>打工</button>
      <button class="preset-btn" onclick="presetSend('任务进度')"><span class="num">7</span>查进度</button>
      <button class="preset-btn" onclick="presetSend('单人间多少钱')"><span class="num">8</span>问房价</button>
    </div>

    <div class="auto-demo-status" id="autoDemoStatus">
      <div class="step" id="autoDemoStep"></div>
      <div class="desc" id="autoDemoDesc"></div>
    </div>

    <div class="input-bar">
      <input type="text" id="userInput" placeholder="输入对话内容..." disabled onkeydown="if(event.key==='Enter')send()">
      <button id="sendBtn" onclick="send()" disabled>发送</button>
    </div>

    <div class="status-bar" id="statusBar">
      <div class="item"><div class="dot pulse"></div>CONNECTING...</div>
    </div>
  </div>
</div>

<!-- NPC Detail Modal -->
<div class="modal-overlay" id="npcDetailModal">
  <div class="modal">
    <span class="close" onclick="closeModal('npcDetailModal')">&times;</span>
    <div class="modal-corner-tl"></div>
    <div class="modal-corner-br"></div>
    <div id="npcDetailContent"></div>
  </div>
</div>

<!-- Quest Panel Modal -->
<div class="modal-overlay" id="questModal">
  <div class="modal">
    <span class="close" onclick="closeModal('questModal')">&times;</span>
    <div class="modal-corner-tl"></div>
    <div class="modal-corner-br"></div>
    <h3>QUEST · 任务指引</h3>
    <div id="questPanelContent" class="quest-panel">加载中...</div>
  </div>
</div>

<!-- Save Modal -->
<div class="modal-overlay" id="saveModal">
  <div class="modal save-modal">
    <span class="close" onclick="closeModal('saveModal')">&times;</span>
    <div class="modal-corner-tl"></div>
    <div class="modal-corner-br"></div>
    <h3>SAVE · 保存游戏</h3>
    <input type="text" class="save-input" id="saveNameInput" placeholder="输入存档名称（可选）" maxlength="30">
    <button class="menu-btn primary" onclick="doSave()">确认保存</button>
  </div>
</div>

<!-- Status Modal -->
<div class="modal-overlay" id="statusModal">
  <div class="modal">
    <span class="close" onclick="closeModal('statusModal')">&times;</span>
    <div class="modal-corner-tl"></div>
    <div class="modal-corner-br"></div>
    <h3>STATUS · 村庄状态</h3>
    <div id="statusModalContent">加载中...</div>
  </div>
</div>

<!-- API Docs Modal -->
<div class="modal-overlay" id="docsModal">
  <div class="modal">
    <span class="close" onclick="closeModal('docsModal')">&times;</span>
    <div class="modal-corner-tl"></div>
    <div class="modal-corner-br"></div>
    <h3>API · 接口文档</h3>
    <div id="apiDocsContent">加载中...</div>
  </div>
</div>

<!-- Inventory Modal -->
<div class="modal-overlay" id="invModal">
  <div class="modal">
    <span class="close" onclick="closeModal('invModal')">&times;</span>
    <div class="modal-corner-tl"></div>
    <div class="modal-corner-br"></div>
    <h3>BACKPACK · 背包</h3>
    <div style="display:flex;align-items:center;gap:12px;margin-bottom:20px;padding:14px 18px;background:var(--card);border:1px solid var(--border);border-left:2px solid var(--gold);clip-path:var(--clip-sm)">
      <span style="font-size:24px;color:var(--gold)">●</span>
      <span style="font-size:13px;color:var(--muted);font-family:var(--mono);letter-spacing:2px">金币余额</span>
      <span id="invGoldAmount" style="font-size:20px;font-weight:bold;color:var(--gold);font-family:var(--mono);margin-left:auto;letter-spacing:1px">--</span>
    </div>
    <div style="font-size:12px;color:var(--accent2);font-family:var(--mono);letter-spacing:2px;margin-bottom:10px">物品列表</div>
    <div class="inv-grid" id="invGrid"></div>
    <div class="gold-log" id="goldLogSection" style="display:none">
      <div class="log-title">金币变动记录</div>
      <div id="goldLogList"></div>
    </div>
  </div>
</div>

<!-- Shop Modal -->
<div class="modal-overlay" id="shopModal">
  <div class="modal shop-modal">
    <span class="close" onclick="closeModal('shopModal')">&times;</span>
    <div class="modal-corner-tl"></div>
    <div class="modal-corner-br"></div>
    <h3 id="shopTitle">SHOP · 商店</h3>
    <div class="shop-gold-bar">
      <span style="font-size:22px;color:var(--gold)">●</span>
      <span style="font-size:13px;color:var(--muted);font-family:var(--mono);letter-spacing:2px">你的金币</span>
      <span id="shopGoldAmount" style="font-size:20px;font-weight:bold;color:var(--gold);font-family:var(--mono);margin-left:auto;letter-spacing:1px">--</span>
    </div>
    <div id="shopBundleSection" style="display:none;margin-bottom:16px">
      <div style="font-size:12px;color:var(--accent);font-family:var(--mono);letter-spacing:2px;margin-bottom:10px">任务套装</div>
      <div id="shopBundleList"></div>
    </div>
    <div style="font-size:12px;color:var(--accent2);font-family:var(--mono);letter-spacing:2px;margin-bottom:10px">商品列表</div>
    <div class="shop-grid" id="shopGrid"></div>
    <div id="shopMsg" style="display:none;margin-top:14px;padding:10px 14px;background:var(--card);border:1px solid var(--border);border-left:2px solid var(--accent2);font-size:14px;clip-path:var(--clip-sm)"></div>
  </div>
</div>

<script>
// ── State ──
let currentNpc = "";
let lastSelectedNpc = "";  // Remember last selected NPC for menu return
let npcList = [];
let isSending = false;
let chatHistories = {}; // npc_id -> [{player, npc, notice, gossip_spread}]
let questDetails = null;
let currentScreen = "loading";
let dataReady = false;  // Track if game data has been loaded

const NPC_AVATARS = {
  iron_hand: "\u2692\ufe0f", lily: "\uD83C\uDF38", zhao: "\uD83D\uDED2", marcus: "\uD83C\uDFDB\ufe0f",
};
const MOOD_ICONS = {
  "平静":"\uD83D\uDE0C","高兴":"\uD83D\uDE04","感激":"\uD83E\uDD17","着急":"\uD83D\uDE30",
  "警惕":"\uD83D\uDE10","生气":"\uD83D\uDE20","好奇":"\uD83E\uDD14","低落":"\uD83D\uDE14","neutral":"\uD83D\uDE0C",
};

// ── API helper ──
async function api(path, body, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs || 15000);
  try {
    const opts = body
      ? {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),signal:controller.signal}
      : {signal:controller.signal};
    const r = await fetch(path, opts);
    clearTimeout(timer);
    if (!r.ok) {
      const err = await r.json().catch(() => ({error:"HTTP "+r.status}));
      throw new Error(err.error || "HTTP "+r.status);
    }
    return r.json();
  } catch(e) {
    clearTimeout(timer);
    if (e.name === "AbortError") throw new Error("请求超时");
    throw e;
  }
}

// ── Screen management ──
function showMenu() {
  currentScreen = "menu";
  gameModeLocked = false; // 回到菜单解锁模式选择
  document.getElementById("menuScreen").classList.remove("hidden");
  document.getElementById("gameScreen").style.display = "none";
  document.getElementById("loadingOverlay").classList.add("hidden");
  loadSaveList();
  loadMode(); // 加载当前模式到菜单选择器
}

async function showGame() {
  currentScreen = "game";
  gameModeLocked = true; // 进入游戏后锁定模式
  document.getElementById("menuScreen").classList.add("hidden");
  document.getElementById("gameScreen").style.display = "flex";
  document.getElementById("gameScreen").classList.add("visible");
  // Show loading overlay during data fetch
  document.getElementById("loadingOverlay").classList.remove("hidden");
  document.getElementById("loadingText").textContent = "LOADING DATA...";
  document.getElementById("loadingText").style.color = "var(--muted)";
  // Disable input until data is ready
  document.getElementById("userInput").disabled = true;
  document.getElementById("sendBtn").disabled = true;
  try {
    await Promise.all([loadNpcs(), loadQuest(), loadStatus(), loadAllHistory(), loadPlayerState(), loadMode()]);
    dataReady = true;
    document.getElementById("loadingOverlay").classList.add("hidden");
    // Auto-select last NPC if it still exists
    if (lastSelectedNpc && npcList.find(n => n.id === lastSelectedNpc)) {
      selectNpc(lastSelectedNpc);
    } else {
      document.getElementById("chatArea").innerHTML =
        '<div class="msg notice">SELECT NPC TO START</div>';
    }
  } catch(e) {
    console.error("Game load error:", e);
    document.getElementById("loadingText").textContent = "LOAD FAILED: " + e.message;
    document.getElementById("loadingText").style.color = "var(--red)";
  }
}

// ── Main Menu actions ──
async function startGame() {
  document.getElementById("loadingText").textContent = "LOADING GAME...";
  document.getElementById("loadingOverlay").classList.remove("hidden");
  try {
    const saves = await api("/api/saves");
    if (saves.saves && saves.saves.length > 0) {
      // Load latest save
      const latest = saves.saves[0];
      await api("/api/load", {save_id: latest.save_id || latest.id});
      chatHistories = {}; // Will be reloaded from server in showGame()
    }
    // If no saves, just continue with current game state (don't wipe history)
    showGame();
  } catch(e) {
    document.getElementById("loadingText").textContent = "LOAD FAILED: " + e.message;
    document.getElementById("loadingText").style.color = "var(--red)";
  }
}

async function showLoadPanel() {
  const panel = document.getElementById("saveListPanel");
  const content = document.getElementById("saveListContent");
  panel.style.display = "block";
  content.innerHTML = '<div class="save-empty">加载中...</div>';
  try {
    const data = await api("/api/saves");
    const saves = data.saves || [];
    if (saves.length === 0) {
      content.innerHTML = '<div class="save-empty">暂无存档</div>';
      return;
    }
    content.innerHTML = saves.map(s => {
      const dt = new Date(s.created_at).toLocaleString("zh-CN");
      return '<div class="save-item">'+
        '<div class="info">'+
        '<div class="save-name">'+escapeHtml(s.name||'未命名')+'</div>'+
        '<div class="save-meta">'+dt+' · '+s.message_count+'条对话 · '+(s.quest_progress||'').substring(0,20)+'</div>'+
        '</div>'+
        '<div class="save-actions">'+
        '<button class="mini-btn" onclick="loadSave(\''+(s.save_id||s.id)+'\')">加载</button>'+
        '<button class="mini-btn del" onclick="deleteSave(\''+(s.save_id||s.id)+'\',\''+escapeHtml(s.name||'')+'\')">删除</button>'+
        '</div></div>';
    }).join("");
  } catch(e) {
    content.innerHTML = '<div class="save-empty">加载失败: '+e.message+'</div>';
  }
}

async function loadSave(saveId) {
  document.getElementById("loadingText").textContent = "LOADING SAVE...";
  document.getElementById("loadingOverlay").classList.remove("hidden");
  try {
    await api("/api/load", {save_id: saveId});
    chatHistories = {}; // Will be reloaded from server in showGame()
    lastSelectedNpc = ""; // Reset NPC selection for loaded save
    showGame();
  } catch(e) {
    document.getElementById("loadingText").textContent = "LOAD FAILED: " + e.message;
    document.getElementById("loadingText").style.color = "var(--red)";
  }
}

async function deleteSave(saveId, name) {
  if (!confirm("确定要删除存档「"+name+"」吗？")) return;
  try {
    await api("/api/delete_save", {save_id: saveId});
    showLoadPanel();
  } catch(e) {
    alert("删除失败: " + e.message);
  }
}

async function confirmNewGame() {
  if (!confirm("新建游戏将清除当前所有对话和记忆。确定要继续吗？")) return;
  document.getElementById("loadingText").textContent = "CREATING NEW GAME...";
  document.getElementById("loadingOverlay").classList.remove("hidden");
  try {
    await api("/api/newgame", {});
    chatHistories = {}; // Clear local cache
    lastSelectedNpc = ""; // Reset NPC selection for fresh start
    showGame();
  } catch(e) {
    document.getElementById("loadingText").textContent = "CREATE FAILED: " + e.message;
    document.getElementById("loadingText").style.color = "var(--red)";
  }
}

function backToMenu() {
  if (isSending) { alert("请等待当前对话完成"); return; }
  // Stop auto demo if running
  if (autoDemoRunning) stopAutoDemo();
  // Remember which NPC was selected so we can restore it
  lastSelectedNpc = currentNpc;
  currentNpc = "";
  // Disable input — no NPC is selected
  document.getElementById("userInput").disabled = true;
  document.getElementById("sendBtn").disabled = true;
  // Remove active highlight from NPC cards
  document.querySelectorAll(".npc-card").forEach(c => c.classList.remove("active"));
  // Keep chatHistories in local cache — don't clear it!
  showMenu();
}

// ── Game menu dropdown ──
function toggleGameMenu(e) {
  if (e) e.stopPropagation();
  const dd = document.getElementById("gameMenuDropdown");
  dd.classList.toggle("show");
}

function closeGameMenu() {
  document.getElementById("gameMenuDropdown").classList.remove("show");
}

// Close dropdown when clicking outside
document.addEventListener("click", function(e) {
  const dd = document.getElementById("gameMenuDropdown");
  if (dd && dd.classList.contains("show") && !e.target.closest(".menu-wrapper")) {
    closeGameMenu();
  }
});

// ── Load functions ──
async function loadNpcs() {
  try {
    const data = await api("/api/npcs");
    npcList = data.npcs || [];
    renderNpcList();
  } catch(e) {
    document.getElementById("npcList").innerHTML =
      '<div style="text-align:center;padding:20px;color:var(--red);font-size:13px">加载失败: '+e.message+
      '<br><button onclick="loadNpcs()" style="margin-top:8px;padding:4px 12px;background:var(--card);border:1px solid var(--border);color:var(--text);border-radius:6px;cursor:pointer">重试</button></div>';
  }
}

function renderNpcList() {
  const el = document.getElementById("npcList");
  if (npcList.length === 0) {
    el.innerHTML = '<div style="text-align:center;padding:20px;color:var(--muted);font-size:13px">没有找到 NPC</div>';
    return;
  }
  el.innerHTML = npcList.map(n => {
    const avatar = NPC_AVATARS[n.id] || "\uD83E\uDDD9";
    const historyCount = (chatHistories[n.id] || []).length;
    const badge = historyCount > 0 ? '<div class="npc-history-badge">'+historyCount+'条对话</div>' : '';
    return '<div class="npc-card" id="npc-'+n.id+'" onclick="selectNpc(\''+n.id+'\')">'+
      '<div class="npc-avatar">'+avatar+'</div>'+
      '<div class="npc-info">'+
      '<div class="name">'+n.title+' '+n.name+'</div>'+
      '<div class="role">点击查看详情</div>'+
      '<div class="greeting">'+escapeHtml(n.greeting||'')+'</div>'+
      badge+
      '</div>'+
      '<button class="npc-detail-btn" onclick="event.stopPropagation();showNpcDetail(\''+n.id+'\')" title="详情">i</button>'+
      '</div>';
  }).join("");
  // Re-highlight active NPC
  if (currentNpc) {
    const card = document.getElementById("npc-"+currentNpc);
    if (card) card.classList.add("active");
  }
}

async function loadQuest() {
  try {
    const data = await api("/api/quest");
    document.getElementById("questText").textContent = (data.hint || data.status || "暂无任务").substring(0, 40);
    const statusText = data.status || "";
    const m = statusText.match(/(\d+)\/(\d+)/);
    if (m) {
      const pm = document.getElementById("questProgressMini");
      pm.style.display = "inline-block";
      pm.textContent = m[1]+"/"+m[2];
    } else {
      document.getElementById("questProgressMini").style.display = "none";
    }
  } catch(e) {
    document.getElementById("questText").textContent = "任务加载失败";
  }
}

async function loadStatus() {
  try {
    const data = await api("/api/status");
    const st = document.getElementById("statusBar");
    const parts = [];
    for (const [id, info] of Object.entries(data)) {
      const moodIcon = MOOD_ICONS[info.mood] || "";
      parts.push('<div class="item"><div class="dot"></div>'+info.title+' '+info.name+' '+moodIcon+': '+info.total_interactions+'次 信任'+(info.reputation_trust||0).toFixed(1)+'</div>');
    }
    st.innerHTML = parts.join("") || '<div class="item"><div class="dot"></div>无状态数据</div>';
  } catch(e) {
    document.getElementById("statusBar").innerHTML = '<div class="item" style="color:var(--red)">状态加载失败</div>';
  }
}

async function loadAllHistory() {
  try {
    const data = await api("/api/history");
    chatHistories = data.histories || {};
    renderNpcList();
    // If an NPC is selected, refresh its chat view
    if (currentNpc) renderChatArea(currentNpc);
  } catch(e) {
    console.error("History load error:", e);
  }
}

// ── NPC selection ──
function selectNpc(id) {
  currentNpc = id;
  lastSelectedNpc = id; // Remember selection for menu return
  document.querySelectorAll(".npc-card").forEach(c => c.classList.remove("active"));
  const card = document.getElementById("npc-"+id);
  if (card) card.classList.add("active");
  const input = document.getElementById("userInput");
  const btn = document.getElementById("sendBtn");
  input.disabled = false;
  btn.disabled = false;
  input.focus();
  // 显示快捷预设栏
  document.getElementById("presetBar").classList.add("show");
  renderChatArea(id);
  // 商店按钮：只有旅店老板(莉莉)和商人(老赵)有商店
  const shopBtn = document.getElementById("shopBtn");
  if (id === "lily" || id === "zhao") {
    shopBtn.style.display = "flex";
  } else {
    shopBtn.style.display = "none";
  }
}

function renderChatArea(npcId) {
  const area = document.getElementById("chatArea");
  const npc = npcList.find(n => n.id === npcId);
  const avatar = NPC_AVATARS[npcId] || "";
  const history = chatHistories[npcId] || [];
  if (history.length === 0) {
    area.innerHTML = '<div class="msg notice">'+avatar+' 与 '+(npc?npc.title+" "+npc.name:"NPC")+' 开始对话</div>';
    return;
  }
  area.innerHTML = '<div class="msg notice">'+avatar+' 与 '+(npc?npc.title+" "+npc.name:"NPC")+' 的对话记录 ('+history.length+'条)</div>';
  for (const msg of history) {
    addMsgToArea("player", msg.player);
    addMsgToArea("npc", msg.npc, npc);
    if (msg.notice) addNoticeToArea(msg.notice);
    if (msg.gossip_spread && msg.gossip_spread.length > 0) {
      addGossipToArea("💬 消息传开——" + msg.gossip_spread.join("、") + " 听说了这件事");
    }
  }
  area.scrollTop = area.scrollHeight;
}

function addMsgToArea(role, text, npc) {
  const div = document.createElement("div");
  div.className = "msg "+role;
  if (role === "npc") {
    const s = document.createElement("div");
    s.className = "sender";
    s.textContent = npc ? npc.title+" "+npc.name : "NPC";
    div.appendChild(s);
  }
  div.appendChild(document.createTextNode(text));
  document.getElementById("chatArea").appendChild(div);
}

function addNoticeToArea(text) {
  const div = document.createElement("div");
  div.className = "msg notice";
  div.textContent = text;
  document.getElementById("chatArea").appendChild(div);
}

function addGossipToArea(text) {
  const div = document.createElement("div");
  div.className = "msg gossip";
  div.textContent = text;
  document.getElementById("chatArea").appendChild(div);
}

// ── Live message helpers (for new messages) ──
function addMsg(role, text) {
  addMsgToArea(role, text, npcList.find(n => n.id === currentNpc));
  document.getElementById("chatArea").scrollTop = document.getElementById("chatArea").scrollHeight;
}
function addNotice(text) {
  addNoticeToArea(text);
  document.getElementById("chatArea").scrollTop = document.getElementById("chatArea").scrollHeight;
}
function addGossip(text) {
  addGossipToArea(text);
  document.getElementById("chatArea").scrollTop = document.getElementById("chatArea").scrollHeight;
}

function showTyping() {
  const div = document.createElement("div");
  div.className = "typing";
  div.id = "typingIndicator";
  div.innerHTML = "<span></span><span></span><span></span>";
  document.getElementById("chatArea").appendChild(div);
  document.getElementById("chatArea").scrollTop = document.getElementById("chatArea").scrollHeight;
}
function hideTyping() {
  const el = document.getElementById("typingIndicator");
  if (el) el.remove();
}

// ── Send message ──
async function send() {
  if (isSending) return;
  const input = document.getElementById("userInput");
  const msg = input.value.trim();
  if (!msg || !currentNpc) return;
  input.value = "";
  input.disabled = true;
  document.getElementById("sendBtn").disabled = true;
  isSending = true;
  addMsg("player", msg);
  showTyping();
  try {
    const data = await api("/api/talk", {npc:currentNpc, message:msg}, 60000);
    hideTyping();
    addMsg("npc", data.reply);
    if (data.notice) addNotice(data.notice);
    if (data.gossip_spread && data.gossip_spread.length > 0) {
      addGossip("💬 消息传开——" + data.gossip_spread.join("、") + " 听说了这件事");
    }
    // Record in local history cache
    if (!chatHistories[currentNpc]) chatHistories[currentNpc] = [];
    chatHistories[currentNpc].push({
      player: msg, npc: data.reply, notice: data.notice||"",
      gossip_spread: data.gossip_spread||[],
    });
    renderNpcList();
    loadStatus();
    loadQuest();
    loadPlayerState();
  } catch(e) {
    hideTyping();
    addNotice("对话失败: " + e.message);
  }
  input.disabled = false;
  document.getElementById("sendBtn").disabled = false;
  input.focus();
  isSending = false;
}

// ── Preset quick send (答辩演示用) ──
async function presetSend(text) {
  if (!currentNpc) { addNotice("请先选择一个 NPC"); return; }
  if (isSending) return;
  const input = document.getElementById("userInput");
  input.value = text;
  await send();
}

// 数字键 1-8 快捷发送预设语句
document.addEventListener("keydown", function(e) {
  if (!currentNpc || isSending) return;
  if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
  const presets = ["你好","有什么任务","我来帮你修复工具","买绳索和松油","我带来了绳索和松油","打工赚钱","任务进度","单人间多少钱"];
  const idx = parseInt(e.key) - 1;
  if (idx >= 0 && idx < presets.length) {
    e.preventDefault();
    presetSend(presets[idx]);
  }
});

// ── Auto Demo (自动演示) ──
let autoDemoRunning = false;
let autoDemoTimer = null;

// 演示步骤：[NPC ID, 消息, 步骤说明, 等待时间(ms)]
const AUTO_DEMO_STEPS = [
  { npc: "marcus",    msg: "有什么任务",          desc: "向长老询问任务",              wait: 3500 },
  { npc: "iron_hand", msg: "我来帮你修复工具",     desc: "找铁匠接取修复炉钳委托",       wait: 3500 },
  { npc: "zhao",      msg: "买绳索和松油",         desc: "向商人采购任务材料",          wait: 4000 },
  { npc: "iron_hand", msg: "我带来了绳索和松油",   desc: "向铁匠交付材料完成任务",       wait: 4000 },
  { npc: "iron_hand", msg: "任务进度",             desc: "查看任务完成状态",            wait: 3000 },
];

function toggleAutoDemo() {
  if (autoDemoRunning) {
    stopAutoDemo();
  } else {
    startAutoDemo();
  }
}

function startAutoDemo() {
  if (!npcList || npcList.length === 0) {
    addNotice("NPC 数据未加载，请稍候");
    return;
  }
  autoDemoRunning = true;
  const btn = document.getElementById("autoDemoBtn");
  btn.textContent = "停止演示";
  btn.classList.add("stop");
  document.getElementById("autoDemoStatus").classList.add("show");
  // 禁用预设按钮
  document.querySelectorAll(".preset-btn").forEach(b => b.disabled = true);
  runAutoDemoStep(0);
}

function stopAutoDemo() {
  autoDemoRunning = false;
  if (autoDemoTimer) { clearTimeout(autoDemoTimer); autoDemoTimer = null; }
  const btn = document.getElementById("autoDemoBtn");
  btn.textContent = "自动演示";
  btn.classList.remove("stop");
  document.getElementById("autoDemoStatus").classList.remove("show");
  // 恢复预设按钮
  document.querySelectorAll(".preset-btn").forEach(b => b.disabled = false);
}

async function runAutoDemoStep(stepIdx) {
  if (!autoDemoRunning) return;
  if (stepIdx >= AUTO_DEMO_STEPS.length) {
    // 演示完成
    document.getElementById("autoDemoStep").textContent = "演示完成";
    document.getElementById("autoDemoDesc").textContent = "所有步骤已执行完毕";
    setTimeout(() => stopAutoDemo(), 2000);
    return;
  }

  const step = AUTO_DEMO_STEPS[stepIdx];
  const npcName = npcList.find(n => n.id === step.npc);
  const displayName = npcName ? npcName.title + " " + npcName.name : step.npc;

  // 更新状态显示
  document.getElementById("autoDemoStep").textContent = "步骤 " + (stepIdx + 1) + " / " + AUTO_DEMO_STEPS.length;
  document.getElementById("autoDemoDesc").textContent = displayName + "：" + step.desc;

  // 切换NPC
  if (currentNpc !== step.npc) {
    selectNpc(step.npc);
    await sleep(800);
  }

  if (!autoDemoRunning) return;

  // 发送消息
  const input = document.getElementById("userInput");
  input.value = step.msg;
  await send();

  // 等待回复后进入下一步
  autoDemoTimer = setTimeout(() => runAutoDemoStep(stepIdx + 1), step.wait);
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

// ── NPC Detail ──
function showNpcDetail(id) {
  const npc = npcList.find(n => n.id === id);
  if (!npc) return;
  const avatar = NPC_AVATARS[id] || "\uD83E\uDDD9";
  const personalities = (npc.personality||"").split("、").map(p => p.trim()).filter(p => p);
  const personalityTags = personalities.map(p => '<span class="personality-tag">'+escapeHtml(p)+'</span>').join("");
  document.getElementById("npcDetailContent").innerHTML =
    '<div class="npc-detail">'+
    '<div class="header">'+
    '<div class="big-avatar">'+avatar+'</div>'+
    '<div class="header-text">'+
    '<div class="title">'+npc.title+' '+npc.name+'</div>'+
    '<div class="role">'+npc.id+'</div>'+
    '</div></div>'+
    '<div class="section">'+
    '<div class="label">性格特征</div>'+
    '<div class="value">'+(personalityTags||'未知')+'</div>'+
    '</div>'+
    '<div class="section">'+
    '<div class="label">问候语</div>'+
    '<div class="value">'+escapeHtml(npc.greeting||'')+'</div>'+
    '</div>'+
    '</div>';
  openModal("npcDetailModal");
}

// ── Quest Panel ──
async function openQuestPanel() {
  openModal("questModal");
  const el = document.getElementById("questPanelContent");
  el.innerHTML = '<div style="text-align:center;color:var(--muted);padding:20px">加载中...</div>';
  try {
    const data = await api("/api/quest/details");
    const quests = data.quests || [];
    if (quests.length === 0) {
      el.innerHTML = '<div style="text-align:center;color:var(--muted);padding:20px">暂无任务</div>';
      return;
    }
    let html = "";
    for (const q of quests) {
      const pct = q.total_steps > 0 ? (q.current_index / q.total_steps * 100) : 0;
      const statusIcon = q.completed ? "✓" : "进行中";
      html += '<div class="quest-line">'+
        '<div class="quest-title">'+escapeHtml(q.title)+' <span style="font-size:12px;color:var(--muted);font-weight:normal">'+statusIcon+'</span></div>'+
        '<div class="quest-progress-bar"><div class="quest-progress-fill" style="width:'+pct+'%"></div></div>';
      for (const step of q.steps) {
        const icon = step.status === "completed" ? "✓" : (step.status === "active" ? "▶" : "🔒");
        const cls = step.status === "locked" ? "locked" : step.status;
        html += '<div class="quest-step '+cls+'" onclick="toggleStepHint(this)">'+
          '<div class="step-icon">'+icon+'</div>'+
          '<div class="step-content">'+
          '<div class="step-title">'+(step.index+1)+'. '+escapeHtml(step.title)+'</div>'+
          '<div class="step-npc">📍 '+escapeHtml(step.npc_name)+'</div>'+
          '<div class="step-instruction">'+escapeHtml(step.instruction)+'</div>'+
          '<div class="step-hint">💡 '+escapeHtml(step.next_hint||'')+'</div>'+
          '</div></div>';
      }
      html += '</div>';
    }
    el.innerHTML = html;
  } catch(e) {
    el.innerHTML = '<div style="text-align:center;color:var(--red);padding:20px">加载失败: '+e.message+'</div>';
  }
}

function toggleStepHint(el) {
  if (el.classList.contains("locked")) return;
  el.classList.toggle("expanded");
}

// ── Save Modal ──
function openSaveModal() {
  document.getElementById("saveNameInput").value = "";
  openModal("saveModal");
}

async function doSave() {
  const name = document.getElementById("saveNameInput").value.trim();
  closeModal("saveModal");
  try {
    const data = await api("/api/save", {name: name});
    addNotice("💾 已保存：" + (data.name||"存档"));
  } catch(e) {
    alert("保存失败: " + e.message);
  }
}

// ── Modals ──
function openModal(id) {
  document.getElementById(id).classList.add("show");
  if (id === "docsModal") loadApiDocs();
  if (id === "statusModal") loadStatusModal();
}
function closeModal(id) {
  document.getElementById(id).classList.remove("show");
}

async function loadApiDocs() {
  try {
    const data = await api("/api/docs");
    const el = document.getElementById("apiDocsContent");
    el.innerHTML = "<p style='color:var(--muted);font-size:13px;margin-bottom:12px'>"+escapeHtml(data.description)+"</p>";
    for (const ep of data.endpoints) {
      el.innerHTML += '<div class="api-endpoint"><span class="method '+ep.method+'">'+ep.method+'</span><span style="color:var(--text)">'+ep.path+'</span><span style="color:var(--muted);margin-left:auto">'+escapeHtml(ep.desc)+'</span></div>';
    }
  } catch(e) {
    document.getElementById("apiDocsContent").innerHTML = '<p style="color:var(--red)">加载失败</p>';
  }
}

async function loadStatusModal() {
  try {
    const data = await api("/api/status");
    const el = document.getElementById("statusModalContent");
    let html = "";
    for (const [id, info] of Object.entries(data)) {
      const moodIcon = MOOD_ICONS[info.mood] || "";
      const moodColor = {"高兴":"var(--green)","生气":"var(--red)","警惕":"var(--orange)","低落":"var(--muted)","平静":"var(--accent2)"}[info.mood] || "var(--muted)";
      html += '<div class="status-card">'+
        '<div class="npc-name">'+info.title+' '+info.name+' '+moodIcon+' <span class="mood-tag" style="background:'+moodColor+'20;color:'+moodColor+'">'+info.mood+'</span></div>'+
        '<div class="stat-row">交互次数: '+info.total_interactions+' | 情景记忆: '+(info.episodic_count||0)+'条</div>'+
        '<div class="stat-row">信任度: '+(info.reputation_trust||0).toFixed(1)+' | 友善度: '+(info.reputation_kindness||0).toFixed(1)+'</div>'+
        '<div class="stat-row">实体聚合: '+(info.entity_count||0)+'个</div>'+
        '</div>';
    }
    el.innerHTML = html || "<p style='color:var(--muted)'>无数据</p>";
  } catch(e) {
    document.getElementById("statusModalContent").innerHTML = '<p style="color:var(--red)">加载失败</p>';
  }
}

// Close modal on overlay click
document.querySelectorAll(".modal-overlay").forEach(m => {
  m.addEventListener("click", e => { if (e.target === m) m.classList.remove("show"); });
});

// ── Player State (Gold & Inventory) ──
let playerGold = 0;
const ITEM_ICONS = {"绳索":"🧵","松油":"🫗","药水":"🧪","干粮":"🍞","铁刀盾":"⚔️","钢刀盾":"⚔️","铁长剑":"🗡️","钢长剑":"🗡️","圆盾":"🛡️"};

async function loadPlayerState() {
  try {
    const data = await api("/api/player");
    updateGoldDisplay(data.gold || 0);
    playerGold = data.gold || 0;
    // Update inventory badge
    const invCount = Object.values(data.inventory || {}).reduce((a,b) => a+b, 0);
    const badge = document.getElementById("invBadge");
    if (invCount > 0) {
      badge.textContent = invCount;
      badge.style.display = "flex";
    } else {
      badge.style.display = "none";
    }
    // If inventory modal is open, refresh it
    if (document.getElementById("invModal").classList.contains("show")) {
      renderInventory(data);
    }
  } catch(e) {
    console.error("Player state load error:", e);
  }
}

function updateGoldDisplay(newGold) {
  const el = document.getElementById("goldDisplay");
  const amt = document.getElementById("goldAmount");
  const oldGold = playerGold;
  amt.textContent = newGold;
  if (newGold > oldGold) {
    el.classList.remove("flash-loss");
    el.classList.add("flash-gain");
    setTimeout(() => el.classList.remove("flash-gain"), 800);
  } else if (newGold < oldGold) {
    el.classList.remove("flash-gain");
    el.classList.add("flash-loss");
    setTimeout(() => el.classList.remove("flash-loss"), 800);
  }
  playerGold = newGold;
}

function openInventory() {
  openModal("invModal");
  renderInventoryLoading();
  loadPlayerState();
}

function renderInventoryLoading() {
  document.getElementById("invGoldAmount").textContent = "--";
  document.getElementById("invGrid").innerHTML = '<div class="inv-empty">加载中...</div>';
  document.getElementById("goldLogSection").style.display = "none";
}

function renderInventory(data) {
  document.getElementById("invGoldAmount").textContent = data.gold || 0;
  const grid = document.getElementById("invGrid");
  const inv = data.inventory || {};
  const items = Object.entries(inv).filter(([k,v]) => v > 0);
  if (items.length === 0) {
    grid.innerHTML = '<div class="inv-empty">背包是空的</div>';
  } else {
    grid.innerHTML = items.map(([name, count]) => {
      const icon = ITEM_ICONS[name] || "📦";
      return '<div class="inv-slot">'+
        '<div class="item-icon">'+icon+'</div>'+
        '<div class="item-name">'+escapeHtml(name)+'</div>'+
        '<div class="item-count">x'+count+'</div>'+
        '</div>';
    }).join("");
  }
  // Render gold log
  const logSection = document.getElementById("goldLogSection");
  const logList = document.getElementById("goldLogList");
  const logs = data.gold_log || [];
  if (logs.length > 0) {
    logSection.style.display = "block";
    logList.innerHTML = logs.slice().reverse().map(log => {
      const isIncome = log.type === "income";
      const typeLabel = isIncome ? "收入" : "支出";
      const sign = isIncome ? "+" : "-";
      const dt = new Date(log.timestamp * 1000).toLocaleTimeString("zh-CN", {hour12:false});
      return '<div class="gold-log-item log-item">'+
        '<div><span class="log-type '+log.type+'">'+typeLabel+'</span> '+
        '<span style="color:var(--muted);font-size:11px;margin-left:6px">'+escapeHtml(log.reason||'')+'</span></div>'+
        '<span class="log-amount '+log.type+'">'+sign+log.amount+'</span>'+
        '</div>';
    }).join("");
  } else {
    logSection.style.display = "none";
  }
}

// ── Shop System ──
let shopNpcId = "";

async function openShop() {
  if (!currentNpc) return;
  shopNpcId = currentNpc;
  openModal("shopModal");
  document.getElementById("shopTitle").textContent = "SHOP · 加载中...";
  document.getElementById("shopGrid").innerHTML = '<div class="inv-empty">加载中...</div>';
  document.getElementById("shopBundleSection").style.display = "none";
  document.getElementById("shopMsg").style.display = "none";
  await loadShop();
}

async function loadShop() {
  try {
    const data = await api("/api/shop?npc=" + encodeURIComponent(shopNpcId));
    renderShop(data);
  } catch(e) {
    console.error("Shop load error:", e);
    document.getElementById("shopGrid").innerHTML = '<div class="inv-empty">加载失败</div>';
  }
}

function renderShop(data) {
  document.getElementById("shopTitle").textContent = "SHOP · " + (data.title || "商店");
  document.getElementById("shopGoldAmount").textContent = data.player_gold || 0;
  playerGold = data.player_gold || 0;

  // Render bundles
  const bundleSection = document.getElementById("shopBundleSection");
  const bundleList = document.getElementById("shopBundleList");
  if (data.bundles && data.bundles.length > 0) {
    bundleSection.style.display = "block";
    bundleList.innerHTML = data.bundles.map(b => {
      const canBuy = data.player_gold >= b.price && !b.owned_all;
      let btnText = b.owned_all ? "已拥有" : "购买套装";
      let btnClass = canBuy ? "" : (b.owned_all ? "owned" : "");
      return '<div class="shop-bundle">' +
        '<div class="bundle-icon">' + (b.icon || "📦") + '</div>' +
        '<div class="bundle-info">' +
        '<div class="bundle-name">' + escapeHtml(b.name) + '</div>' +
        '<div class="bundle-desc">' + escapeHtml(b.desc) + '</div>' +
        '</div>' +
        '<span class="bundle-price">' + b.price + '金币</span>' +
        '<button class="buy-btn ' + btnClass + '" onclick="buyBundle(\'' + b.id + '\')" ' + (canBuy ? '' : 'disabled') + '>' + btnText + '</button>' +
        '</div>';
    }).join("");
  } else {
    bundleSection.style.display = "none";
  }

  // Render items
  const grid = document.getElementById("shopGrid");
  if (data.items && data.items.length > 0) {
    grid.innerHTML = data.items.map(item => {
      const canBuy = data.player_gold >= item.price;
      const ownedText = item.owned > 0 ? '已有 x' + item.owned : '';
      return '<div class="shop-item">' +
        '<div class="shop-icon">' + (item.icon || "📦") + '</div>' +
        '<div class="shop-name">' + escapeHtml(item.name) + '</div>' +
        '<div class="shop-desc">' + escapeHtml(item.desc || '') + '</div>' +
        '<div class="shop-price">' + item.price + '金币</div>' +
        (ownedText ? '<div class="shop-owned">' + ownedText + '</div>' : '<div class="shop-owned" style="visibility:hidden">.</div>') +
        '<button class="buy-btn" onclick="buyShopItem(\'' + escapeHtml(item.name) + '\')" ' + (canBuy ? '' : 'disabled') + '>' + (canBuy ? '购买' : '金币不足') + '</button>' +
        '</div>';
    }).join("");
  } else {
    grid.innerHTML = '<div class="inv-empty">没有商品</div>';
  }
}

async function buyShopItem(itemName) {
  try {
    const data = await api("/api/buy", {npc: shopNpcId, item: itemName});
    if (data.error) {
      showShopMsg(data.error, true);
    } else {
      showShopMsg(data.reply || "购买成功", false);
      updateGoldDisplay(data.gold || 0);
      await loadShop(); // Refresh shop
      await loadPlayerState(); // Refresh inventory badge
    }
  } catch(e) {
    showShopMsg("购买失败: " + e.message, true);
  }
}

async function buyBundle(bundleId) {
  try {
    const data = await api("/api/buy_bundle", {npc: shopNpcId, bundle: bundleId});
    if (data.error) {
      showShopMsg(data.error, true);
    } else {
      showShopMsg(data.reply || "购买成功", false);
      updateGoldDisplay(data.gold || 0);
      await loadShop();
      await loadPlayerState();
    }
  } catch(e) {
    showShopMsg("购买失败: " + e.message, true);
  }
}

function showShopMsg(msg, isError) {
  const el = document.getElementById("shopMsg");
  el.textContent = msg;
  el.style.display = "block";
  el.style.borderLeftColor = isError ? "var(--red)" : "var(--green)";
  setTimeout(() => { el.style.display = "none"; }, 3000);
}

// ── Mode Switching ──
let currentMode = "brainary";
let currentSharing = "abstract";
let gameModeLocked = false; // 进入游戏后锁定

async function loadMode() {
  try {
    const data = await api("/api/mode");
    currentMode = data.mode || "brainary";
    currentSharing = data.sharing || "abstract";
    updateModeUI();
  } catch(e) {
    console.error("Mode load error:", e);
  }
}

function updateModeUI() {
  // Update sidebar toggles (display-only when locked)
  document.getElementById("modeBrainary").classList.toggle("active", currentMode === "brainary");
  document.getElementById("modeBaseline").classList.toggle("active", currentMode === "baseline");
  document.getElementById("sharingAbstract").classList.toggle("active", currentSharing === "abstract");
  document.getElementById("sharingRealistic").classList.toggle("active", currentSharing === "realistic");
  // Update menu screen toggles
  const menuBrainary = document.getElementById("menuModeBrainary");
  const menuBaseline = document.getElementById("menuModeBaseline");
  const menuAbs = document.getElementById("menuSharingAbstract");
  const menuReal = document.getElementById("menuSharingRealistic");
  if (menuBrainary) menuBrainary.classList.toggle("active", currentMode === "brainary");
  if (menuBaseline) menuBaseline.classList.toggle("active", currentMode === "baseline");
  if (menuAbs) menuAbs.classList.toggle("active", currentSharing === "abstract");
  if (menuReal) menuReal.classList.toggle("active", currentSharing === "realistic");
  // Update topbar indicator
  const indicator = document.getElementById("modeIndicator");
  const indicatorText = document.getElementById("modeIndicatorText");
  if (currentMode === "baseline") {
    indicator.classList.add("baseline");
    indicatorText.textContent = "Baseline";
  } else {
    indicator.classList.remove("baseline");
    indicatorText.textContent = "Brainary";
  }
}

// 菜单界面切换模式（开始游戏前）
async function menuSwitchMode(mode) {
  if (gameModeLocked) return;
  if (mode === currentMode) return;
  try {
    await api("/api/mode", {mode: mode});
    currentMode = mode;
    updateModeUI();
  } catch(e) {
    console.error("Mode switch error:", e);
  }
}

async function menuSwitchSharing(sharing) {
  if (gameModeLocked) return;
  if (sharing === currentSharing) return;
  try {
    await api("/api/sharing", {sharing: sharing});
    currentSharing = sharing;
    updateModeUI();
  } catch(e) {
    console.error("Sharing switch error:", e);
  }
}

// ── Utility ──
function escapeHtml(s) {
  if (!s) return "";
  return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}

// ── Init ──
async function init() {
  document.getElementById("loadingText").textContent = "CONNECTING...";
  try {
    await api("/api/health");
    showMenu();
  } catch(e) {
    document.getElementById("loadingText").textContent = "CONNECTION FAILED";
    document.getElementById("loadingText").style.color = "var(--red)";
  }
}

init();
</script>
</body>
</html>"""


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
