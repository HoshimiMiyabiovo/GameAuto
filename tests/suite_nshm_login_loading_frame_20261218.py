# -*- coding: utf-8 -*-
"""逆水寒登录接管：加载帧被误判成公告面板 → 零等待强杀（2026-12-18 #901）。

事故形态（`data/artifacts/flow_failures/20261218_115757_Nshm_登录接管_ocr.jpg`）：

11:57:03 判「公告面板」点底部「进入游戏」→ 11:57:12 正确判「加载页」→ 加载文案从
`正在初始化游戏 55%…95%` 换成 `加载游戏中 80.00%` → 这一帧三个旧锚点
（进入游戏中/正在初始化/初始化游戏）全不在场，只剩右侧栏「公告」兜底命中 →
判成公告面板 → `announcement_since` 还停在 52 秒前（11:57:03），第一帧就满足
「连续 45s 找不到进入游戏」→ 判失败 → 强杀正在 80% 加载的 `nshm.exe`。

本套件锁定三件事：

1. `LOADING_ANCHORS` 同时认「进入/加载」两套文案（% / 资源版本 的配套判据不变）；
2. 离开公告面板即作废 45s 起点，误判回头要重新计时，不再拿旧起点第一帧判死；
3. 进度条还在涨时，带「公告」字样的帧只等不点、也不启动止损（防止文案再次改版）。

OCR 文本全部取自 12-18 实机失败帧（`失败帧 OCR 全量` 那一行 + `_ocr_scan` 明细），
不打桩 OCR 引擎、不碰真实窗口/鼠标。
"""

import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import nshm_launcher as nl  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def make_items(*pairs):
    """(text, (x, y)) → scan_window 同构条目（1920x1080 窗口局部坐标）。"""
    result = []
    for text, point in pairs:
        result.append(
            {
                "text": text,
                "norm": nl._norm_text(text),
                "conf": 0.99,
                "point": point,
                "screen_y": point[1],
            }
        )
    return result


# 12-18 11:57:55 失败帧（`[逆水寒] 失败帧 OCR 全量` 原样）：右侧栏 + 版权/防沉迷长句 +
# 中央「加载游戏中 80%」。旧判据里这一屏不含任何加载锚点 → 只剩「公告」兜底。
LOADING_80_FRAME = make_items(
    ("账号", (1851, 99)),
    ("公告", (1851, 155)),
    ("协议", (1851, 213)),
    ("修复", (1851, 271)),
    ("网络", (1851, 329)),
    ("设备", (1851, 387)),
    ("找回", (1851, 445)),
    ("退出", (1851, 503)),
    ("80%", (959, 649)),
    ("加载游戏中", (959, 704)),
    ("资源版本：261115000704107p11 引擎版本：1901558@1901558.8dfeC4Bd9EBcf4A3DEAe7E7EE348clf7", (1326, 1048)),
    ("本公司积极履行《网络游戏行业防沉迷自律公约》。本游戏为虚拟场景和情节", (500, 900)),
    ("拒绝盗版游戏。注意自我保护，谨防受骗上当。适度游戏益脑，沉迷游戏伤身。合理安排时间，享受健康生活", (600, 950)),
    ("出版物号：", (1300, 1000)),
    ("浙B2-20090185-54A", (1700, 1030)),
)

# 同一轮加载的前半段（`正在初始化游戏 55.00%`），旧锚点本来就能认——防止改动把好路径弄坏。
LOADING_INIT_FRAME = make_items(
    ("正在初始化游戏55.00%", (298, 1045)),
    ("资源版本：261115000704107p11 引擎版本：1901558@1901558.8dfeC4Bd9EBcf4A3DEAe7E7EE348clf7", (1327, 1048)),
)

# 12-25 版本更新后的实机维护/着色器帧（#1032/#1039）。
SHADER_COMPILE_FRAME = make_items(
    ("G500", (1749, 911)),
    ("(每个账号限领一次)更新后获得绑玉和神秘配饰", (1460, 976)),
    ("着色器渲染中20.02%，可能需要几分钟(Wifi环境会同时进行资源下载，下载速度2M/S)Bd9EBcf4A3DEAe7E7EE348clf7", (950, 1046)),
)
CLEAN_UNUSED_RESOURCE_FRAME = make_items(
    ("正在清理废弃资源文件，请稍候0.02%", (320, 1046)),
    ("资源版本：261212125213962p11", (1000, 1048)),
)
DELETE_UNUSED_CONFIG_FRAME = make_items(
    ("正在删除废弃配置资源，请稍后0.00%", (320, 1046)),
    ("资源版本：261212125213962p11", (1000, 1048)),
)
UPDATE_TABLE_FRAME = make_items(
    ("15.16M/15.19M 8.40M/s", (278, 974)),
    ("正在更新表数据", (232, 1046)),
    ("资源版本：261212125213962p11", (1000, 1048)),
)
SYNC_RESOURCE_FRAME = make_items(
    ("正在同步资源..", (225, 1043)),
    ("资源版本：261212125213962p11", (1000, 1048)),
)

# 12-13 19:39 真实公告面板帧（正文 + 底部「进入游戏」）：判据不能被新锚点吃掉。
ANNOUNCEMENT_FRAME = make_items(
    ("问题修正及功能优化公告", (900, 200)),
    ("【12月13日】", (560, 330)),
    ("进入游戏", (960, 820)),
)

MAIN_FRAME = make_items(
    ("上马H", (1846, 724)),
    ("跳跃空格", (1856, 888)),
    ("99(28)级", (1087, 993)),
    ("冲刺左Shift", (1675, 1036)),
)


def test_anchor_and_helpers():
    print("[1] LOADING_ANCHORS / parse_loading_percent / loading_progress_alive")
    check("锚点含「加载游戏中」", "加载游戏中" in nl.LOADING_ANCHORS)
    check("锚点含「加载中」", "加载中" in nl.LOADING_ANCHORS)
    check("锚点仍含旧文案「进入游戏中」", "进入游戏中" in nl.LOADING_ANCHORS)
    check("锚点含「着色器渲染中」", "着色器渲染中" in nl.LOADING_ANCHORS)
    check("锚点含「清理废弃资源文件」", "清理废弃资源文件" in nl.LOADING_ANCHORS)
    check("锚点含「删除废弃配置资源」", "删除废弃配置资源" in nl.LOADING_ANCHORS)
    check("锚点含「正在更新表数据」", "正在更新表数据" in nl.LOADING_ANCHORS)
    check("锚点含「正在同步资源」", "正在同步资源" in nl.LOADING_ANCHORS)

    cases = [
        ("加载游戏中80.00%", 80.0),
        ("正在初始化游戏55.00%", 55.0),
        ("正在初始化游戏60,30%", 60.3),
        ("进入游戏中40%", 40.0),
        ("着色器渲染中20.02%，可能需要几分钟(Wifi环境会同时进行资源下载，下载速度2M/S)", 20.02),
        ("正在清理废弃资源文件，请稍候0.02%", 0.02),
        ("正在删除废弃配置资源，请稍后0.00%", 0.0),
        ("80%", 80.0),
        ("99.5%", 99.5),
    ]
    for text, want in cases:
        got = nl.parse_loading_percent(make_items((text, (100, 900))))
        check(f"进度行 {text[:24]} → {want}", got == want, got)

    # 同帧同时有 Neac Protect Starting 31% 与锚点行时，必须优先取锚点行。
    mixed = make_items(
        ("Neac Protect", (1746, 903)),
        ("Starting", (1714, 964)),
        ("31%", (1895, 975)),
        ("正在初始化游戏60,30%", (298, 1046)),
    )
    check(
        "同帧存在 Neac 31% 时优先采信锚点行 60.3%",
        nl.parse_loading_progress(mixed) == ("正在初始化", 60.3),
        nl.parse_loading_progress(mixed),
    )

    not_progress = [
        "本次更新礼包最高立减50%折扣，详情见公告正文",
        "资源版本：261115000704107p11",
        "问题修正及功能优化公告",
    ]
    for text in not_progress:
        got = nl.parse_loading_percent(make_items((text, (100, 900))))
        check(f"非进度行不采信：{text[:12]}…", got is None, got)

    check("刚变化 → 仍算推进", nl.loading_progress_alive(1000.0, 990.0) is True)
    check("超过保持窗口 → 不再算推进",
          nl.loading_progress_alive(1000.0, 1000.0 - nl.LOADING_PROGRESS_HOLD_SEC - 1) is False)
    check("从未读到进度 → 不算推进", nl.loading_progress_alive(1000.0, 0.0) is False)


def test_stage_detection():
    print("[2] detect_stage：12-18 加载帧 / 旧文案 / 真公告面板")
    got = nl.detect_stage(LOADING_80_FRAME)
    check("12-18 实机帧（加载游戏中80%）→ 加载页", got == nl.STAGE_LOADING, got)
    got = nl.detect_stage(LOADING_INIT_FRAME)
    check("旧文案（正在初始化游戏55%）→ 加载页", got == nl.STAGE_LOADING, got)
    for label, frame in (
        ("12-25 着色器渲染中 20.02%", SHADER_COMPILE_FRAME),
        ("12-25 清理废弃资源文件", CLEAN_UNUSED_RESOURCE_FRAME),
        ("12-25 删除废弃配置资源", DELETE_UNUSED_CONFIG_FRAME),
        ("12-25 正在更新表数据", UPDATE_TABLE_FRAME),
        ("12-25 正在同步资源", SYNC_RESOURCE_FRAME),
    ):
        got = nl.detect_stage(frame)
        check(f"{label} → 加载页", got == nl.STAGE_LOADING, got)
    got = nl.detect_stage(ANNOUNCEMENT_FRAME)
    check("真公告面板仍判公告面板", got == nl.STAGE_ANNOUNCEMENT, got)

    # 没有任何进度证据、只有「公告」→ 仍是公告面板（兜底判据不能被新锚点架空）
    bare = make_items(("问题修正及功能优化公告", (900, 200)), ("【12月13日】", (560, 330)))
    check("无进度证据的公告帧仍是公告面板",
          nl.detect_stage(bare) == nl.STAGE_ANNOUNCEMENT, nl.detect_stage(bare))

    # 「加载中」当锚点必须配 % / 资源版本，单独一个词不算（防别处撞词）
    only_word = make_items(("加载中", (900, 600)))
    check("只有「加载中」缺进度证据 → 不判加载页",
          nl.detect_stage(only_word) != nl.STAGE_LOADING, nl.detect_stage(only_word))


class Player:
    """按脚本逐帧回放的窗口/OCR/点击替身（不碰真实窗口）。"""

    def __init__(self, frames):
        self.frames = list(frames)
        self.i = 0
        self.scans = 0
        self.clicks = []
        self._orig = None

    def install(self):
        self._orig = (
            nl.is_admin,
            nl.find_game_window,
            nl.scan_window,
            nl.window_size,
            nl.click_at,
        )
        nl.is_admin = lambda: True
        nl.find_game_window = lambda: 4242
        nl.scan_window = self.scan
        nl.window_size = lambda hwnd: (1920, 1080)
        nl.click_at = self.click

    def restore(self):
        (
            nl.is_admin,
            nl.find_game_window,
            nl.scan_window,
            nl.window_size,
            nl.click_at,
        ) = self._orig

    def scan(self, logger, hwnd):
        frame = self.frames[min(self.i, len(self.frames) - 1)]
        self.i += 1
        self.scans += 1
        return frame

    def click(self, logger, hwnd, point):
        self.clicks.append(point)
        return True


def run_drive(frames, **overrides):
    """直接跑 `_drive_to_main`，把时间常量压到秒级，其余保持模块默认。"""
    player = Player(frames)
    orig = (
        nl.CLICK_RETRY_SEC,
        nl.ENTRY_CLICK_LIMIT,
        nl.SHELL_NO_ENTRY_WAIT_SEC,
        nl.LOADING_PROGRESS_HOLD_SEC,
    )
    nl.CLICK_RETRY_SEC = 0.0
    nl.ENTRY_CLICK_LIMIT = 3
    nl.SHELL_NO_ENTRY_WAIT_SEC = overrides.pop("shell_no_entry_wait", 0.25)
    nl.LOADING_PROGRESS_HOLD_SEC = overrides.pop("progress_hold", 120.0)
    player.install()
    try:
        ok, msg = nl._drive_to_main(
            logging.getLogger("test"),
            None,
            nl.time.time() + overrides.pop("timeout", 5.0),
            login_wait_sec=1.0,
            poll_sec=0.01,
        )
    finally:
        player.restore()
        (
            nl.CLICK_RETRY_SEC,
            nl.ENTRY_CLICK_LIMIT,
            nl.SHELL_NO_ENTRY_WAIT_SEC,
            nl.LOADING_PROGRESS_HOLD_SEC,
        ) = orig
    return ok, msg, player


def test_progress_hold_chain():
    print("[3] 加载帧带「公告」但进度在涨：只等不点、不启动 45s 止损")
    # 公告面板（可点）→ 三帧「文案没被识别成锚点」的加载帧（只有 公告 + 递增百分比）
    # → 主世界。旧逻辑第一帧带公告的加载帧就会被 45s 止损收口。
    loaded = [
        make_items(("公告", (1851, 155)), ("加载进度校验中80.00%", (959, 700))),
        make_items(("公告", (1851, 155)), ("加载进度校验中90.00%", (959, 700))),
        make_items(("公告", (1851, 155)), ("加载进度校验中99.00%", (959, 700))),
    ]
    frames = [ANNOUNCEMENT_FRAME] + loaded + [MAIN_FRAME, MAIN_FRAME, MAIN_FRAME]
    ok, msg, player = run_drive(frames)
    check("误判帧不阻断 → 走到主世界", ok is True, msg)
    check("只在公告面板点了 1 次（加载帧不点）", len(player.clicks) == 1, player.clicks)


def test_announcement_timer_resets():
    print("[4] 离开公告面板后回头再判公告面板：45s 必须重新计时")
    # 公告（可点）→ 若干加载帧（含进度，耗时超过 45s 窗口）→ 公告面板漏识按钮。
    # 旧逻辑第一个漏识帧就满足「连续 45s」立刻失败；新逻辑要重新等满窗口。
    loading_frames = [
        make_items(("公告", (1851, 155)), (f"加载进度校验中{80 + k}%", (959, 700)))
        for k in range(0, 3)
    ]
    no_entry = make_items(("问题修正及功能优化公告", (900, 200)), ("【12月13日】", (560, 330)))
    frames = [ANNOUNCEMENT_FRAME] + loading_frames + [no_entry] * 200
    ok, msg, player = run_drive(
        frames, shell_no_entry_wait=0.25, progress_hold=0.05
    )
    check("仍按公告面板收口（不是别的原因失败）", ok is False and "公告面板连续" in msg, msg)
    # 进入「漏识按钮」阶段后至少扫了若干帧才收口（旧逻辑是第 1 帧就判死）
    after = player.i - (1 + len(loading_frames))
    check(f"重新计时：漏识后扫了 {after} 帧才收口（≥5）", after >= 5, after)
    check("加载帧没有被点（只有公告面板那 1 次）", len(player.clicks) == 1, player.clicks)


def test_static_guards():
    print("[5] 静态防退化：旧起点清零 + 进度保持接线仍在")
    source = (
        PROJECT_ROOT / "src" / "game_auto" / "runtime" / "nshm_launcher.py"
    ).read_text(encoding="utf-8")
    check(
        "离开公告面板要清 announcement_since",
        "if stage != STAGE_ANNOUNCEMENT:\n            announcement_since = None" in source,
    )
    check("公告面板分支先看进度是否仍在推进",
          "if loading_progress_alive(now, loading_pct_at):" in source)
    check("每帧都采样加载进度", "progress = parse_loading_progress(items)" in source)


def test_loading_deadline_extension():
    print("[6] 加载/着色器进度真实上涨时顺延超时；卡死时不再顺延、诚实收口")
    orig = (nl.LOADING_EXTEND_GRACE_SEC, nl.MAX_LOADING_EXTEND_SEC)
    nl.LOADING_EXTEND_GRACE_SEC = 0.25
    nl.MAX_LOADING_EXTEND_SEC = 0.8
    try:
        # 20 帧持续推进（总耗时 ~0.2s+，初始 timeout=0.06s）：顺延后能顺利走到主世界。
        prog_frames = [
            make_items((f"着色器渲染中{5 + k * 4}.00%，可能需要几分钟", (300, 1045)))
            for k in range(12)
        ]
        ok, msg, _ = run_drive(prog_frames + [MAIN_FRAME, MAIN_FRAME, MAIN_FRAME], timeout=0.06)
        check("着色器进度上涨 → 顺延后走到主世界", ok is True, msg)

        # 卡在 20.02% 不动：超过 grace 后不再顺延，必须诚实超时而不是死循环。
        stuck = [
            make_items(("着色器渲染中20.02%，可能需要几分钟", (300, 1045)))
        ] * 200
        ok, msg, _ = run_drive(stuck, timeout=0.08)
        check(
            "着色器进度卡死 → 诚实超时收口（页面=加载页）",
            ok is False and "当前页面：加载页" in msg,
            msg,
        )

        # 超过 MAX_LOADING_EXTEND_SEC 硬封顶：即便一直在涨也必须收口，不无限挂起。
        nl.MAX_LOADING_EXTEND_SEC = 0.15
        nl.LOADING_EXTEND_GRACE_SEC = 0.5
        forever = [
            make_items((f"着色器渲染中{min(99.99, k * 0.5):.2f}%", (300, 1045)))
            for k in range(200)
        ]
        ok, msg, _ = run_drive(forever, timeout=0.05)
        check(
            "超过硬封顶 → 强制收口（不无限挂起）",
            ok is False and "当前页面：加载页" in msg,
            msg,
        )
    finally:
        nl.LOADING_EXTEND_GRACE_SEC, nl.MAX_LOADING_EXTEND_SEC = orig


def main():
    test_anchor_and_helpers()
    test_stage_detection()
    test_progress_hold_chain()
    test_announcement_timer_resets()
    test_static_guards()
    test_loading_deadline_extension()
    print()
    if FAILURES:
        print(f"共 {len(FAILURES)} 项失败: {FAILURES}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
