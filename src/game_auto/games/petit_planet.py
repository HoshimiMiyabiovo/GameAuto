"""星布谷地（Petit Planet，米哈游 HoYoPlay 系）。

2026-12-02 **预注册**：游戏刚公测（2026-12-04 开服），仓库内还没有任何日常
流程、模板点击序列或第三方脚本适配，档案只把「这个游戏是谁」登记进注册表，
让 GUI 列表 / 路径配置 / 磁盘统计 / 游戏截图前台判定先认得出它。脚本接入后
再补 daily_parser / monthly_flow / script_tools 等字段，不在本批次范围。

为什么是 normal 型：
- 本机安装目录 `H:\\Program Files\\Game\\PetitPlanet Game\\` 根上直接是
  `PetitPlanet.exe`，config.ini 的 `cps=hyp_mihoyo`、`mhypbase.dll`、
  `HoYoKProtect.sys` 都在，说明走的是 HoYoPlay 客户端体系——与因缘精灵
  同形态，HoYo 系游戏本体 exe 可直拉（客户端已登录时不必经启动器点「开始
  游戏」）。若哪天直启被拒绝，把 app_config.apps.PetitPlanet.launcher 改成
  安装根下的官方 launcher 即可，不用改代码。

为什么不设 disk_root_up_levels：
exe 就在安装根上（上溯 0 层）。注意**不能上溯 1 层**——父目录
`H:\\Program Files\\Game` 是多个游戏的公共父目录（因缘精灵也挂在这），
上溯会把别人的安装体一起算进星布谷地的磁盘占用。

为什么不设 update_window / update_key：
game_update_calendar 的公告解析是按游戏逐家适配的，新游公告页与文案格式
未取样本前不猜；留空即走「无官方公告」路径，不会影响其他游戏的补跑。
"""

from .base import GameProfile
from .registry import register

PROFILE = GameProfile(
    game_key="petit_planet",
    app_key="PetitPlanet",
    display_name="星布谷地",
    # 排在现有 9 个游戏之后（AzurPromilia=9）
    order=10,
    # exe 直接在安装根，上溯 0 层；别上溯到 H:\Program Files\Game（公共父目录）
    disk_root_up_levels=0,
    # 海外服叫 Petit Planet，中文圈也常写「星布谷地」；命令行/配置里会出现
    # 无空格的 petitplanet 写法
    aliases=("Petit Planet", "petitplanet", "星布谷地", "布谷地"),
    # 暂无任何外部日志源与第三方脚本：不设 daily_parser / daily_tool，
    # 每日进度里不会出现这张卡片（有日志源后再补，别先塞占位假数据）
    hint="星布谷地已预注册（2026-12-04 公测），暂无日常脚本，仅支持启动与监控。",
    default_app={
        "display_name": "星布谷地",
        "type": "normal",
        # 模板不带机器路径：本机真实路径写在 app_config.apps.PetitPlanet
        # （GUI 路径配置页可改）。换盘/换机器只改配置不动代码。
        "launcher": "",
        "launcher_params": [],
        # 进程名取自安装目录实际 exe；HoYoPlay 系启动后本体进程即此名
        "game": {"process_name": "PetitPlanet.exe"},
        # 新游首次启动要过反作弊初始化（HoYoKProtect），给足 300s；
        # 监控上限 1800s 与其他 normal 型游戏一致
        "timeouts": {"launch": 300, "monitor": 1800},
        "initial_wait": 5,
    },
)

register(PROFILE)
