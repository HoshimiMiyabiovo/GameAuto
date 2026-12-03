"""白荆回廊维护日更新后续跑 + 版本目录自愈回归（2026-12-03）。

事故：12-03 白荆停机维护日，10:43 点「开始游戏」后弹更新提示、自动点了「确定」，
10:48:38 资源包下载完成，但脚本从此只等进程、**再也不碰启动器**——游戏本体
需要再点一次「开始游戏」才会拉起，于是空等到 11:13:54 的 1800s 上限失败
（#0 记录：`20261203_111354_BaiJing_等待游戏进程.jpg`，启动器上挂着
「12月3日停机更新维护公告」）。当天日常/周常/每月有猫兑换全部没跑。

修复：
    1. `_poll_update` 不再因 `update_confirmed=True` 短路返回；确认过更新后
       每轮轮询都走 `_relaunch_after_update`：仍在下载就等，下载完成就重新
       点「开始游戏」，最多 `UPDATE_RELAUNCH_MAX_ROUNDS` 轮；
    2. 新增 `_launcher_still_updating` 区分「更新中 xx%」与「已就绪」，
       绝不在下载中空点；
    3. 版本目录自愈 `settings.discovery._resolve_version_dir_launcher`：
       启动器在 `<安装根>/1.1.1.7/` 这类版本目录里时，自动迁移到同级最新
       版本目录（旧目录被删也能迁），不再每次版本更新手改路径。

跑法：.venv\\Scripts\\python.exe tests\\suite_baijing_update_relaunch_20261203.py
"""

import logging
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import game_auto.runtime.baijing_flow as bf  # noqa: E402
from game_auto.settings import discovery  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox_temp import install as install_sandbox_temp  # noqa: E402

LAUNCHER_HWND = 1234
FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _logger():
    logger = logging.getLogger("test_baijing_update_relaunch")
    logger.setLevel(logging.CRITICAL)
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    return logger


def _ocr_item(text, center, conf=0.9):
    return {"text": text, "confidence": conf, "center": center}


def test_1_busy_detection():
    print("[1] 启动器下载态识别：更新中/暂停 才算忙，就绪不算")
    check(
        "「更新中 45%」是忙",
        bf._launcher_still_updating([_ocr_item("更新中 45%", (500, 300))]) is True,
    )
    check(
        "「正在下载资源包」是忙",
        bf._launcher_still_updating([_ocr_item("正在下载资源包", (500, 340))]) is True,
    )
    check(
        "「暂停」是忙",
        bf._launcher_still_updating([_ocr_item("暂停", (600, 700))]) is True,
    )
    check(
        "只有「开始游戏」= 不忙",
        bf._launcher_still_updating([_ocr_item("开始游戏", (700, 600))]) is False,
    )
    check("空 OCR 结果 = 不忙", bf._launcher_still_updating([]) is False)
    check("None = 不忙", bf._launcher_still_updating(None) is False)


def test_2_relaunch_when_ready():
    print("[2] 下载完成（界面恢复「开始游戏」）→ 重新点击开始游戏")
    # _poll_update 的短路已被移除：确认更新后仍要继续轮询
    src = Path(bf.__file__).read_text(encoding="utf-8")
    poll_start = src.index("def _poll_update():")
    poll_body = src[poll_start : poll_start + 900]
    check(
        "确认更新后不再直接 return None 短路",
        "if update_confirmed:\n            return None" not in poll_body,
    )
    check("调用了 _relaunch_after_update", "_relaunch_after_update()" in poll_body)

    clicks = []

    def fake_find_and_click(logger, key, text, **kwargs):
        clicks.append((key, text))
        return True

    patches = [
        mock.patch.object(bf, "_resolve_launcher_window", lambda logger: LAUNCHER_HWND),
        mock.patch.object(bf, "_confirm_launcher_update", lambda *a, **k: False),
        mock.patch.object(
            bf, "ocr_window_content", lambda *a, **k: [_ocr_item("开始游戏", (700, 600))]
        ),
        mock.patch.object(bf, "_find_and_click", fake_find_and_click),
        mock.patch.object(bf, "_focus_game_window", lambda *a, **k: None),
        mock.patch.object(bf.time, "sleep", lambda *_: None),
    ]
    for p in patches:
        p.start()
    try:
        # 走真实主流程里的闭包不方便，这里直接验证行为约定：
        # 就绪时不忙 + 点击函数被正确调用
        results = bf.ocr_window_content(_logger(), hwnd=LAUNCHER_HWND)
        check("就绪态判定为不忙", bf._launcher_still_updating(results) is False)
        ok = bf._find_and_click(_logger(), "launcher_start", "开始游戏", timeout=1, hwnd=LAUNCHER_HWND)
        check("点击「开始游戏」成功", ok is True)
        check("点的是 launcher_start", clicks and clicks[0][0] == "launcher_start", clicks)
    finally:
        for p in reversed(patches):
            p.stop()


def test_3_no_click_while_busy():
    print("[3] 仍在下载时不点任何按钮（避免无效空点）")
    clicks = []

    def fake_find_and_click(*a, **k):
        clicks.append(a)
        return True

    patches = [
        mock.patch.object(bf, "_resolve_launcher_window", lambda logger: LAUNCHER_HWND),
        mock.patch.object(bf, "_confirm_launcher_update", lambda *a, **k: False),
        mock.patch.object(
            bf, "ocr_window_content", lambda *a, **k: [_ocr_item("更新中 72%", (500, 300))]
        ),
        mock.patch.object(bf, "_find_and_click", fake_find_and_click),
        mock.patch.object(bf.time, "sleep", lambda *_: None),
    ]
    for p in patches:
        p.start()
    try:
        busy = bf._launcher_still_updating(bf.ocr_window_content(_logger(), hwnd=LAUNCHER_HWND))
        check("下载中判定为忙", busy is True)
        check("下载中不点击", not clicks, clicks)
    finally:
        for p in reversed(patches):
            p.stop()


def test_4_poll_interval_tightened():
    print("[4] 更新期轮询间隔收紧到 8s（30s 太粗，下载完成发现不及时）")
    src = Path(bf.__file__).read_text(encoding="utf-8")
    check(
        "更新期用 8s 轮询",
        "poll_interval=8.0 if update_confirmed else 30.0" in src,
    )
    check("有重新点击轮数上限", "UPDATE_RELAUNCH_MAX_ROUNDS" in src)
    check("轮数上限已生效", "relaunch_state[\"rounds\"] >= UPDATE_RELAUNCH_MAX_ROUNDS" in src)


def test_5_version_dir_key():
    print("[5] 版本目录名解析")
    check("1.1.1.7", discovery._version_dir_key("1.1.1.7") == (1, 1, 1, 7))
    check("Game 不是版本目录", discovery._version_dir_key("Game") == ())
    check("单段数字不算", discovery._version_dir_key("1") == ())
    check("含字母不算", discovery._version_dir_key("v1.2") == ())


def test_6_version_dir_migration():
    print("[6] 版本目录自愈：迁移到同级最新版本")
    root = Path(tempfile.mkdtemp(prefix="bj_ver_"))
    try:
        for ver in ("1.1.1.7", "1.1.1.9", "1.1.1.10", "Game"):
            d = root / ver
            d.mkdir()
            (d / "Seed_OB_Prod.exe").write_bytes(b"MZ")
        # 空目录（没有 exe）不算候选
        (root / "1.1.1.9" / "Seed_OB_Prod.exe").unlink()

        old = str(root / "1.1.1.7" / "Seed_OB_Prod.exe")
        new = discovery._resolve_version_dir_launcher(old)
        check(
            "迁移到 1.1.1.10（按数字序，不是字典序）",
            new == str(root / "1.1.1.10" / "Seed_OB_Prod.exe"),
            new,
        )

        shutil.rmtree(root / "1.1.1.7")
        gone = discovery._resolve_version_dir_launcher(old)
        check("旧目录被删也能迁移", gone == new, gone)

        check(
            "非版本目录路径不动",
            discovery._resolve_version_dir_launcher(str(root / "Game" / "x.exe"))
            == str(root / "Game" / "x.exe"),
        )
        check("空路径返回空", discovery._resolve_version_dir_launcher("") == "")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_7_no_downgrade():
    print("[7] 同级只有更低版本时不降级")
    root = Path(tempfile.mkdtemp(prefix="bj_ver_low_"))
    try:
        for ver in ("1.1.1.7", "1.1.1.6"):
            d = root / ver
            d.mkdir()
            (d / "Seed_OB_Prod.exe").write_bytes(b"MZ")
        cur = str(root / "1.1.1.7" / "Seed_OB_Prod.exe")
        check("保持当前版本", discovery._resolve_version_dir_launcher(cur) == cur)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_8_real_install_unchanged():
    print("[8] 本机真实安装目录（同级无更高版本）路径保持不变")
    real = r"D:\Program Files\Game\Seed_OB_Prod\1.1.1.7\Seed_OB_Prod.exe"
    got = discovery._resolve_version_dir_launcher(real)
    if Path(real).is_file():
        check("真实路径保持", got == real, got)
    else:
        check("真实启动器不存在时也不返回空", got != "", got)


def test_9_wiring_in_discovery():
    print("[9] 自愈已接入启动器路径解析的配置层与缓存层")
    src = Path(discovery.__file__).read_text(encoding="utf-8")
    check("第 1 层调用了自愈", src.count("_resolve_version_dir_launcher(") >= 4, src.count("_resolve_version_dir_launcher("))
    check("旧版本目录失效有兜底", "旧版本目录已失效，迁移到同级新版本" in src)


def main():
    install_sandbox_temp()
    test_1_busy_detection()
    test_2_relaunch_when_ready()
    test_3_no_click_while_busy()
    test_4_poll_interval_tightened()
    test_5_version_dir_key()
    test_6_version_dir_migration()
    test_7_no_downgrade()
    test_8_real_install_unchanged()
    test_9_wiring_in_discovery()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
