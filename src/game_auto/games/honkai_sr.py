"""崩坏：星穹铁道（StarRail OneDragon / March7th Assistant）。"""

from .base import GameProfile, ScriptToolSpec
from .registry import register

PROFILE = GameProfile(
    game_key="honkai_sr",
    app_key="HonkaiStarRail",
    display_name="崩坏：星穹铁道",
    order=1,
    # 游戏本体 exe 在 <安装根>/Game/ 下，扫描根上溯 1 层把启动器一并计入
    disk_root_up_levels=1,
    aliases=("StarRail", "hsr"),
    sign_section="mihoyo_sign",
    daily_tool="March7th",
    daily_parser="game_auto.services.starrail_daily_parser:parse_latest_starrail_log",
    # StarRailOneDragon 没有可复核的日志文件，只有 March7th 才走日志复核
    verify_scripts=("March7th",),
    monthly_flow="HSR_MONTHLY",
    monthly_label="崩铁每月商店",
    update_key="hsr",
    progress_hint="game_auto.services.game_update_calendar:build_maintenance_hint",
    supports_stamina=True,
    script_tools=(
        ScriptToolSpec(
            label="星铁一条龙",
            repo="OneDragon-Anything/StarRailOneDragon",
            option_name="StarRailOneDragon",
            tool_key="sr-one-dragon",
            # OneDragon 系同绝区零：git 快照安装，本地版本取 HEAD 日期
            # （2026-11-17 实机：本地 HEAD 2026-02-19，远端已 v4.0.3，此前一直漏报）
            git_commit_date=True,
        ),
        ScriptToolSpec(
            label="March7th Assistant",
            repo="moesnow/March7thAssistant",
            option_name="March7th",
            # 原地自更新后目录名（v2.2.0.3）过期，version.txt 是真值
            version_file="assets/config/version.txt",
            tool_key="march7th",
            # 7z 474MB 优先于 zip 719MB（py7zr 已进依赖）
            asset_patterns=(r"^March7thAssistant_full\.7z$", r"^March7thAssistant_full\.zip$"),
            launcher_name="March7th Assistant.exe",
        ),
    ),
    hint="崩铁使用 StarRail OneDragon 或 March7th Assistant。",
    default_app={
        "display_name": "崩坏：星穹铁道",
        # 不配 prelaunch_flow：一条龙仍由 March7th 自己启动游戏（2026-10-24 默认）。
        # StarRailLauncher 流程（复刻三月七进入主界面方法）已实现在 flow_configs.json，
        # 要启用时在 app_config.json 的 apps.HonkaiStarRail 加 "prelaunch_flow": "StarRailLauncher"。
        "type": "script",
        "launcher_options": [
            {
                "name": "StarRailOneDragon",
                "display_name": "星铁一条龙",
                "type": "script",
                "launcher": "",
                "launcher_params": [],
            },
            {
                "name": "March7th",
                "display_name": "March7th Assistant",
                "type": "normal",
                "launcher": "",
                "launcher_params": [],
            },
        ],
        "game": {"process_name": "StarRail.exe"},
        "timeouts": {"launch": 300, "monitor": 3600},
        "initial_wait": 20,
        "starrail_daily_log_monitor": {
            "log_dir": "",
            # March7th Assistant 报错后停留在界面不退出，监控到日志报错即提前结束任务
            "abort_on_error": True,
            # 2026-12-22：三月七 12-19 升级（v2026.12.16）把设置/记录搬进
            # userdata/，日志目录从 <根>/logs 变成 <根>/userdata/logs。按名字
            # 匹配日志文件（而不是 "*"）——三月七自带 3rdparty/Auto_Simulated_
            # Universe/logs（游戏本体日志），宽匹配会把它当脚本日志目录。
            "file_pattern": "20??-??-??.log",
            # 2026-11-04 07:45 误杀：March7th 刚拉起游戏时激活窗口失败
            # （Failed to set window foreground）会写一条 "ERROR ... 发生错误"，
            # 监控直接杀进程 → 崩铁日常 35 秒判失败。这类瞬时错误脚本自己能继续，
            # 不能当致命错误。
            "ignore_keywords": [
                "Failed to set window foreground",
                "激活窗口时发生错误",
            ],
        },
    },
)

register(PROFILE)
