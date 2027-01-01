#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""云端（GitHub Actions）发布抖音火花结果：
读取 douyin_spark.py 输出的 last_result.json → 生成当天记录 → 合并进 status/douyin_streak.json
（只保留最近 3 天：今天 / 昨天 / 前天，前第三天及更早自动清理，不长期保存）
并写入 GITHUB_STEP_SUMMARY。文件由 workflow 后续 git commit 提交，不在这里调 GitHub API。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import time
from pathlib import Path

KEEP_DAYS = 3
FAIL_RESULTS = ("send_failed", "open_failed", "skipped_window", "skipped_max", "dry_send")


def _health_state(friends: list) -> str:
    """新口径：只有「我该发却没发出去 / 我今日未发」才算失败；对方没发导致断火但我发了 → 成功。"""
    for f in friends:
        res = str(f.get("result") or "")
        spark = str(f.get("spark") or "")
        if res in FAIL_RESULTS:
            return "fail"
        if f.get("me_today") is False and res not in ("sent", "sent_risk", "relight_sent"):
            return "fail"
        if spark in ("lit", "dim") and res not in ("done", "waiting_peer", "sent", "sent_risk"):
            return "fail"
    return "ok"


def build_record(date: str, res: dict) -> dict:
    """把 douyin_spark 的运行结果整理成面板用的当天记录。"""
    status = str(res.get("status") or "error")
    state = str(res.get("state") or "")
    error = str(res.get("error") or "")
    friends = []
    issues = []
    for it in res.get("friends") or []:
        if not isinstance(it, dict):
            continue
        if it.get("spark") in (None, "none"):
            continue
        rec = {
            "name": it.get("name"),
            "spark": it.get("spark"),
            "days": int(it.get("days") or 0),
            "me_today": it.get("me_today"),
            "peer_today": it.get("peer_today"),
            "result": it.get("result"),
            "action": it.get("action"),
            "detail": it.get("detail") or "",
        }
        if it.get("sent_text"):
            rec["sent_text"] = it.get("sent_text")
        rd, rn = int(it.get("relight_done") or 0), int(it.get("relight_need") or 0)
        if rn > 0:
            rec["relight_done"] = rd
            rec["relight_need"] = rn
            rec["relight_progress"] = "%d/%d" % (rd, rn)
        friends.append(rec)
        result = it.get("result")
        if result == "send_failed":
            issues.append("%s：自动发送失败（%s）" % (it.get("name"), it.get("detail") or ""))
        elif result == "open_failed":
            issues.append("%s：打开会话失败（%s）" % (it.get("name"), it.get("detail") or ""))
        elif result == "skipped_window":
            issues.append("%s：未发送（不在发送时间窗）" % it.get("name"))
        elif result == "skipped_max":
            issues.append("%s：未发送（达到单次发送上限）" % it.get("name"))

    if status == "need_login":
        state, ok = "fail", False
        summary = "登录失效：需要重新扫码登录（双击 D:/programfiles/douyin-spark/登录抖音.vbs）"
        issues = [error or "未登录"]
    elif status != "ok":
        state, ok = "fail", False
        summary = "运行失败：%s" % (error or status)
        issues = [error or "未知错误"]
    else:
        state = _health_state(friends)
        ok = state == "ok"
        summary = str(res.get("summary") or "")

    return {
        "date": date,
        "at": str(res.get("at") or time.strftime("%H:%M")),
        "ok": ok,
        "state": state or "ok",
        "status": status,
        "summary": summary,
        "counts": res.get("counts") or {},
        "friends": friends,
        "issues": issues[:20],
        "error": error[:200],
        "elapsed_s": res.get("elapsed_s"),
        "dry_run": bool(res.get("dry_run")),
        "source": "cloud",
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _keep_dates(days: dict, ref_date: str) -> list:
    """只保留最近 KEEP_DAYS 天（相对 ref_date 的今天 / 昨天 / 前天），更早的自动清理。"""
    valid = [d for d in days.keys() if isinstance(d, str)]
    try:
        ref = max([datetime.date.fromisoformat(ref_date)] +
                  [datetime.date.fromisoformat(d) for d in valid if _is_date(d)])
    except ValueError:
        ref = None
    if ref is None:
        return sorted(valid)[-KEEP_DAYS:]
    cutoff = (ref - datetime.timedelta(days=KEEP_DAYS - 1)).isoformat()
    return sorted(d for d in valid if d >= cutoff)


def _is_date(s: str) -> bool:
    try:
        datetime.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def merge_publish(out_path: Path, record: dict) -> dict:
    doc = {}
    if out_path.is_file():
        try:
            doc = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:
            doc = {}
    days = doc.get("days") if isinstance(doc.get("days"), dict) else {}
    days[record["date"]] = record
    keep = _keep_dates(days, record["date"])
    payload = {
        "version": 1,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "keep_days": KEEP_DAYS,
        "days": {d: days[d] for d in keep},
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="发布抖音火花结果到 status/douyin_streak.json")
    ap.add_argument("--result", default="runtime/douyin/last_result.json")
    ap.add_argument("--out", default="status/douyin_streak.json")
    ap.add_argument("--date", default="")
    args = ap.parse_args(argv)

    res_path = Path(args.result)
    if not res_path.is_file():
        print("未找到运行结果：%s" % res_path)
        return 1
    res = json.loads(res_path.read_text(encoding="utf-8"))
    date = args.date or str(res.get("date") or time.strftime("%Y-%m-%d"))
    rec = build_record(date, res)
    merge_publish(Path(args.out), rec)

    # 控制台 + Actions 摘要
    print("[publish] %s %s ｜ %s ｜ %s" % (date, rec["state"], rec["summary"], "；".join(rec["issues"][:3])))
    for f in rec["friends"]:
        print("  - %s：火花 %s 天 / %s / 我今日=%s 对方今日=%s / 结果=%s" % (
            f.get("name"), f.get("days"), f.get("spark"), f.get("me_today"), f.get("peer_today"), f.get("result")))
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        try:
            lines = [
                "## 🔥 抖音火花 %s（%s）" % (date, rec["state"]),
                "",
                "- 结果：%s" % rec["summary"],
                "- 状态：%s ｜ 登录：%s" % (rec["status"], "正常" if rec["status"] == "ok" else "异常"),
                "",
            ]
            if rec["friends"]:
                lines += ["| 好友 | 火花 | 天数 | 我今日 | 对方今日 | 结果 |", "|---|---|---|---|---|---|"]
                for f in rec["friends"]:
                    lines.append("| %s | %s | %s | %s | %s | %s |" % (
                        f.get("name"), f.get("spark"), f.get("days"),
                        "已发" if f.get("me_today") is True else ("未发" if f.get("me_today") is False else "?"),
                        "已发" if f.get("peer_today") is True else ("未发" if f.get("peer_today") is False else "?"),
                        f.get("result")))
            if rec["issues"]:
                lines += ["", "**需关注**"] + ["- " + x for x in rec["issues"][:10]]
            with open(summary_path, "a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
        except Exception as exc:
            print("写入 Step Summary 失败：%s" % exc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
