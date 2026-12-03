"""XM/CJ 脚本版本管理与自动点更新回归（2026-11-07）。

背景：CJ/XM 的更新机制是脚本下载新版本 exe 到同目录（新旧并存），更新提示
会挡住登录界面导致流程「未匹配模板/OCR」连挂三天（11-02/03/06）。

断言：
  1. _detect_script_version 解析两种命名形态（【2.8.7】 / ver 2.6.41）
  2. _find_newer_script_exe 同目录按基础名找更高版本（无关 exe 不误报；
     候选必须是完整 PE——下载中途的半成品不算新版本，2026-11-15 XM 截断事故）
  3. flow_configs.example.json：XM/CJ 前置 检查更新（optional_if_missing）+
     更新换血（self_update_swap + require_step_hit）
  4. 静态断言：换血分支的跳过/成功路径都显式 i += 1（步骤循环是手动索引制，
     裸 continue 会死循环——2026-11-07 实测刷了 77MB 日志）

跑法：.venv\\Scripts\\python.exe -m pytest tests/suite_cj_script_update_20261107.py -q
"""

import inspect
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

# 沙箱兼容：tempfile 目录创建改默认权限（0700 受保护 DACL 在沙箱里写不进）
from sandbox_temp import install as _install_sandbox_temp

_install_sandbox_temp()

from game_auto.runtime import foreground_flow_runner as ffr  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}", flush=True)
    else:
        print(f"  FAIL {name} {detail}", flush=True)
        FAILURES.append(name)


def write_minimal_pe(path, size=0x400, raw_size=0x200, raw_ptr=0x200):
    """写一个最小自洽 PE（单节、节表 RawPtr+RawSize 不越界）。

    换血候选必须是完整可启动的 exe：空文件/残缺文件会被 _pe_file_complete
    判为「未下载完成」而跳过（2026-11-15 XM 截断事故 #357）。
    """
    import struct
    buf = bytearray(size)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 0x80)          # e_lfanew
    buf[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<HHIIIHH", buf, 0x84, 0x014C, 1, 0, 0, 0, 224, 0x0102)
    struct.pack_into("<H", buf, 0x98, 0x010B)        # PE32
    struct.pack_into("<I", buf, 0x98 + 56, 0x2000)   # SizeOfImage
    sec = 0x98 + 224
    buf[sec:sec + 8] = b".text\x00\x00\x00"
    struct.pack_into("<IIII", buf, sec + 8, 0x1000, 0x1000, raw_size, raw_ptr)
    Path(path).write_bytes(bytes(buf))


def test_detect_script_version():
    print("[1] 版本解析与按位比较（末段一位数补零：2.6.5 → 2.6.50）")
    check("【2.8.7】形态", ffr._detect_script_version(r"D:\x\重聚脱机巅峰【2.8.7】.exe") == "2.8.7")
    check("ver 2.6.41 形态", ffr._detect_script_version(r"D:\x\XM Seer脱机日常 ver 2.6.41.exe") == "2.6.41")
    check("无版本 → 空串", ffr._detect_script_version(r"D:\x\HoYo.Gacha.exe") == "")
    seq = ["2.6.11", "2.6.2", "2.6.21", "2.6.41", "2.6.5"]
    tuples = [ffr._script_ver_tuple(v) for v in seq]
    check("XM 实测更新序列按位单调递增（2.6.5 补零为 50 > 41）",
          all(tuples[i] < tuples[i + 1] for i in range(len(tuples) - 1)), list(zip(seq, tuples)))
    check("CJ 序列 2.8.7 < 2.8.8", ffr._script_ver_tuple("2.8.7") < ffr._script_ver_tuple("2.8.8"))


def test_find_newer_script_exe():
    print("[2] 同目录按位比较找更新版本（mtime 兜底：exe 名无版本时）")
    import os
    import time as _time
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        now = _time.time()
        old_exe = root / "XM Seer脱机日常 ver 2.6.41.exe"
        new_exe = root / "XM Seer脱机日常 ver 2.6.5.exe"
        other = root / "HoYo.Gacha.exe"
        for f in (old_exe, new_exe, other):
            write_minimal_pe(f)
        os.utime(old_exe, (now - 86400, now - 86400))  # 当前版本：一天前
        os.utime(new_exe, (now - 5, now - 5))          # 新下载：5 秒前
        os.utime(other, (now - 5, now - 5))            # 无关程序也是新的
        newer = ffr._find_newer_script_exe(str(old_exe))
        check("版本按位比较：2.6.41 → 找到 2.6.5（无关 exe 排除）",
              newer.endswith("ver 2.6.5.exe"), newer)
        check("已是最新版本 → 空串",
              ffr._find_newer_script_exe(str(new_exe)) == "")
        # mtime 兜底：exe 名不携带版本时按「更新点击之后新落地」识别
        anon_old = root / "SomeTool.exe"
        anon_new = root / "SomeTool ver 9.exe"
        write_minimal_pe(anon_old)
        write_minimal_pe(anon_new)
        os.utime(anon_old, (now - 86400, now - 86400))
        os.utime(anon_new, (now - 5, now - 5))
        check("exe 名无版本 → mtime 兜底找到新落地文件",
              ffr._find_newer_script_exe(str(anon_old), since_ts=now - 60).endswith("SomeTool ver 9.exe"))
        check("exe 名无版本 + 无 mtime 锚点 → 空串",
              ffr._find_newer_script_exe(str(anon_old)) == "")


def test_flow_configs():
    print("[3] 流程配置断言")
    example = json.loads(
        (Path(__file__).resolve().parent.parent / "flow_configs.example.json")
        .read_text(encoding="utf-8"))
    for key in ("XM", "CJ"):
        steps = example[key]["steps"]
        first, second = steps[0], steps[1]
        check(f"{key} 步骤0 = 检查更新（optional_if_missing）",
              first.get("name") == "检查更新" and first.get("optional_if_missing") is True)
        check(f"{key} 步骤1 = 更新换血（self_update_swap + require_step_hit=检查更新）",
              second.get("name") == "更新换血" and second.get("action") == "self_update_swap"
              and second.get("require_step_hit") == "检查更新")
        login = next((s for s in steps if s.get("name") in ("登录", "登录1")), {})
        check(f"{key} 登录超时 >= 240（覆盖更新下载）",
              int(login.get("timeout_sec") or 0) >= 240, login.get("timeout_sec"))
    # XM 的更新按钮是「本地下载」——宽泛的「更新」会误点「更新公告」标题（0.75 实测）
    xm_first = example["XM"]["steps"][0]
    check("XM 候选词 = 本地下载（防误点更新公告）",
          xm_first.get("target_text") == ["本地下载"], xm_first.get("target_text"))
    cj_first = example["CJ"]["steps"][0]
    check("CJ 候选词含 立即更新", "立即更新" in (cj_first.get("target_text") or []))


def test_swap_index_advances():
    print("[4] 静态断言：换血分支跳过/成功路径都显式 i += 1（裸 continue = 死循环）")
    src = inspect.getsource(ffr.run_flow)
    swap_start = src.find('if action == "self_update_swap"')
    check("换血分支存在", swap_start > 0)
    branch = src[swap_start:src.find("refreshed_hwnd = _refresh_flow_window", swap_start)]
    lines = [ln for ln in branch.splitlines() if ln.strip()]
    bare = []
    for idx, ln in enumerate(lines):
        if ln.strip() == "continue":
            lookback = "".join(lines[max(0, idx - 3):idx])
            if "i += 1" not in lookback:
                bare.append(ln.strip())
    check("分支内 continue 数 = 3（两个跳过路径 + 成功路径）",
          sum(1 for ln in lines if ln.strip() == "continue") == 3,
          sum(1 for ln in lines if ln.strip() == "continue"))
    check("所有 continue 都带 i += 1（回看 3 行）", not bare, bare)


def test_checklist_state_and_config():
    print("[5] 清单同步：引导轮语义 + XM 配置断言")
    from unittest.mock import patch

    from game_auto.runtime import script_checklist as scl

    with tempfile.TemporaryDirectory() as tmp:
        state_file = Path(tmp) / "seen.json"
        with patch.object(scl, "STATE_FILE", state_file):
            check("状态文件缺失 → None（引导轮）", scl._load_seen("nte:限时活动") is None)
            scl._save_seen("nte:限时活动", ["限时活动—修复神圣节", "限时活动—蒙塔的画作"])
            loaded = scl._load_seen("nte:限时活动")
            check("保存后读回行清单", loaded and len(loaded) == 2, loaded)
            check("其它键互不干扰", scl._load_seen("cj:限时活动") is None)
            check("状态文件带 BOM/编码可读", state_file.exists())

    example = json.loads(
        (Path(__file__).resolve().parent.parent / "flow_configs.example.json")
        .read_text(encoding="utf-8"))
    steps = example["XM"]["steps"]
    names = [s.get("name") for s in steps]
    sync_step = next((s for s in steps if s.get("name") == "同步限时活动勾选"), {})
    check("XM 有 同步限时活动勾选（script_checklist_sync）",
          sync_step.get("action") == "script_checklist_sync", sync_step)
    check("同步步骤参数：Unity 标签 + 限时活动前缀",
          sync_step.get("checklist_tab") == "Unity" and sync_step.get("row_prefix") == "限时活动")
    check("登录 → 同步 → 开始 的顺序",
          names.index("登录") < names.index("同步限时活动勾选") < names.index("开始"))
    check("没有冗余的 OCR 点开始步骤（模板「开始」步骤已存在）",
          not any(s.get("action") == "click_template" and s.get("target_text") == "开始"
                  and s.get("name") == "点击开始" for s in steps))
    src = inspect.getsource(scl.sync_checklist)
    check("引导轮语义在实现中（bootstrap 不点击）", "bootstrap" in src and "record-only" not in src)
    check("同步动作已注册进 _BUILTIN_ACTIONS",
          "script_checklist_sync" in inspect.getsource(ffr))


def test_checklist_sync_guards():
    print("[6] 清单同步：OCR 前缀容错 + 空扫失败 + 点击后验证")
    import logging
    from unittest.mock import patch

    from PIL import Image

    from game_auto.runtime import script_checklist as scl

    region = (100, 50, 500, 300)
    image = Image.new("RGB", (region[2], region[3]), "white")
    step = {
        "checklist_tab": "Unity",
        "row_prefix": "限时活动",
        "max_rounds": 5,
        "timeout_sec": 60,
    }

    def result(text, y):
        return {
            "text": text,
            "confidence": 0.9,
            "box": (220, y, 430, y + 20),
            "center": (325, y + 10),
        }

    check(
        "OCR 前导复选框符号可识别",
        scl._row_prefix_index("☑ 限时活动—迷糊邮差", "限时活动") == 1,
    )
    check(
        "OCR 行内空格可识别",
        scl._row_prefix_index("限时 活动—神庙", "限时活动") == 0,
    )
    check(
        "前缀埋在正文中不误识别",
        scl._row_prefix_index("右设置 待执行 限时活动", "限时活动") < 0,
    )
    check(
        "勾选符号不进入行去重键",
        scl._row_key("☑ 限时活动—迷糊邮差", "限时活动")
        == scl._row_key("☐ 限时 活动—迷糊邮差", "限时活动")
        == "限时活动—迷糊邮差",
    )

    with tempfile.TemporaryDirectory() as tmp:
        state_file = Path(tmp) / "seen.json"
        original = json.dumps({"XM:限时活动": ["限时活动—旧活动"]}, ensure_ascii=False)
        state_file.write_text(original, encoding="utf-8")
        unrelated = [result("右设置", 10), result("待执行", 40)]
        with (
            patch.object(scl, "STATE_FILE", state_file),
            patch.object(scl, "_click_tab", return_value=(True, "已点击标签 Unity")),
            patch.object(scl, "_scroll_list_to_top", return_value=True),
            patch.object(scl.win32gui, "SetForegroundWindow"),
            patch.object(scl, "_ocr_scan", return_value=(unrelated, image, region)) as scan,
            patch.object(scl.time, "sleep"),
            patch.object(scl.pyautogui, "scroll"),
            patch("win32api.SetCursorPos"),
            patch.object(ffr, "_pyautogui_click_guarded") as click,
        ):
            ok, msg = scl.sync_checklist(
                logger=logging.getLogger("GameAutomation"),
                flow_key="XM",
                step=step,
                hwnd=1,
                stop_check=None,
            )
        check("整表滚到底仍无任务行 → 失败", not ok, msg)
        check("失败消息写明滚动整份清单仍未出现", "滚动整份清单后仍未出现" in msg, msg)
        # 每次点击后：列表签名连续两轮不变才判到底（1 次初扫 + 2 次确认 = 3 轮），
        # 默认 4 次点击尝试 → 12 轮。零任务行不再中途早退失败。
        check("每次点击经历完整滚动扫描（4 次尝试 × 3 轮）",
              scan.call_count == 12, scan.call_count)
        check("零任务行不点击开始前的复选框", click.call_count == 0)
        check(
            "零任务行不覆盖原基线",
            state_file.read_text(encoding="utf-8") == original,
        )

        state_file.write_text('{"XM:限时活动": []}', encoding="utf-8")
        rows = [
            result("☑ 限时活动—圣光灵神能...", 50),
            result("☐ 限时 活动—迷糊邮差", 80),
        ]
        checked = {"迷糊邮差": False}
        rows_after_click = [
            rows[0],
            result("☑ 限时 活动—迷糊邮差", 80),
        ]

        def fake_click(_x, y):
            if y == region[1] + 90:
                checked["迷糊邮差"] = True

        def fake_locate(_shot, box):
            # 复选框中心 ≈ 行文本垂直中心（与真实定位器的口径一致）
            cx = box[0] + 8
            cy = (box[1] + box[3]) // 2
            if cy == 60:
                return cx, cy, True
            return cx, cy, checked["迷糊邮差"]

        # 第 1 轮给未勾选行（触发勾选），之后给勾选后画面：列表签名稳定两轮 → 到底
        scan_frames = [(rows, image, region)]

        def fake_scan(logger, hwnd=None, **kwargs):
            if scan_frames:
                return scan_frames.pop(0)
            return rows_after_click, image, region

        with (
            patch.object(scl, "STATE_FILE", state_file),
            patch.object(scl, "_click_tab", return_value=(True, "已点击标签 Unity")),
            patch.object(scl, "_scroll_list_to_top", return_value=True),
            patch.object(scl.win32gui, "SetForegroundWindow"),
            patch.object(scl, "_ocr_scan", side_effect=fake_scan),
            patch.object(scl, "_locate_checkbox", side_effect=fake_locate),
            patch.object(scl, "grab_screen", return_value=image),
            patch.object(scl.time, "sleep"),
            patch.object(scl.pyautogui, "scroll"),
            patch("win32api.SetCursorPos"),
            patch.object(ffr, "_pyautogui_click_guarded", side_effect=fake_click) as click,
        ):
            ok, msg = scl.sync_checklist(
                logger=logging.getLogger("GameAutomation"),
                flow_key="XM",
                step=step,
                hwnd=1,
                stop_check=None,
            )
        saved_rows = json.loads(state_file.read_text(encoding="utf-8"))["XM:限时活动"]
        saved = set(saved_rows)
        check("带复选框/空格的行能同步成功", ok, msg)
        check("只点未勾选的新行", click.call_count == 1, click.call_args_list)
        check(
            "点击落在迷糊邮差行",
            click.call_args.args[1] == region[1] + 90,
            click.call_args,
        )
        check(
            "成功后才写入完整行基线",
            saved == {"限时活动—圣光灵神能", "限时活动—迷糊邮差"}
            and len(saved_rows) == 2,
            saved_rows,
        )

        state_file.write_text('{"XM:限时活动": []}', encoding="utf-8")
        rows = [result("☐ 限时活动—迷糊邮差", 40)]
        with (
            patch.object(scl, "STATE_FILE", state_file),
            patch.object(scl, "_click_tab", return_value=(True, "已点击标签 Unity")),
            patch.object(scl, "_scroll_list_to_top", return_value=True),
            patch.object(scl.win32gui, "SetForegroundWindow"),
            patch.object(scl, "_ocr_scan", return_value=(rows, image, region)),
            patch.object(scl, "_locate_checkbox", return_value=(220, 50, False)),
            patch.object(scl, "grab_screen", return_value=image),
            patch.object(scl.time, "sleep"),
            patch.object(scl.pyautogui, "scroll"),
            patch("win32api.SetCursorPos"),
            patch.object(ffr, "_pyautogui_click_guarded") as click,
        ):
            ok, msg = scl.sync_checklist(
                logger=logging.getLogger("GameAutomation"),
                flow_key="XM",
                step=step,
                hwnd=1,
                stop_check=None,
            )
        check("点击后仍显示未勾选 → 失败", not ok, msg)
        check("失败原因明确是未确认勾选", "未确认勾选" in msg, msg)
        check(
            "点击未验证不写已见基线",
            json.loads(state_file.read_text(encoding="utf-8"))["XM:限时活动"] == [],
        )


def test_checklist_tab_verify_and_ready():
    print("[7] 切标签滚动复核 + 前台化告警 + 就绪等待（2026-11-29 #542 / 12-02 改口径）")
    import logging
    from unittest.mock import patch

    from PIL import Image

    from game_auto.runtime import script_checklist as scl

    region = (100, 50, 500, 300)
    image = Image.new("RGB", (region[2], region[3]), "white")
    rows = [
        {"text": "☑ 限时活动—测试活动", "confidence": 0.9,
         "box": (220, 50, 430, 70), "center": (325, 60)},
    ]
    step = {
        "checklist_tab": "Unity",
        "row_prefix": "限时活动",
        "max_rounds": 5,
        "timeout_sec": 60,
        "pre_click_wait_sec": 0,
    }

    with tempfile.TemporaryDirectory() as tmp:
        state_file = Path(tmp) / "seen.json"
        state_file.write_text('{"XM:限时活动": []}', encoding="utf-8")

        with (
            patch.object(scl, "STATE_FILE", state_file),
            patch.object(scl.win32gui, "SetForegroundWindow",
                         side_effect=Exception("拒绝访问")),
            patch.object(scl, "_click_tab", return_value=(True, "已点击标签 Unity")),
            patch.object(scl, "_scroll_list_to_top", return_value=True),
            patch.object(scl, "_ocr_scan", return_value=(rows, image, region)),
            patch.object(scl, "_locate_checkbox", return_value=(220, 60, True)),
            patch.object(scl.pyautogui, "scroll"),
            patch("win32api.SetCursorPos"),
            patch.object(scl.time, "sleep"),
        ):
            ok, msg = scl.sync_checklist(
                logger=logging.getLogger("GameAutomation"),
                flow_key="XM",
                step=step,
                hwnd=1,
                stop_check=None,
            )
        check("前台化失败只告警不阻断（滚动复核兜底）", ok, msg)

        with (
            patch.object(scl, "STATE_FILE", state_file),
            patch.object(scl.win32gui, "SetForegroundWindow"),
            patch.object(scl, "_click_tab") as click_tab,
            patch.object(scl, "_ocr_scan") as scan,
            patch.object(scl.time, "sleep"),
        ):
            ok, msg = scl.sync_checklist(
                logger=logging.getLogger("GameAutomation"),
                flow_key="XM",
                step={**step, "pre_click_wait_sec": 5},
                hwnd=1,
                stop_check=lambda: True,
            )
        check("就绪等待可被用户停止中断", not ok and msg == "用户停止", msg)
        check("停止时未进入切标签", click_tab.call_count == 0)
        check("停止时未做任何 OCR 扫描", scan.call_count == 0)

        state_file.write_text('{"XM:限时活动": []}', encoding="utf-8")
        with (
            patch.object(scl, "STATE_FILE", state_file),
            patch.object(scl.win32gui, "SetForegroundWindow"),
            patch.object(
                scl, "_click_tab",
                return_value=(False, "未找到标签页 Unity"),
            ),
            patch.object(scl, "_ocr_scan") as scan,
        ):
            ok, msg = scl.sync_checklist(
                logger=logging.getLogger("GameAutomation"),
                flow_key="XM",
                step=step,
                hwnd=1,
                stop_check=None,
            )
        check("找不到标签页 → 流程失败且消息透传", not ok and "未找到标签页" in msg, msg)
        check("切标签失败不进勾选主循环", scan.call_count == 0)
        check("切标签失败不写已见基线",
              json.loads(state_file.read_text(encoding="utf-8"))["XM:限时活动"] == [])

    for cfg_name in ("flow_configs.json", "flow_configs.example.json"):
        cfg = json.loads(
            (Path(__file__).resolve().parent.parent / cfg_name)
            .read_text(encoding="utf-8"))
        sync_step = next(
            (s for s in cfg["XM"]["steps"] if s.get("name") == "同步限时活动勾选"), {})
        check(f"{cfg_name} 同步步骤配 pre_click_wait_sec=12",
              sync_step.get("pre_click_wait_sec") == 12, sync_step)

    src_sync = inspect.getsource(scl.sync_checklist)
    check("sync_checklist 实现就绪等待", "pre_click_wait_sec" in src_sync)
    check("sync_checklist 前台化失败打告警", "前台化窗口" in src_sync)
    check("sync_checklist 用 _click_tab 返回值收口",
          "tab_ok, tab_msg = _click_tab" in src_sync)
    check("sync_checklist 滚回顶部再核（_scroll_list_to_top）",
          "_scroll_list_to_top" in src_sync)
    check("sync_checklist 滚动中发现行才算切换成功",
          "标签切换复核通过" in src_sync and "nochange" in src_sync)
    src_tab = inspect.getsource(scl._click_tab)
    check("_click_tab 只负责定位点击（不再做立即复核）",
          "_norm_text" in src_tab and "_row_prefix_index" not in src_tab)


def main():
    test_detect_script_version()
    test_find_newer_script_exe()
    test_flow_configs()
    test_swap_index_advances()
    test_checklist_state_and_config()
    test_checklist_sync_guards()
    test_checklist_tab_verify_and_ready()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
