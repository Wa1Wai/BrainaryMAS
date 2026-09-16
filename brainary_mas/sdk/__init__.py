"""
brainary_mas.sdk — 游戏开发者集成 SDK

提供简洁的 API 让游戏开发者快速接入 BrainaryMAS NPC 对话系统。

主要导出:
    - BrainarySDK: 主 SDK 类，封装 NPC 管理、对话、任务、记忆、存档等全部功能
    - GameEvent:   游戏事件常量，用于注册事件回调

快速开始::

    from brainary_mas.sdk import BrainarySDK, GameEvent

    sdk = BrainarySDK(store_dir="./game_data", use_llm=False)

    # 注册事件回调
    sdk.on(GameEvent.ON_DIALOGUE_END, lambda data: print(data))

    # 与 NPC 对话
    result = sdk.talk("iron_hand", "你好")
    print(result["reply"])

    # 查询 NPC 状态
    status = sdk.get_npc_status("iron_hand")

    # 保存 / 加载
    save = sdk.save_game("第一章")
    sdk.load_game(save["id"])

    # 导出调试报告
    sdk.export_report("./debug_report.md")
"""
from brainary_mas.sdk.event_hooks import EventHook, SUPPORTED_EVENTS
from brainary_mas.sdk.game_sdk import BrainarySDK, GameEvent

__all__ = ["BrainarySDK", "GameEvent", "EventHook", "SUPPORTED_EVENTS"]
