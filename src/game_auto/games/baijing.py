"""白荆回廊（内置模板流程，无外部日志源）。"""

from .base import GameProfile
from .registry import register

PROFILE = GameProfile(
    game_key="baijing",
    app_key="BaiJing",
    display_name="白荆回廊",
    order=7,
    # exe 在 <安装根>/1.1.1.7/ 版本目录里，上溯 1 层把整个安装根计入
    disk_root_up_levels=1,
    aliases=("bai_jing",),
    # 没有任何外部脚本日志：执行结果由内置流程写库；当天没记录就不出卡片
    # （2026-12-19 用户定案「不要占位，没有就是没有」）
    hint="白荆回廊使用内置模板流程（启动器 + 进入游戏 + 日常点击序列）。",
    default_app={
        "display_name": "白荆回廊",
        "type": "normal",
        # launcher 留空与其他 7 个游戏模板一致：启动器路径含版本号目录
        # （1.1.1.7），游戏更新即失效，不该进代码模板。本机真实路径已迁移到
        # app_config.apps.BaiJing.launcher（2026-11-18），GUI 路径配置页可改。
        "launcher": "",
        "launcher_params": [],
        "game": {"process_name": "GateMK-Win64-Shipping.exe"},
        "timeouts": {"launch": 300, "monitor": 1800},
        "initial_wait": 5,
        "post_launch_click_game": True,
        "post_launch_click_timeout": 8,
        "post_launch_ingame_flow": "baijing",
    },
)


register(PROFILE)
