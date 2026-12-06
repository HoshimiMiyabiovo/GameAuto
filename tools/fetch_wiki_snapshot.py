#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wiki 养成数据快照抓取工具（game_auto）。

2026-12-05 教训固化：BWIKI api.php 连发即触发非标准 567 频控，
并进入 IP 级冷却（分钟~小时级），探测式"走一步抓一遍"必然被风控。
因此本工具只做一件事——快照优先：

  1. 一次打包抓取，串行 + 默认 60 秒间隔；
  2. 任一请求失败立即停止后续请求，绝不硬刚风控；
  3. 原始响应原样落盘 data/artifacts/wiki-snapshot-<时间戳>/，
     之后一律离线分析，不再触碰线上。

用法：
  python tools/fetch_wiki_snapshot.py                 # 全量清单
  python tools/fetch_wiki_snapshot.py --only fzwiki   # 只抓指定项
  python tools/fetch_wiki_snapshot.py --gap 120       # 冷却期刚过后加大间隔
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = "game-auto-wiki-snapshot/1.0 (personal use; contact repo owner)"

# (name, url)。新增站点时在此登记，保持一处维护。
# BWIKI 全站走 MediaWiki api.php（action=parse 可取 wikitext），
# 但单站请求间隔实测不得低于 60 秒，且严禁并发。
PAGES: list[tuple[str, str]] = [
    (
        "sr-aha",
        "https://wiki.biligame.com/sr/api.php?action=parse"
        "&page=%E6%98%9F%E7%A5%9E%E9%98%BF%E5%93%88&prop=wikitext&format=json&redirects=1",
    ),
    (
        "wxnn-part",
        "https://wiki.biligame.com/wxnn/api.php?action=parse"
        "&page=%E9%83%A8%E4%BB%B6%E9%9D%99%E9%BB%98%E4%B8%B0%E7%A2%91&prop=wikitext&format=json",
    ),
    (
        "yh-zhenhong",
        "https://wiki.biligame.com/yh/api.php?action=parse"
        "&page=%E7%9C%9F%E7%BA%A2&prop=wikitext&format=json&redirects=1",
    ),
    ("fzwiki-home", "https://fz.wiki/"),
]


def fetch(name: str, url: str, out_dir: Path) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read()
            code = resp.status
    except Exception as exc:  # 任何失败都不重试：失败即停
        print(f"FAIL {name}: {exc}")
        return False
    target = out_dir / f"{name}.txt"
    target.write_bytes(body)
    print(f"OK   {name}: HTTP {code}, {len(body)} bytes -> {target.name}")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="wiki 养成数据快照抓取（快照优先，失败即停）")
    parser.add_argument("--gap", type=float, default=60.0, help="请求间隔秒数，默认 60")
    parser.add_argument("--only", nargs="*", help="只抓指定 name（如 sr-aha fzwiki）")
    args = parser.parse_args(argv)

    wanted = set(args.only or [])
    picked = [p for p in PAGES if not wanted or p[0] in wanted]
    if not picked:
        parser.error("--only 未匹配到任何已登记页面")

    out_dir = ROOT / "data" / "artifacts" / f"wiki-snapshot-{datetime.now():%Y%m%d-%H%M%S}"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"snapshot dir: {out_dir}")

    stopped_at: str | None = None
    for i, (name, url) in enumerate(picked):
        if stopped_at is not None:
            print(f"SKIP {name}（{stopped_at} 失败后停止触站）")
            continue
        if not fetch(name, url, out_dir):
            stopped_at = name
        elif i < len(picked) - 1:
            time.sleep(args.gap)

    if stopped_at is not None:
        print(f"\n注意：{stopped_at} 失败，快照不完整；大概率是风控冷却期，"
              f"等待几小时后重跑本工具即可补齐。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
