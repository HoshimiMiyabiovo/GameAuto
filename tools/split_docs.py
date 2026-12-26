#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按主题拆分 docs/ 下的超长文档（A/B/C 三部分，默认 dry-run）。

设计原则：**只搬不改语义**。正文按行原样搬移，只有标题层级按新结构降一级、
小标题（`## 现行口径` / `## 历史复盘`）和索引表是新生成的；搬运内容里指向
仓库其它位置的相对链接按新层级重定基准（`rebase_links`，坏链/外链不动）。
每部分跑完都会做「行多重集守恒」校验：源文件每一行在产物里出现的次数不变，
声明过的整行改写（链接重定）按映射放行，其余少一行就报错。
`--apply` 才落盘，默认只打印报告。
重跑保护：目标文件已存在时整部分拒绝，绝不先写索引/源文件；04 的四个新游戏
按 bullet 内容认领，不按出现顺序。

用法（在仓库根目录）：
    python tools/split_docs.py                    # dry-run，打印全部计划
    python tools/split_docs.py --parts B          # 只做 changelog 按月
    python tools/split_docs.py --parts A C        # 只做 04 拆篇 + 06/07 事故复盘迁出
    python tools/split_docs.py --apply            # 真正写文件

约定：改动后请在 docs/changelog/YYYY-MM.md 对应日期下追加一行（见 AGENTS.md）。
"""
from __future__ import annotations

import argparse
import os
import re
from collections import Counter
from pathlib import Path

# ---------------------------------------------------------------- 通用工具

H1 = 1
BUCKET_CUR = "## 现行口径"
BUCKET_HIS = "## 历史复盘"

# 判定「历史复盘」标题：带日期前缀 / 时间前缀 / 复盘类关键词
HIST_RE = re.compile(
    r"^(?:\d{4}-\d{2}-\d{2}|\d{2}:\d{2})"
    r"|事故|复盘|翻案|失败|更正|归因|实锤|实测|取证|被跳过|卡在|误杀|空等|蓝屏|没跑成|补记"
)
DATE_PREFIX = re.compile(r"^(?:\d{4}-\d{2}-\d{2}|\d{2}:\d{2})")
POINTER_MARKER = "本节的事故现场、根因与逐条复盘已移到"


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def write_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines)
    path.write_text(text.rstrip("\n") + "\n", encoding="utf-8")


def preflight_targets(part: str, paths: list[Path]) -> bool:
    """写前统一预检：任一目标已存在即整部分拒绝，绝不先写索引/源文件。"""
    existing = sorted({p for p in paths if p.exists()})
    if not existing:
        return True
    print(f"  [{part}] 预检：目标已存在（已拆分过），拒绝重跑，未写入任何文件：")
    for p in existing:
        print(f"         {p}")
    return False


def heading_level(line: str) -> int:
    m = re.match(r"^(#{1,6}) ", line)
    return len(m.group(1)) if m else 0


def heading_title(line: str) -> str:
    return line.lstrip("#").strip()


def strip_blank_tail(lines: list[str]) -> list[str]:
    out = list(lines)
    while out and not out[-1].strip():
        out.pop()
    return out


def demote(lines: list[str], by: int = 1) -> list[str]:
    """把块内所有 markdown 标题降 by 级（保持块内相对层级）。"""
    out = []
    for ln in lines:
        lvl = heading_level(ln)
        if 0 < lvl <= 6 - by:
            out.append("#" * (lvl + by) + " " + heading_title(ln))
        else:
            out.append(ln)
    return out


def renorm(lines: list[str], target: int = 3) -> list[str]:
    """把块内标题整体平移，使块首标题落在 target 级（其余保持相对层级）。"""
    if not lines or not heading_level(lines[0]):
        return list(lines)
    delta = target - heading_level(lines[0])
    out = []
    for ln in lines:
        lvl = heading_level(ln)
        if lvl and delta:
            out.append("#" * max(1, min(6, lvl + delta)) + " " + heading_title(ln))
        else:
            out.append(ln)
    return out


LINK_RE = re.compile(r"(\]\()([^)\s]+)(\))")


def rebase_links(lines: list[str], old_dir: Path, new_dir: Path,
                 rewrites: dict[str, str]) -> list[str]:
    """内容搬进更深层目录后，把正文里仓库内相对链接按新位置重定基准。

    只动搬运内容（生成的标题/指针不经过这里）；http(s)/锚点/根路径不动；
    在源位置就已失效的坏链原样保留（交给人工，不替它猜）。
    被改写的整行记入 rewrites（原行 -> 新行），供守恒校验按声明放行。
    """
    out = []
    for ln in lines:
        def _sub(m: "re.Match[str]") -> str:
            target = m.group(2)
            if target.startswith(("http://", "https://", "/", "#", "mailto:")):
                return m.group(0)
            path_part = target.split("#")[0]
            if not path_part:
                return m.group(0)
            resolved = (old_dir / path_part).resolve()
            if not resolved.exists():
                return m.group(0)
            rel = Path(os.path.relpath(resolved, new_dir)).as_posix()
            return m.group(1) + rel + target[len(path_part):] + m.group(3)
        new = LINK_RE.sub(_sub, ln)
        if new != ln:
            rewrites.setdefault(ln, new)
        out.append(new)
    return out


def build_blocks(lines: list[str], start: int, split_level: int = 3,
                 promote_dated_h4: bool = False,
                 promote_prefixes: tuple[str, ...] = ()):
    """从 start 起把区域切成「标题块」，块含其所有下级小节。"""
    heads = [i for i in range(start, len(lines)) if heading_level(lines[i])]
    if not heads:
        return []
    blocks = []
    i = 0
    while i < len(heads):
        h = heads[i]
        lvl = heading_level(lines[h])
        j = i + 1
        end = len(lines)
        while j < len(heads):
            h2 = heads[j]
            l2 = heading_level(lines[h2])
            if l2 <= split_level:          # 同级或更高级 = 下一块的开始
                end = h2
                break
            if promote_dated_h4 and l2 >= 4 and DATE_PREFIX.match(heading_title(lines[h2])):
                end = h2                  # 日期型四级小节提升为同级块
                break
            if promote_prefixes and any(heading_title(lines[h2]).startswith(p)
                                        for p in promote_prefixes):
                end = h2                  # 被显式映射的深层小节也提升为同级块
                break
            j += 1
        blocks.append((h, end, lvl, heading_title(lines[h])))
        i = j                              # 跳进块内部的小标题，避免重复计数
    return blocks


# ---------------------------------------------------------------- 校验

def _ckey(line: str) -> tuple[str, str]:
    """校验用键：标题只比标题文字（拆篇会统一降级），其余比整行。"""
    t = line.strip()
    m = re.match(r"^#{1,6}\s+(.*)$", t)
    return ("H", m.group(1)) if m else ("T", t)


def check_conserved(name: str, src_lines: list[str], out_lines: list[str],
                    generated: list[str], allow_missing: set[str] | None = None,
                    rewrites: dict[str, str] | None = None) -> bool:
    """源文件每一行在产物里出现次数不得减少（标题按文字比，忽略降级）。

    rewrites：本部分声明过的整行改写映射（如链接重定基准）。
    源行按映射后的文本参与比对；未声明的差异仍然 FAIL。
    """
    def _rw(line: str) -> str:
        return rewrites.get(line, line) if rewrites else line

    src = Counter(_ckey(_rw(line)) for line in src_lines if line.strip())
    out = Counter(_ckey(line) for line in out_lines if line.strip())
    gen = Counter(_ckey(line) for line in generated if line.strip())
    missing = src - out
    extra = out - src - gen
    dropped = Counter()
    for k in list(missing):
        if allow_missing and k[1] in allow_missing:
            dropped[k] = missing.pop(k)
    ok = not missing
    print(f"  [校验] {name}: 源{sum(src.values())}行 / 产物{sum(out.values())}行 "
          f"/ 丢失{sum(missing.values())}行 / 未解释新增{sum(extra.values())}行 -> "
          f"{'PASS' if ok else 'FAIL'}")
    if dropped:
        for k, n in dropped.items():
            print(f"        按要求删除: x{n} {k[1][:80]}")
    if missing:
        for k, n in list(missing.items())[:5]:
            print(f"        丢失: x{n} {k[1][:80]}")
    if extra:
        for k, n in list(extra.items())[:5]:
            print(f"        新增: x{n} {k[1][:80]}")
    return ok


# ---------------------------------------------------------------- B: changelog 按月

def part_b(root: Path, apply: bool) -> bool:
    src = root / "docs/changelog.md"
    lines = read_lines(src)
    if any(line.startswith("## 按月归档") for line in lines):
        print("  [B] 预检：docs/changelog.md 已是按月归档索引页，拒绝重跑")
        return False
    first_h2 = next((i for i, line in enumerate(lines) if line.startswith("## ")), None)
    first_entry = next((i for i, line in enumerate(lines) if line.startswith("- ")), len(lines))
    if first_h2 is None or first_entry > first_h2:
        print("  [B] changelog 结构不符合预期，跳过")
        return False

    preamble = lines[:first_entry]          # 标题 + 约定块
    undated = lines[first_entry:first_h2]   # 无日期标题的追加条目（原文保留）
    sections = []                           # [(month, [lines])]
    for b_start, b_end, _lvl, title in build_blocks(lines, first_h2):
        m = re.match(r"(\d{4}-\d{2})-\d{2}", title)
        if not m:
            print(f"  [B] 跳过无法归月的标题: {title[:60]}")
            continue
        sections.append((m.group(1), lines[b_start:b_end]))

    rewrites: dict[str, str] = {}
    month_dir = src.parent / "changelog"
    months: dict[str, list[str]] = {}
    for month, body in sections:
        months.setdefault(month, []).extend(
            strip_blank_tail(rebase_links(body, src.parent, month_dir, rewrites)) + [""])

    generated: list[str] = []
    outs: dict[Path, list[str]] = {}
    undated_head = "## 未标日期（原文，待补日期标题）"
    if undated and strip_blank_tail(undated):
        newest = max(months)          # 无日期条目是最新追加的，落在最新月份文件顶部
        months[newest] = ([undated_head, ""]
                          + strip_blank_tail(rebase_links(undated, src.parent, month_dir, rewrites))
                          + [""] + months[newest])
        generated.append(undated_head)
    for month, body in months.items():
        head = [
            f"# Changelog · {month}",
            "",
            "> 从 [../changelog.md](../changelog.md) 按月拆出（原文搬移，未改语义）。",
            "",
        ]
        generated += head
        outs[src.parent / "changelog" / f"{month}.md"] = head + body

    table = ["| 月份 | 文件 | 条目日期数 |", "|---|---|---|"]
    for month in sorted(months, reverse=True):
        days = len([t for m, _ in sections if m == month for t in [1]])
        table.append(f"| {month} | [{month}.md](changelog/{month}.md) | {days} |")
    note = ("> 新增条目写进对应月份文件（`changelog/YYYY-MM.md`）当天日期标题下；"
            "本页只保留目录与尚未归档的条目。")
    index = (
        preamble
        + ["", "## 按月归档", ""]
        + table
        + ["", note]
    )
    generated += table + [note, "## 按月归档"]

    if not preflight_targets("B", list(outs)):
        return False

    all_out = index + [line for body in outs.values() for line in body]
    ok = check_conserved("B/changelog", lines, all_out, generated, rewrites=rewrites)
    print(f"  [B] 生成: docs/changelog.md(索引) + "
          f"{len(outs)} 个月度文件 {sorted(p.name for p in outs)}")
    if apply and ok:
        write_lines(src, index)
        for p, body in outs.items():
            write_lines(p, body)
        print("  [B] 已写入")
    return ok


# ---------------------------------------------------------------- A: 04 按游戏拆篇

# (目标文件, 标题前缀) —— 按标题前缀匹配；"@index" 表示留在索引页
FLOW_MAP: list[tuple[str, str]] = [
    ("@index", "页面判定铁律"),
    ("zzz.md", "绝区零双链路"),
    ("zzz.md", "后勤商店采购"),
    ("zzz.md", "ZZZ 场景登记表"),
    ("monthly-shops.md", "商店兑换每月采购"),
    ("wuwa.md", "鸣潮启动器更新流程"),
    ("wuwa.md", "鸣潮启动链"),
    ("wuwa.md", "鸣潮海市兑换"),
    ("nikki.md", "无限暖暖进入主界面"),
    ("nikki.md", "奇想日历领奖"),
    ("nikki.md", "whimbox「奇迹之冠巅峰赛」"),
    ("hsr.md", "崩铁进入主界面"),
    ("genshin.md", "原神进入主界面"),
    ("genshin.md", "原神 7.2 更新日"),
    ("baijing.md", "白荆回廊日常流程改视觉版"),
    ("baijing.md", "白荆启动器「开始游戏」定位范围"),
    ("baijing.md", "白荆回廊任务列表防护"),
    ("baijing.md", "白荆回廊「拟合回归」"),
    ("yihuan.md", "异环 2026-10-29 两次失败"),
    ("yihuan.md", "为什么 OneDragon 自己的恶名狩猎"),
    ("yihuan.md", "2026-11-02 失败复盘"),
    ("yihuan.md", "2026-11-02 晚：三处"),
    ("yihuan.md", "2026-11-04 月商店严格语义"),
    ("zzz.md", "绝区零游戏内按键"),
    ("zzz.md", "绝区零 ZZZ_MONTHLY 商城入口"),
    ("zzz.md", "绝区零进入阶段的月卡弹窗"),
    ("nikki.md", "无限暖暖 · 奇想日历"),
    ("nikki.md", "22:45 归因更正"),
    ("nikki.md", "23:00 商城"),
    ("nikki.md", "23:11 实测"),
    ("nikki.md", "23:28 定案"),
    ("nikki.md", "23:50 更正"),
    ("gacha.md", "蓝色星原抽卡记录采集"),
    ("gacha.md", "OCR 读屏采集"),
    ("gacha.md", "悠悠 data.json 导入"),
    ("gacha.md", "抽卡页「歪/中」判定口径"),
    ("endfield.md", "终末地战争回响三档"),
    ("@index", "统一坐标口径"),
    ("@index", "每月任务的边界"),
]

FLOW_TITLES = {
    "zzz.md": ("绝区零（ZZZ）", "双链路、商城入口、月卡弹窗、按键"),
    "monthly-shops.md": ("跨游戏月商店清单", "信号残响 / 余烬兑换 / 星尘兑换"),
    "wuwa.md": ("鸣潮（Wuthering Waves）", "启动器更新、启动链、海市兑换"),
    "nikki.md": ("无限暖暖（Nikki）", "进入主界面、奇想日历、晶石/共鸣商店"),
    "hsr.md": ("崩坏：星穹铁道", "进入主界面（复刻三月七，默认不启用）"),
    "genshin.md": ("原神", "进入主界面（复刻 BetterGI）、更新日协议弹窗"),
    "baijing.md": ("白荆回廊", "日常视觉流程、启动器定位、任务列表防护、拟合回归"),
    "yihuan.md": ("异环（NTE）", "标题页进入、恶名狩猎、月商店/周店口径"),
    "gacha.md": ("抽卡记录采集与「歪/中」判定", "蓝原三数据源 + 跨游戏判定口径"),
    "endfield.md": ("终末地", "战争回响三档 N 天周期流程"),
}

STRAY_H1 = "# Game Auto Agent Notes"
APPENDIX_PREFIX = "**同批修了 `tests/sandbox_temp.py`"

# 来自「统一入口」节首个 bullet 块的四篇（开局各游戏现状）
EXTRA_FILES: dict[str, tuple[str, str]] = {
    "azur.md": ("蓝色星原：旅谣", "蓝色星原"),
    "petit-planet.md": ("星布谷地（Petit Planet）", "星布谷地"),
    "nshm.md": ("逆水寒手游", "逆水寒"),
    "silver-palace.md": ("白银之城（Silver Palace）", "白银之城"),
}

def _match_extra_keyword(block: list[str], keywords: list[str]) -> str | None:
    """按内容认领「统一入口」节里的游戏起始态 bullet，不按出现位置。

    强匹配看首行（`- 蓝色星原…` / `- **蓝色星原**…`）；弱匹配只看块的前两行，
    避免正文里顺带提到别的游戏时把整块错配走。同一关键词只认第一块。
    """
    if not block:
        return None
    first = block[0].lstrip()
    for kw in keywords:
        if first.startswith(f"- {kw}") or first.startswith(f"- **{kw}"):
            return kw
    for kw in keywords:
        if any(kw in line for line in block[:2]):
            return kw
    return None


def part_a(root: Path, apply: bool) -> bool:  # noqa: C901
    src = root / "docs/conventions/04-game-flows.md"
    outdir = root / "docs/conventions/04-game-flows"
    rewrites: dict[str, str] = {}
    raw = read_lines(src)
    if any("索引页：各游戏细节已按游戏拆到" in line for line in raw):
        print("  [A] 预检：04-game-flows.md 已是索引页，拒绝重跑")
        return False
    # 拆分母文件遗留的孤立 H1（`# Game Auto Agent Notes`，无正文），会让块解析吞掉全文
    lines = [line for line in raw if line != STRAY_H1]

    entry_h = next((i for i, line in enumerate(lines)
                    if line.startswith("## 统一入口")), None)
    rule_h = next((i for i, line in enumerate(lines)
                   if line.startswith("## 页面判定铁律")), None)
    if entry_h is None or rule_h is None:
        print("  [A] 04-game-flows 结构不符合预期，跳过")
        return False

    # --- 统一入口节：按 bullet 内容认领游戏起始态，不按出现顺序 ---
    bullets = [i for i in range(entry_h + 1, rule_h) if lines[i].startswith("- ")]
    head = lines[entry_h:bullets[0]] if bullets else lines[entry_h:rule_h]
    game_keywords = [kw for _name, kw in EXTRA_FILES.values()]
    game_blocks: dict[str, list[str]] = {}
    bullet_blocks: list[tuple[int, int]] = []
    assigned_starts: set[int] = set()
    for k, b in enumerate(bullets):
        end = bullets[k + 1] if k + 1 < len(bullets) else rule_h
        bullet_blocks.append((b, end))
        block = lines[b:end]
        kw = _match_extra_keyword(block, game_keywords)
        if kw is None:
            continue
        if kw in game_blocks:
            print(f"  [A] 关键词重复，后续 bullet 留在索引: {kw}")
            continue
        game_blocks[kw] = strip_blank_tail(
            rebase_links(block, src.parent, outdir, rewrites)) + [""]
        assigned_starts.add(b)
    # 未认领的 bullet 块（含各游戏起始态一句话、流程级开关）原样留在索引
    tail = [line for b, end in bullet_blocks if b not in assigned_starts
            for line in lines[b:end]]

    # --- 其余节：按标题前缀分派 ---
    rest_start = rule_h
    blocks = build_blocks(lines, rest_start, promote_dated_h4=True,
                          promote_prefixes=tuple(p for _f, p in FLOW_MAP))
    buckets: dict[str, list[list[str]]] = {k: [] for k in FLOW_TITLES}
    index_blocks: list[list[str]] = []
    appendix: list[str] = []
    last_target: str | None = None

    for b_start, b_end, b_lvl, title in blocks:
        body = [line for line in lines[b_start:b_end] if line.strip() != "> AI生成"]
        # 附录段（跨游戏工程化坑）单独摘出
        for i, ln in enumerate(body):
            if ln.startswith(APPENDIX_PREFIX):
                appendix = body[i:]
                body = body[:i]
                break
        target = None
        for f, prefix in FLOW_MAP:
            if title.startswith(prefix):
                target = f
                break
        if target is None and last_target and (b_lvl >= 4 or DATE_PREFIX.match(title)):
            target = last_target      # 无独立映射的日期型子节：继承上一节所属游戏
        if target is None:
            print(f"  [A] 未映射标题，留在索引: {title[:60]}")
            index_blocks.append(strip_blank_tail(body) + [""])
        elif target == "@index":
            index_blocks.append(strip_blank_tail(body) + [""])
        else:
            buckets[target].append(
                strip_blank_tail(rebase_links(body, src.parent, outdir, rewrites)) + [""])
            last_target = target

    # --- 生成索引页 ---
    table = ["| 游戏 / 主题 | 文件 | 内容 |", "|---|---|---|"]
    for f, (name, desc) in FLOW_TITLES.items():
        table.append(f"| {name} | [{f}](04-game-flows/{f}) | {desc} |")
    for f, (name, kw) in EXTRA_FILES.items():
        if kw in game_blocks:
            table.append(f"| {name} | [{f}](04-game-flows/{f}) | 启动链与日常流程 |")
    gen_note = [
        "> 索引页：各游戏细节已按游戏拆到 `04-game-flows/`（原文搬移，未改语义），"
        "改动相关代码前按游戏查对应分篇。", "",
        "## 目录", "",
    ]
    generated = gen_note + table + ["### 各游戏起始态现状（一句话）"]
    index_out = (
        list(lines[:entry_h])          # 原文 H1 + 说明行，原样保留
        + gen_note + table + [""]
        + strip_blank_tail(head)       # 含原「## 统一入口…」标题
        + ["", "### 各游戏起始态现状（一句话）", ""]
        + strip_blank_tail(tail)
        + [""]
        + [line for blk in index_blocks for line in blk]
    )
    if appendix:
        generated.append("## 附录：沙箱临时目录挂死坑")
        index_out += ["## 附录：沙箱临时目录挂死坑", ""] + strip_blank_tail(appendix) + [""]
    index_out += ["> AI生成"]

    # --- 生成各游戏分篇 ---
    outs: dict[Path, list[str]] = {}
    for f, blocks_ in buckets.items():
        if not blocks_:
            continue
        cur = [b for b in blocks_ if not HIST_RE.search(heading_title(b[0]))]
        his = [b for b in blocks_ if HIST_RE.search(heading_title(b[0]))]
        name = FLOW_TITLES[f][0]
        body = [
            f"# {name} — 进入 / 日常 / 月度流程", "",
            "> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出"
            "（原文搬移，未改语义；只把标题层级降了一级以便归入下面两节）。", "",
            BUCKET_CUR, "",
        ]
        body += [line for b in cur for line in renorm(strip_blank_tail(b)) + [""]]
        if not cur:
            body += ["（本篇暂无独立口径，全部内容见「历史复盘」。）", ""]
        body += [BUCKET_HIS, ""]
        body += [line for b in his for line in renorm(strip_blank_tail(b)) + [""]]
        if not his:
            body += ["（本篇暂无历史复盘，以上为全部现行口径。）", ""]
        body += ["> AI生成"]
        outs[outdir / f] = body

    # 蓝原/星布谷地/逆水寒/白银之城：来自统一入口节的首段 bullet 块
    for f, (name, kw) in EXTRA_FILES.items():
        blk = game_blocks.get(kw)
        if not blk:
            continue
        outs[outdir / f] = [
            f"# {name} — 进入 / 日常 / 月度流程", "",
            "> 从 [../04-game-flows.md](../04-game-flows.md) 按游戏拆出（原文搬移，未改语义）。", "",
            BUCKET_CUR, "",
        ] + renorm(strip_blank_tail(blk)) + ["", BUCKET_HIS, "",
                                             "（本篇暂无历史复盘，以上为全部现行口径。）", "",
                                             "> AI生成"]

    if not preflight_targets("A", list(outs)):
        return False

    all_out = index_out + [line for body in outs.values() for line in body]
    template = [BUCKET_CUR, BUCKET_HIS, "> AI生成",
                "（本篇暂无独立口径，全部内容见「历史复盘」。）",
                "（本篇暂无历史复盘，以上为全部现行口径。）"]
    template += [line for body in outs.values() for line in body
                 if line.startswith("# ") or line.startswith("> 从 [../04-game-flows.md]")]
    ok = check_conserved("A/04-game-flows", raw, all_out, generated + template,
                         allow_missing={"Game Auto Agent Notes"}, rewrites=rewrites)
    print(f"  [A] 生成: 04-game-flows.md(索引) + {len(outs)} 篇 "
          f"{sorted(p.name for p in outs)}")
    if apply and ok:
        write_lines(src, index_out)
        for p, body in outs.items():
            write_lines(p, body)
        print("  [A] 已写入")
    return ok


# ---------------------------------------------------------------- C: 06/07 事故复盘迁出

INCIDENT_RE = HIST_RE
NARRATIVE_LABELS = {
    "事故", "事故形态", "事故经过", "事故链", "现场", "现象", "表现", "根因",
    "复盘", "反例", "反面教材", "误判教训", "过程", "取证", "教训", "坑",
    "背景", "起因", "实况", "误杀",
}
VERDICT_RE = re.compile(r"^\s*-\s+\*\*([^*]+)\*\*")
BOLD_PARA_RE = re.compile(r"^\*\*([^*]{2,90})\*\*")


def _groups(body: list[str]) -> list[tuple[str | None, list[str]]]:
    """把一节切成「带标签的组」：bullet 组 / 加粗段落组 / 标题 / 无标签散文。"""
    groups: list[tuple[str | None, list[str]]] = []
    label: str | None = None
    cur: list[str] = []
    for ln in body:
        s = ln.strip()
        if ln.startswith("#"):
            if cur:
                groups.append((label, cur))
                cur, label = [], None
            groups.append(("__HEADING__", [ln]))
            continue
        m_b = VERDICT_RE.match(ln)
        m_p = BOLD_PARA_RE.match(s)
        if m_b or m_p:
            if cur:
                groups.append((label, cur))
            label = (m_b.group(1) if m_b else m_p.group(1)).rstrip("：:")
            cur = [ln]
        elif not s and not cur:
            groups.append((None, [ln]))
        else:
            cur.append(ln)
    if cur:
        groups.append((label, cur))
    return groups


def _is_narrative(label: str | None) -> bool:
    if not label or label == "__HEADING__":
        return False
    lab = label.strip()
    if DATE_PREFIX.match(lab):
        return True
    return lab.split("（")[0].strip() in NARRATIVE_LABELS


def _split_section(body: list[str]) -> tuple[list[str], list[str]]:
    """把一节拆成「留正文(判据/接线)」与「迁复盘(事故叙述)」。

    日期前缀/复盘类标签默认迁出；若迁出组里夹着「现行口径」，在那一行切开：
    前面的 build 变更/事故叙述进 incidents，现行判据留在正文。2026-12-04 的
    TRAE 日志核验整段被日期前缀判成历史，就是把现行口径一起搬走的反例。
    """
    keep: list[str] = []
    move: list[str] = []
    for label, lines in _groups(body):
        if not _is_narrative(label):
            keep.extend(lines)
            continue
        split_at = next((i for i, line in enumerate(lines) if "现行口径" in line), None)
        if split_at is None:
            move.extend(lines)
        else:
            move.extend(lines[:split_at])
            keep.extend(lines[split_at:])
    return keep, move


def part_c(root: Path, apply: bool) -> bool:
    ok_all = True
    footer = "> AI生成"
    names = ["06-robustness", "07-operations"]
    sources = {name: read_lines(root / f"docs/conventions/{name}.md")
               for name in names}
    for name, lines in sources.items():
        if any(POINTER_MARKER in line for line in lines):
            print(f"  [C] 预检：{name}.md 已含迁出指针（已拆分过），拒绝重跑")
            return False
    if not preflight_targets(
        "C", [root / f"docs/notes/incidents/{name}.md" for name in names]
    ):
        return False
    for name in names:
        src = root / f"docs/conventions/{name}.md"
        lines = sources[name]
        # 第一行是文件 H1，不能当块参与分派（H1 块会吞掉全文）
        body_start = next((i for i in range(1, len(lines)) if heading_level(lines[i])), len(lines))
        head = lines[:body_start]
        blocks = build_blocks(lines, body_start, promote_dated_h4=True)
        new_body: list[str] = []
        moved: list[list[str]] = []
        gen_lines: list[str] = []
        rewrites_c: dict[str, str] = {}
        moved_sections = 0
        for b_start, b_end, _lvl, title in blocks:
            body = [line for line in lines[b_start:b_end] if line.strip() != footer]
            keep, mv = _split_section(body)
            if sum(len(line) for line in mv) < 80:   # 复盘内容太少（不到一条完整叙述）就不折腾
                new_body += strip_blank_tail(body) + [""]
                continue
            moved_sections += 1
            moved.append([f"## {title}", ""] + strip_blank_tail(
                rebase_links(mv, src.parent,
                             root / "docs/notes/incidents", rewrites_c)) + [""])
            gen_lines.append(f"## {title}")
            pointer = (f"> 本节的事故现场、根因与逐条复盘已移到 "
                       f"[{name} 事故复盘](../notes/incidents/{name}.md)，"
                       f"此处只保留判据与接线。")
            gen_lines.append(pointer)
            if any(line.strip() for line in keep if not line.startswith("#")):
                new_body += strip_blank_tail(keep) + [pointer, ""]
            else:
                new_body += [body[0], pointer, ""]

        inc_head = [
            f"# 事故复盘与取证（从 {name}.md 迁出）", "",
            f"> 由 [../../conventions/{name}.md](../../conventions/{name}.md) 迁出"
            "（原文搬移，未改语义）。正文只保留判据与接线，现场取证/根因叙述在此。", "",
        ]
        inc_body = inc_head + [line for b in moved for line in b] + [footer]
        out_src = head + new_body + [footer]
        all_out = out_src + inc_body
        ok = check_conserved(f"C/{name}", lines, all_out, inc_head + gen_lines + [footer],
                             rewrites=rewrites_c)
        ok_all = ok_all and ok
        print(f"  [C] {name}: 迁出 {moved_sections} 节的复盘内容 -> "
              f"docs/notes/incidents/{name}.md")
        if apply and ok:
            write_lines(src, out_src)
            p = root / f"docs/notes/incidents/{name}.md"
            write_lines(p, inc_body)
            print(f"  [C] {name} 已写入")
    return ok_all


def title_anchor(title: str) -> str:
    """GitHub 风格锚点（够用即可，仅用于生成提示链接）。"""
    a = title.strip().lower()
    a = re.sub(r"[`*_\[\]()（）/、，,。:：!！?？\"'“”‘’]", "", a)
    return a.replace(" ", "-")


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description="拆分 docs 超长文档（默认 dry-run）")
    ap.add_argument("--root", default=".", help="仓库根目录，默认当前目录")
    ap.add_argument("--parts", nargs="+", default=["B", "A", "C"],
                    choices=["A", "B", "C"], help="要执行的部分")
    ap.add_argument("--apply", action="store_true", help="真正写入文件")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    print(f"仓库根: {root}")
    print(f"模式: {'APPLY（写入）' if args.apply else 'dry-run（只看报告）'}")
    ok = True
    if "B" in args.parts:
        print("\n== B: changelog 按月拆分 ==")
        ok = part_b(root, args.apply) and ok
    if "A" in args.parts:
        print("\n== A: 04-game-flows 按游戏拆篇 ==")
        ok = part_a(root, args.apply) and ok
    if "C" in args.parts:
        print("\n== C: 06/07 事故复盘迁出 ==")
        ok = part_c(root, args.apply) and ok
    print(f"\n结论: {'全部校验通过' if ok else '未全部执行（校验失败、已拆分或结构不符，见上）'}")
    if not args.apply:
        print("（dry-run：未写入任何文件；加 --apply 落盘）")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
