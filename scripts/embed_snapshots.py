#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 status/*.json 快照内嵌进 docs 页面（离线兜底；页面在线时会优先拉 GitHub API 最新数据）。

- status/status.json         → docs/index.html  的 <script id="snapshot-data">
- status/douyin_streak.json  → docs/douyin.html 的 <script id="snapshot-data">

由 monitor.yml 在采集状态后调用；重复运行幂等。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OPEN_TAG = '<script id="snapshot-data" type="application/json">'
CLOSE_TAG = "</script>"


def embed(page: Path, data_file: Path) -> bool:
    if not page.is_file() or not data_file.is_file():
        return False
    try:
        data = json.loads(data_file.read_text(encoding="utf-8"))
    except Exception as exc:
        print("跳过 %s：%s" % (data_file, exc))
        return False
    snap = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = page.read_text(encoding="utf-8")
    i = html.find(OPEN_TAG)
    if i < 0:
        print("跳过 %s：未找到 snapshot-data 锚点" % page)
        return False
    start = i + len(OPEN_TAG)
    j = html.find(CLOSE_TAG, start)
    if j < 0:
        print("跳过 %s：snapshot-data 未闭合" % page)
        return False
    new_html = html[:start] + snap + html[j:]
    if new_html == html:
        print("未变化：%s" % page)
        return False
    page.write_text(new_html, encoding="utf-8")
    print("已更新快照：%s（%d 字节）" % (page, len(snap)))
    return True


def main() -> int:
    changed = []
    if embed(ROOT / "docs" / "index.html", ROOT / "status" / "status.json"):
        changed.append("index")
    if embed(ROOT / "docs" / "douyin.html", ROOT / "status" / "douyin_streak.json"):
        changed.append("douyin")
    print("完成：%s" % (",".join(changed) or "无变化"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
