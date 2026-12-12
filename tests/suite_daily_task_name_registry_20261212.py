# -*- coding: utf-8 -*-
"""每日进度关键任务名注册表断言（2026-12-12）。

**为什么**：`daily_progress_tracker.KEY_PROGRESS_TASKS` / `KEY_STATUS_TASKS` 是
"完成度/是否完成"的判定锚点，匹配方式全是**字符串逐字相等**（`t.task_name != want`
直接 continue）。档案里把一个任务名写错（少一个字、写成近义词、跟解析器改名前缀），
后果是静默错判：拿不到计数就退回"任务条数比例"或 `unknown`，`cur<=0` 还会被当成
"未刷新"藏起来——2026-09-22~09-27 那六天「今日活跃 0/100」就是这么藏住的。
所以这里把"注册过的名字必须真的在生产链里出现过"变成红灯。

**判定口径（三个来源合起来算语料）**：
1. 该游戏档案文件（`games/<game>.py`，合并/判定逻辑常在这里引用任务名）；
2. 档案声明了 `daily_parser` 时，该解析器模块（`services/*_daily_parser.py`）；
3. `clients/daily_checker.py`（米游社/库街区/塔吉多便笺接口侧的任务名也在这里产出）；
4. `runtime/<档案模块名>_*.py`（无解析器的视觉流程，如白荆回廊的 baijing_daily）。

**刻意排除** `daily_progress_tracker.py` 自身：注册表里当然有这个名字，把它算进
语料等于自证。

**豁免表**（跑不动就是腐烂的开始，所以有自检）：`每日活跃` / `委托` / `每日心愿`
是历史接口名或已停用口径，保留只为兼容库里旧记录，当前没有产出方。豁免项必须
仍在对应注册表里，否则套件判红提醒删掉过期豁免。

**口径**：本套件只做 AST / 文件扫描，不 import 项目包（不依赖 PySide6、app_config、
本机路径），换机 clone 后行为一致。
"""

import ast
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC = PROJECT_ROOT / "src" / "game_auto"
TRACKER = SRC / "services" / "daily_progress_tracker.py"
GAMES_DIR = SRC / "games"
CHECKER = SRC / "clients" / "daily_checker.py"
RUNTIME_DIR = SRC / "runtime"

KEY_TABLE_NAMES = ("KEY_PROGRESS_TASKS", "KEY_STATUS_TASKS")

# 豁免：注册名保留、当前没有活着的产出方（写清理由，别加新的"待补"条目）
EXEMPT_NAMES = {
    "endfield": {"每日活跃": "终末地便笺接口的历史名，现只作 fallback（首选「日活跃」）"},
    "genshin": {"委托": "米游社便笺的历史名，现只作 fallback（首选「每日委托」）"},
    "nikki": {"每日心愿": "Pearpal 口径名，2026-10-24 起不再落库，保留仅为兼容历史记录"},
}

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def _string_constants(path):
    """模块里所有字符串字面量（lenient：只看值，不看用法；注释天然不进来）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }


def _load_key_tables():
    """从 tracker 源码里取两张注册表（不 import，避免拉起 sqlite/settings）。"""
    tree = ast.parse(TRACKER.read_text(encoding="utf-8"))
    tables = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id in KEY_TABLE_NAMES
        ):
            tables[node.target.id] = ast.literal_eval(node.value)
    return tables


def _load_profiles():
    """扫 games/*.py 取 {game_key: {file, daily_parser}}（插件式档案，新游戏自动进来）。"""
    profiles = {}
    for path in sorted(GAMES_DIR.glob("*.py")):
        if path.name.startswith("_") or path.stem in ("base", "registry"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        game_key = None
        daily_parser = None
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if getattr(node.func, "id", "") != "GameProfile":
                continue
            for kw in node.keywords:
                if kw.arg == "game_key" and isinstance(kw.value, ast.Constant):
                    game_key = kw.value.value
                elif kw.arg == "daily_parser" and isinstance(kw.value, ast.Constant):
                    daily_parser = kw.value.value
        if game_key:
            profiles[game_key] = {"file": path, "daily_parser": daily_parser}
    return profiles


def _parser_module_path(ref):
    """`game_auto.services.x:func` → src/game_auto/services/x.py（按包路径推导）。"""
    module_name = str(ref).split(":", 1)[0]
    if not module_name:
        return None
    parts = module_name.split(".")
    if parts[0] != "game_auto" or len(parts) < 3:
        return None
    return SRC.joinpath(*parts[1:]).with_suffix(".py")


def _corpus_for(profile):
    """该游戏的产出链语料：档案 + 解析器模块 + 便笺客户端 + 同名 runtime 模块。"""
    files = {profile["file"], CHECKER}
    parser_path = _parser_module_path(profile["daily_parser"]) if profile["daily_parser"] else None
    if parser_path is not None:
        files.add(parser_path)
    stem = profile["file"].stem
    files.update(RUNTIME_DIR.glob(f"{stem}_*.py"))
    return parser_path, sorted(p for p in files if p.is_file())


def test_table_shape():
    print("[1] 注册表结构：键是游戏 key，值是非空、无重复、无空串的名字元组")
    tables = _load_key_tables()
    for table_name in KEY_TABLE_NAMES:
        check(f"{table_name} 存在且非空", bool(tables.get(table_name)), sorted(tables))
        for game_key, names in (tables.get(table_name) or {}).items():
            ok = (
                isinstance(game_key, str)
                and bool(game_key)
                and isinstance(names, tuple)
                and bool(names)
                and all(isinstance(n, str) and n.strip() for n in names)
                and len(set(names)) == len(names)
            )
            check(f"{table_name}[{game_key}] 结构合法", ok, repr(names))


def test_profiles_exist():
    print("[2] 每个注册的 game_key 都要有对应的游戏档案")
    tables = _load_key_tables()
    profiles = _load_profiles()
    check("档案数量 > 0", bool(profiles), sorted(profiles))
    for table_name in KEY_TABLE_NAMES:
        for game_key in (tables.get(table_name) or {}):
            check(
                f"{table_name}[{game_key}] 有档案",
                game_key in profiles,
                f"games/ 里没有 game_key={game_key!r} 的档案（改游戏 key 时注册表要同步）",
            )


def test_parser_modules_exist():
    print("[3] 档案声明的 daily_parser 模块必须存在")
    profiles = _load_profiles()
    refs = {k: v["daily_parser"] for k, v in profiles.items() if v["daily_parser"]}
    check("至少有一个档案声明了 daily_parser", bool(refs), sorted(profiles))
    for game_key, ref in sorted(refs.items()):
        path = _parser_module_path(ref)
        check(
            f"{game_key} 的 daily_parser 可定位",
            path is not None and path.is_file(),
            f"{ref!r} → {path}",
        )


def test_registered_names_are_produced():
    print("[4] 注册的任务名必须能在该游戏的产出链里找到（逐字一致）")
    tables = _load_key_tables()
    profiles = _load_profiles()
    for table_name in KEY_TABLE_NAMES:
        for game_key, names in sorted((tables.get(table_name) or {}).items()):
            profile = profiles.get(game_key)
            if profile is None:
                continue  # [2] 已判红，这里不重复报
            parser_path, corpus = _corpus_for(profile)
            literals = set()
            for path in corpus:
                try:
                    literals |= _string_constants(path)
                except SyntaxError as exc:  # 语料文件语法坏掉属另一个问题
                    check(f"{path.name} 可解析", False, str(exc))
            searched = ", ".join(str(p.relative_to(PROJECT_ROOT)) for p in corpus)
            exempt = EXEMPT_NAMES.get(game_key, {})
            for name in names:
                if name in exempt:
                    print(f"  SKIP {table_name}[{game_key}][{name!r}] 豁免：{exempt[name]}")
                    continue
                check(
                    f"{table_name}[{game_key}][{name!r}] 有产出方",
                    name in literals,
                    f"在 {searched} 里都没有这个字符串字面量（解析器改名/拼错？）",
                )


def test_exemptions_are_alive():
    print("[5] 豁免表自检：豁免项必须仍在注册表里（否则该删）")
    tables = _load_key_tables()
    profiles = _load_profiles()
    for game_key, names in sorted(EXEMPT_NAMES.items()):
        check(f"豁免 game_key {game_key!r} 有档案", game_key in profiles, sorted(profiles))
        registered = set()
        for table_name in KEY_TABLE_NAMES:
            registered |= set((tables.get(table_name) or {}).get(game_key) or ())
        for name, reason in sorted(names.items()):
            check(
                f"豁免项 {game_key}[{name!r}] 仍在注册表",
                name in registered,
                f"已不在注册表里，删掉这条豁免（理由原本是：{reason}）",
            )


def main():
    if not TRACKER.is_file():
        print(f"FAIL 找不到 {TRACKER}")
        return 1
    test_table_shape()
    test_profiles_exist()
    test_parser_modules_exist()
    test_registered_names_are_produced()
    test_exemptions_are_alive()
    print()
    if FAILURES:
        print(f"FAIL: {len(FAILURES)} 项未通过: {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
