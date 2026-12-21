# -*- coding: utf-8 -*-
"""文档数量口径漂移闸门（2026-12-21）。

背景：`docs/` 里的数字（游戏档案数、流程数、套件数、bridge 行数）以前靠手抄，
2026-12-21 一次审计就抓到 7 处过时（221 条清单已 264、28 条流程已 32、12 个档案已 13…）。
改成「数字只有一个来源」：`docs/项目说明文档.md` §16 的统计块由
`tools/docs_stats.py` 从代码实时生成，本套件负责判红。

锁的契约：
1. 统计块标记存在，且内容与 `tools/docs_stats.py` 实时渲染**逐字一致**（不一致说明有人
   改了代码没跑 `--write`，或手工改了块）；
2. 每项统计值都是有效值（非空、非 "?"、非"待生成"占位），防止脚本自身算崩后静默通过；
3. 清单条数自洽：`ci_suites.txt` 的 include+exclude 必须等于磁盘上的 `suite_*.py` 文件数
   （多登记/漏登记都会红）；
4. 正文改口径的约定没被推翻：`docs/code-wiki/README.md`、`docs/code-wiki/08-run-test-ops.md`
   要引用 §16，而不是自己写死数字；`docs/changelog.md` 不再带"条目日期数"列；
5. 已下线的 AI 对话史工具链（`docs/conventions/09-ai-history.md`）不得被误加回来；
6. 因缘精灵分篇（`04-game-flows/nexus-anima.md`）存在且在主索引里（2026-12-21 补漏）。

跑法：python tests\\suite_docs_stats.py

说明：本套件只读仓库文件、不写任何东西，也不 import 项目运行时模块（避免拖入
PySide6 / onnxruntime），可在全新 checkout 上直接跑。

关于「文档文本断言」：`01-workflow.md` 的「测试禁锁实现写法」针对的是 `.py` 源码
文案（改措辞就红）。本套件读的是 `docs/*.md` 的结构锚点——统计块、§16 引用、
已下线工具链不留残文件、新分篇挂着索引——属于"文档结构完整性"，不是锁实现；
第 5 组的存在性断言是 2026-12-21 用户定案「AI 对话史已下线，删除相关内容」的留痕。
"""

import importlib.util
import io
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# 直跑时统一 stdout 编码（被别的进程内嵌加载时 stdout 可能没有 buffer，跳过即可）
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

DOC = PROJECT_ROOT / "docs/项目说明文档.md"
WIKI_README = PROJECT_ROOT / "docs/code-wiki/README.md"
WIKI_RUN = PROJECT_ROOT / "docs/code-wiki/08-run-test-ops.md"
CHANGELOG_INDEX = PROJECT_ROOT / "docs/changelog.md"
AI_HISTORY = PROJECT_ROOT / "docs/conventions/09-ai-history.md"
FLOW_INDEX = PROJECT_ROOT / "docs/conventions/04-game-flows.md"
NEXUS_DOC = PROJECT_ROOT / "docs/conventions/04-game-flows/nexus-anima.md"

FAILURES = []


def check(label, ok, detail=None):
    mark = "PASS" if ok else "FAIL"
    print(f"  {mark} {label}" + (f"  ← {detail}" if not ok and detail is not None else ""))
    if not ok:
        FAILURES.append(label)


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _load_stats_module():
    spec = importlib.util.spec_from_file_location("docs_stats", PROJECT_ROOT / "tools/docs_stats.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_block_matches_code(stats):
    print("[1] 统计块与代码实时统计一致")
    doc = _text(DOC)
    check("文档里有统计块标记", stats.BEGIN in doc and stats.END in doc)
    current = stats._extract(doc)
    rendered = stats.block()
    check("统计块存在且未被删空", bool(current), "找不到 docs-stats:begin/end")
    if current is not None:
        check("统计块与实时统计逐字一致", current.strip() == rendered.strip(),
              "跑 `python tools/docs_stats.py --write` 更新")
    check("§16 标题在场", "## 16. 实时统计" in doc)


def test_values_are_sane(stats):
    print("[2] 统计值有效性")
    rows = stats.collect()
    check("指标项不为空", bool(rows), rows)
    bad = [(name, value) for name, value, _ in rows
           if not value or value.strip() in ("?", "0") or "待生成" in value]
    check("没有空值/占位值", not bad, bad)
    qml = dict((name, value) for name, value, _ in rows).get("QML", "")
    check("QML 一项含文件数与 Loader 数", "个文件" in qml and "Loader" in qml, qml)
    bridge = dict((name, value) for name, value, _ in rows).get("UiBridge", "")
    check("UiBridge 一项含 Signal 数", "Signal" in bridge, bridge)


def test_ci_list_consistency(stats):
    print("[3] ci_suites.txt 与磁盘套件自洽")
    ci = stats.stat_ci_list()
    m = re.search(r"(\d+) include \+ (\d+) exclude", ci)
    check("清单格式可解析", bool(m), ci)
    if not m:
        return
    include, exclude = int(m.group(1)), int(m.group(2))
    suites = int(stats.stat_suites())
    check("include+exclude 等于 suite_*.py 文件数",
          include + exclude == suites, f"{include}+{exclude} vs {suites}")


def test_conventions_in_docs(stats):
    print("[4] 其它文档引用 §16 而不是自己写死数字")
    for path in (WIKI_README, WIKI_RUN):
        text = _text(path)
        check(f"{path.relative_to(PROJECT_ROOT).as_posix()} 引用 §16", "§16" in text)
    check("changelog 索引不再手写条目日期数", "条目日期数" not in _text(CHANGELOG_INDEX))


def test_removed_toolchain_stays_removed(stats):
    print("[5] 已下线的 AI 对话史工具链保持删除")
    check("conventions/09-ai-history.md 不存在", not AI_HISTORY.exists(), str(AI_HISTORY))
    check("services/ai_history_refresh.py 不存在",
          not (PROJECT_ROOT / "src/game_auto/services/ai_history_refresh.py").exists())
    check("tools/ai_history_rag.py 不存在",
          not (PROJECT_ROOT / "tools/ai_history_rag.py").exists())


def test_nexus_anima_doc(stats):
    print("[6] 因缘精灵分篇与索引")
    check("04-game-flows/nexus-anima.md 存在", NEXUS_DOC.exists())
    index = _text(FLOW_INDEX)
    check("主索引里有 nexus-anima.md 链接", "nexus-anima.md" in index)
    if NEXUS_DOC.exists():
        body = _text(NEXUS_DOC)
        check("分篇写到 HYP.exe 口径", "HYP.exe" in body)
        check("分篇写到 module_mode", "module_mode" in body)


def main():
    stats = _load_stats_module()
    test_block_matches_code(stats)
    test_values_are_sane(stats)
    test_ci_list_consistency(stats)
    test_conventions_in_docs(stats)
    test_removed_toolchain_stays_removed(stats)
    test_nexus_anima_doc(stats)
    print("-" * 60)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
