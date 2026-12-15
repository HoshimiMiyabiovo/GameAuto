# -*- coding: utf-8 -*-
"""游历任务标记模板的路径锚定回归（2026-12-15 建立）。

## 这套件在拦什么

12-15 11:12 实机报「模板文件不存在（assets/templates/逆水寒-游历-任务标记-蓝.png,
...-蓝2.png）」，但两张图明明在仓库里（`assets/templates/`，98c0178 入库）。根因
不是图，是**路径没锚定**：

1. `marker_template(s)` 既不在 `_normalize_flow_paths` 的字段表里，也不在
   `flow_config_schema.TEMPLATE_KEYS` 里，于是配置里的相对串原样进运行期；
2. 字段还嵌在 `NSHM_DAILY.steps[0].youli` 下面，`_normalize_flow_paths` 只扫
   顶层 `steps[]`，就算补了字段名也扫不到子步骤；
3. `_locate_marker` 拿裸相对串做 `os.path.exists()` → 按进程 CWD 解析。启动器
   `cd /d "%PROJECT_DIR%"`（仓库**上一级**），于是两张图被判不存在。

后果不是"匹配不上"，是模板通道**从 12-14 上线起一次都没成功过**（63 个日志文件
里「彩色模板命中任务标记」= 0 次，「模板文件不存在」= 9 次，DB #831/#832/#838/#839）。

## 覆盖

1. `DEFAULT_MARKER_TEMPLATES` 是绝对路径且文件真在（模块兜底不再依赖 CWD）；
2. **CWD 指到不含 assets 的空临时目录**，`_locate_marker` 仍能把模板喂给 runner
   并命中——这条是本次事故的正面复现；
3. 嵌套 `step.youli` 子步骤经 `nshm_daily._do_youli` 后被锚成绝对路径，超时预算
   仍正常落进子步骤；
4. 顶层 `step.marker_templates` 被 `_normalize_flow_paths` 锚定；
5. 校验器：`TEMPLATE_KEYS` 认这两个字段、会递归进 `youli`，图名写错报 **error**；
6. 反面闸门：模板真的不存在时 `_locate_marker` 必须如实报「模板文件不存在」，
   不许兜底放过（fail-closed，不写"没看到就算今天没有"）。

全部打桩：不读 `flow_configs.json`、不碰真实窗口 / 截图 / 鼠标键盘、不写生产库。
"""

import logging
import os
import sys
from pathlib import Path
from unittest import mock

os.environ.setdefault("GAMEAUTO_LOG_FILE_DISABLED", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from game_auto.runtime import flow_config_schema as fs  # noqa: E402
from game_auto.runtime import nshm_daily as nd  # noqa: E402
from game_auto.runtime import nshm_youli as yo  # noqa: E402
from game_auto.runtime import foreground_flow_runner as ffr  # noqa: E402

FAILURES = []
LOG = logging.getLogger("nshm_marker_cwd_test")
LOG.setLevel(logging.CRITICAL)

REL_MARKER = "assets/templates/逆水寒-游历-任务标记-蓝.png"
REL_MARKER2 = "assets/templates/逆水寒-游历-任务标记-蓝2.png"


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(f"{name} {detail}")


class _OtherCwd:
    """把进程 CWD 换成"不含 assets 的目录"，退出时还原。

    真有事故现场就复现现场：启动器 `cd /d "%PROJECT_DIR%"` 把 CWD 定在仓库
    **上一级**，那里没有 assets/，任何裸相对模板路径都必然判否。父目录被占
    （万一哪天放了 assets）就退到仓库内 `data/`——同样不含 assets、无需创建
    临时目录（本机的 tempfile 默认目录不可写，别把套件死在环境上）。
    """

    @staticmethod
    def _pick():
        parent = PROJECT_ROOT.parent
        if not (parent / "assets").exists():
            return parent
        return PROJECT_ROOT / "data"

    def __enter__(self):
        self._old = os.getcwd()
        self._dir = str(self._pick())
        os.chdir(self._dir)
        return self._dir

    def __exit__(self, *exc):
        os.chdir(self._old)
        return False


class _NoWindow:
    """窗口桩：`_rect` 返回一块假区域，模板通道桩记录收到的路径并命中一次。"""

    def __init__(self):
        self.templates = []
        self.clicked = []

    def patch(self):
        self._stack = [
            mock.patch.object(yo, "_rect", lambda hwnd: (0, 0, 1920, 1080)),
            mock.patch.object(ffr, "_locate_template_in_window", self._hit),
            mock.patch.object(yo, "_click_screen", self._remember_click),
        ]
        for p in self._stack:
            p.start()
        return self

    def _hit(self, hwnd, template_path, scales, confidences, use_color=False, local_region=None):
        self.templates.append(template_path)
        return (100, 200)

    def _remember_click(self, logger, center):
        self.clicked.append(center)

    def unpatch(self):
        for p in reversed(self._stack):
            p.stop()


def test_default_templates_absolute():
    print("[1] DEFAULT_MARKER_TEMPLATES 必须是绝对路径且文件真实存在")
    tpls = list(yo.DEFAULT_MARKER_TEMPLATES)
    check("两张默认模板", len(tpls) == 2, tpls)
    for t in tpls:
        check(f"{Path(t).name} 绝对路径", os.path.isabs(t), t)
        check(f"{Path(t).name} 文件存在", os.path.exists(t), t)
    check("不再是 assets/templates 相对串",
          not any(t.startswith("assets") for t in tpls), tpls)


def test_locate_marker_survives_foreign_cwd():
    print("[2] CWD 指到仓库上一级（没有 assets），_locate_marker 仍要把模板喂进 runner 并命中")
    h = _NoWindow().patch()
    try:
        with _OtherCwd() as cwd:
            check("这个 CWD 里确实没有 assets", not os.path.exists(os.path.join(cwd, "assets")), cwd)
            hit, detail = yo._locate_marker(LOG, 0, {}, None, None)
    finally:
        h.unpatch()
    check("命中（不是报模板缺失）", hit is not None, (hit, detail))
    check("detail 是命中的模板路径", detail in h.templates, (detail, h.templates))
    check("喂给 runner 的是绝对路径", all(os.path.isabs(t) for t in h.templates), h.templates)
    check("没有出现「模板文件不存在」", "不存在" not in str(detail), detail)


def test_nested_youli_step_anchored():
    print("[3] 嵌套 step.youli 子步骤的 marker_templates 要被锚成绝对路径")
    seen = {}

    def _fake_run(logger, hwnd, step=None, *, scales=None, confidences=None, stop_check=None):
        seen["step"] = step
        return True, "游历完成"

    board_step = {
        "name": "日课看板",
        "action": "nshm_daily",
        "youli": {
            "timeout_sec": 123,
            "marker_templates": [REL_MARKER, REL_MARKER2],
            "marker_point_fracs": [],
        },
    }
    with mock.patch.object(yo, "run_youli_daily", _fake_run):
        ok, msg = nd._do_youli(LOG, 0, board_step, None)

    check("子流程按成功返回", ok is True, msg)
    got = (seen.get("step") or {}).get("marker_templates") or []
    check("两张都还在", len(got) == 2, got)
    for t in got:
        check(f"{Path(t).name} 已锚成绝对路径", os.path.isabs(t), t)
        check(f"{Path(t).name} 锚定后文件存在", os.path.exists(t), t)
    check("子步骤超时预算照常落位", (seen.get("step") or {}).get("timeout_sec") == 123.0,
          seen.get("step"))
    check("marker_point_fracs 原样保留",
          (seen.get("step") or {}).get("marker_point_fracs") == [], seen.get("step"))


def test_top_level_step_anchored():
    print("[4] 顶层 step.marker_templates 要被 _normalize_flow_paths 锚定")
    cfg = {"steps": [{"name": "游历", "action": "nshm_youli",
                      "marker_templates": [REL_MARKER], "marker_template": REL_MARKER2}]}
    out = ffr._normalize_flow_paths(cfg)
    step = out["steps"][0]
    check("列表字段锚成绝对路径", os.path.isabs(step["marker_templates"][0]),
          step["marker_templates"])
    check("单值字段锚成绝对路径", os.path.isabs(step["marker_template"]),
          step["marker_template"])
    check("锚定后文件存在", os.path.exists(step["marker_templates"][0]),
          step["marker_templates"])
    # 绝对路径与外部路径不能被改写
    cfg2 = {"steps": [{"name": "x", "action": "nshm_youli",
                       "marker_templates": [r"D:\somewhere\else.png"]}]}
    out2 = ffr._normalize_flow_paths(cfg2)
    check("不存在的相对/外部路径原样保留",
          out2["steps"][0]["marker_templates"] == [r"D:\somewhere\else.png"],
          out2["steps"][0]["marker_templates"])


def test_validator_sees_marker_fields():
    print("[5] 校验器要认 marker 字段、递归进 youli，图名写错必须报 error")
    check("TEMPLATE_KEYS 含 marker_template", "marker_template" in fs.TEMPLATE_KEYS,
          fs.TEMPLATE_KEYS)
    check("TEMPLATE_KEYS 含 marker_templates", "marker_templates" in fs.TEMPLATE_KEYS,
          fs.TEMPLATE_KEYS)

    bad = {"steps": [{"name": "日课看板", "action": "nshm_daily",
                      "youli": {"marker_templates": ["assets/templates/根本没这张.png"]}}]}
    issues = fs.validate_flow_config(bad, "T")
    errors = [i for i in issues if i.level == fs.LEVEL_ERROR
              and "youli.marker_templates" in i.message]
    check("缺失图名报 error 且带字段路径", bool(errors), [i.message for i in issues])

    good = {"steps": [{"name": "日课看板", "action": "nshm_daily",
                       "youli": {"marker_templates": [REL_MARKER, REL_MARKER2]}}]}
    issues2 = fs.validate_flow_config(good, "T")
    check("图在时不报模板缺失",
          not any("模板文件不存在" in i.message for i in issues2),
          [i.message for i in issues2])


def test_missing_template_still_fails_closed():
    print("[6] 模板真缺失时必须如实报红，不许兜底放过")
    step = {"marker_templates": ["assets/templates/根本没这张.png"]}
    h = _NoWindow().patch()
    try:
        with _OtherCwd():
            hit, detail = yo._locate_marker(LOG, 0, step, None, None)
    finally:
        h.unpatch()
    check("没有命中", hit is None, (hit, detail))
    check("原因写明模板文件不存在", "模板文件不存在" in str(detail), detail)
    check("缺失时不会去调 runner", h.templates == [], h.templates)


def main():
    test_default_templates_absolute()
    test_locate_marker_survives_foreign_cwd()
    test_nested_youli_step_anchored()
    test_top_level_step_anchored()
    test_validator_sees_marker_fields()
    test_missing_template_still_fails_closed()
    print("-" * 60)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
