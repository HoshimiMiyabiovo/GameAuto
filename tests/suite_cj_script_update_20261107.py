"""XM/CJ 脚本版本管理与自动点更新回归（2026-11-07）。

背景：CJ/XM 的更新机制是脚本下载新版本 exe 到同目录（新旧并存），更新提示
会挡住登录界面导致流程「未匹配模板/OCR」连挂三天（11-02/03/06）。

断言：
  1. _detect_script_version 解析两种命名形态（【2.8.7】 / ver 2.6.41）
  2. _find_newer_script_exe 同目录按基础名找更高版本（无关 exe 不误报；
     候选必须是完整 PE——下载中途的半成品不算新版本，2026-11-15 XM 截断事故）
  3. 静态断言：换血分支的跳过/成功路径都显式 i += 1（步骤循环是手动索引制，
     裸 continue 会死循环——2026-11-07 实测刷了 77MB 日志）

（配置内容断言已按 2026-12-10 口径移除：flow_configs 属运行时可改数据。）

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




def test_retry_delete_old_script_exe():
    print("[3] 旧版本删除失败 → 流程结束后重试（2026-12-23：11-29 WinError 5 / 11-14 未走到删除）")
    import logging
    from unittest.mock import patch

    class _Capture(logging.Handler):
        def __init__(self):
            super().__init__()
            self.messages = []

        def emit(self, record):
            self.messages.append(record.getMessage())

    def _logger(cap):
        lg = logging.getLogger("GameAutomation.test_retry_delete")
        lg.setLevel(logging.INFO)
        lg.propagate = False
        lg.handlers[:] = [cap]
        return lg

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old_exe = root / "重聚脱机巅峰【2.9.1】.exe"
        new_exe = root / "重聚脱机巅峰【2.9.2】.exe"
        write_minimal_pe(old_exe)
        write_minimal_pe(new_exe)

        cap = _Capture()
        lg = _logger(cap)
        # 正常删除：返回 True 且文件消失
        ok = ffr._delete_old_script_exe(
            str(old_exe), new_exe_path=str(new_exe), logger=lg, flow_key="CJ"
        )
        check("删除成功返回 True", ok is True, ok)
        check("删除成功后旧文件不存在", not old_exe.exists())
        check("删除成功日志", any("已删除旧版本脚本" in m for m in cap.messages), cap.messages)
        # 同路径 / 文件本来就不存在：都算「已不存在」
        check("新旧同路径 → True（不删）", ffr._delete_old_script_exe(
            str(new_exe), new_exe_path=str(new_exe), logger=lg, flow_key="CJ") is True)
        check("文件本就不存在 → True", ffr._delete_old_script_exe(
            str(old_exe), new_exe_path=str(new_exe), logger=lg, flow_key="CJ") is True)

        # 删除被拒绝（WinError 5）：返回 False，文件保留
        write_minimal_pe(old_exe)
        cap.messages.clear()
        with patch.object(
            ffr.os, "remove", side_effect=PermissionError("[WinError 5] 拒绝访问")
        ):
            ok = ffr._delete_old_script_exe(
                str(old_exe), new_exe_path=str(new_exe), logger=lg, flow_key="CJ"
            )
        check("删除失败返回 False（调用方才能登记重试）", ok is False, ok)
        check("删除失败文件仍在", old_exe.exists())
        check("删除失败记 warning", any("删除旧版本脚本失败" in m for m in cap.messages), cap.messages)

        # 流程结束后重试：第 1 次删，成功即停
        cap.messages.clear()
        with patch.object(ffr.time, "sleep") as sleep:
            ffr._retry_delete_old_script_exes(
                [str(old_exe)], logger=lg, flow_key="CJ", attempts=3, interval_sec=1.0
            )
        check("结束时重试删除成功", not old_exe.exists())
        check("重试成功日志写明流程结束后重试",
              any("流程结束后重试删除旧版本脚本成功" in m for m in cap.messages), cap.messages)
        check("成功即停不多睡", sleep.call_count == 0, sleep.call_count)

        # 一直失败：不抛异常、按时重试、最后一次记「仍失败」
        write_minimal_pe(old_exe)
        cap.messages.clear()
        with patch.object(
            ffr.os, "remove", side_effect=PermissionError("[WinError 5] 拒绝访问")
        ), patch.object(ffr.time, "sleep") as sleep:
            ffr._retry_delete_old_script_exes(
                [str(old_exe)], logger=lg, flow_key="CJ", attempts=3, interval_sec=1.0
            )
        check("重试仍失败不抛异常且文件保留", old_exe.exists())
        check("重试次数 = attempts（间隔 2 次）", sleep.call_count == 2, sleep.call_count)
        check("最后一次记「仍失败」",
              sum("流程结束后重试删除旧版本脚本仍失败" in m for m in cap.messages) == 1,
              cap.messages)
        # 已不在的路径直接跳过（不再尝试删）
        cap.messages.clear()
        ffr._retry_delete_old_script_exes(
            [str(old_exe) + ".missing"], logger=lg, flow_key="CJ", attempts=2, interval_sec=0
        )
        check("不存在的路径静默跳过", not cap.messages, cap.messages)

    # 静态接线断言：换血前登记 → 删除成功才摘除 → finally 里重试
    src = inspect.getsource(ffr.run_flow)
    swap_start = src.find('"self_update_swap"')
    branch = src[swap_start:src.find("refreshed_hwnd = _refresh_flow_window", swap_start)]
    check("换血分支在启动新 exe 之前登记 pending",
          0 <= branch.find("pending_old_script_exes.append(old_exe)")
          < branch.find("_launch_maybe_elevated(logger, new_exe)"))
    check("删除成功才从 pending 摘除",
          "pending_old_script_exes.remove(old_exe)" in branch)
    finally_pos = src.rfind("finally:")
    check("finally 里调用流程结束后重试",
          finally_pos > 0 and "_retry_delete_old_script_exes(" in src[finally_pos:])


def test_swap_index_advances():
    print("[4] 静态断言：换血分支跳过/成功路径都显式 i += 1（裸 continue = 死循环）")
    src = inspect.getsource(ffr.run_flow)
    # 按动作名定位分支，不锁 `if action ==` 这种变量写法：run_flow 已把步骤字段
    # 解析成 _StepSpec（spec.action），锁写法会在无关重构时误报。
    swap_start = src.find('"self_update_swap"')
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
    test_retry_delete_old_script_exe()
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
