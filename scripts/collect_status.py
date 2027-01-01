#!/usr/bin/env python3
"""汇总各平台签到状态，生成数据面板使用的 status.json。

只读取 GitHub Actions 的运行记录与日志摘要，不输出任何凭据内容；
凭据健康度只使用 Secrets 的「更新时间」做天数推算。
"""
from __future__ import annotations

import argparse
import datetime
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
import zipfile

API = "https://api.github.com"
BJ = datetime.timezone(datetime.timedelta(hours=8))
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\s?")

PLATFORMS = [
    {
        "id": "workbuddy",
        "name": "WorkBuddy",
        "emoji": "\u26a1",
        "subtitle": "积分签到 + 小小熊成长中心",
        "workflow_file": "checkin.yml",
        "schedule_text": "每天 5 轮：00:15 / 08:15 / 12:15 / 16:15 / 20:15（北京时间）",
        "schedule_points": [(0, 15), (8, 15), (12, 15), (16, 15), (20, 15)],
        "credential_name": "WB_REFRESH_TOKEN",
        "credential_ttl": 60,
        "credential_note": "WorkBuddy 长效令牌（约 60 天有效）。重新登录后在本机重跑 scripts/sync_token_to_github.py 即可续期。",
    },
    {
        "id": "netease",
        "name": "网易云音乐",
        "emoji": "\U0001f3b5",
        "subtitle": "黑胶乐签 · 成长任务 · 云贝签到 · 云贝任务",
        "workflow_file": "checkinhub.yml",
        "schedule_text": "每天 12:00（北京时间）",
        "schedule_points": [(12, 0)],
        "credential_name": "NETEASE_ACCOUNTS",
        "credential_ttl": 30,
        "credential_note": "网易云 MUSIC_U Cookie。失效后重新登录网页版复制整行 Cookie，写入 Secret 即可。",
    },
    {
        "id": "bilibili",
        "name": "B站",
        "emoji": "\U0001f4fa",
        "subtitle": "每日经验 · 观看/分享 · 银瓜子换硬币",
        "workflow_file": "checkinhub.yml",
        "schedule_text": "每天 12:00（北京时间）",
        "schedule_points": [(12, 0)],
        "credential_name": "BILIBILI_ACCOUNTS",
        "credential_ttl": 30,
        "credential_note": "B站 SESSDATA Cookie。失效后重新登录复制整行 Cookie，写入 Secret 即可。",
    },
    {
        "id": "doubao",
        "name": "豆包",
        "emoji": "\U0001f4ac",
        "subtitle": "每日签到领额度（本机定时）",
        "workflow_file": "doubaowork.yml",
        "schedule_text": "每天 09:30 + 登录补跑（本机计划任务 DoubaoDailyCheckin）",
        "schedule_points": [(9, 30)],
        "credential_name": "D:/programfiles/doubao-checkin/cookie.txt",
        "credential_ttl": 30,
        "credential_note": "豆包网页 Cookie（本机文件 cookie.txt，含 sessionid/sessionid_ss）。过期后浏览器重新登录 doubao.com 复制整行覆盖。",
    },
]


def load_vip_state() -> dict:
    """读取网易云黑胶红心任务闭环状态（status/vip_task.json，由 checkinhub 工作流自动提交）。"""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "status", "vip_task.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def vip_task_report(vip_state: dict, run_url: str | None) -> tuple[list, list, list]:
    """把红心任务闭环状态转成面板用的指标 / 检查项 / 告警。"""
    metrics: list = []
    checks: list = []
    alerts: list = []
    if not vip_state:
        return metrics, checks, alerts
    lc = vip_state.get("last_check") if isinstance(vip_state.get("last_check"), dict) else {}
    today = vip_state.get("today") if isinstance(vip_state.get("today"), dict) else None
    watch = vip_state.get("watch") if isinstance(vip_state.get("watch"), dict) else None
    history = vip_state.get("history") if isinstance(vip_state.get("history"), list) else []
    notes = []
    for entry in reversed(history):
        if isinstance(entry, dict) and entry.get("notes"):
            notes = entry["notes"]
            break
    if lc.get("growth") is not None:
        metrics.append({"label": "黑胶成长值", "value": "%s" % lc["growth"], "unit": "", "tone": "primary"})
    if lc.get("today_score") is not None:
        metrics.append({"label": "今日成长值", "value": "+%s" % lc["today_score"], "unit": "", "tone": "good"})

    red_state, red_detail = "info", "今日暂无记录"
    if isinstance(today, dict) and today.get("date"):
        n = len(today.get("ids") or [])
        if today.get("claimed"):
            red_state = "ok"
            cc = len(today.get("canceled") or [])
            red_detail = "%s：红心 %d 首 → 领取 +3 → 已取消临时红心 %d 首%s" % (
                today.get("date"), n, cc,
                "（%s 复核是否扣回）" % watch.get("check_on") if watch else "")
        else:
            red_detail = "%s：已红心 %d 首，等待进度 3/3 与领取核验" % (today.get("date"), n)
            if watch:
                red_detail = "已取消临时红心，%s 复核是否扣回" % watch.get("check_on")
    warn_keys = ("尚未到账", "未核验到", "被扣回 -", "保留红心，稍后重试", "红心失败", "没有可用的新歌")
    ok_keys = ("已核验到账", "已领取并核验", "未被扣回", "已取消临时红心", "已红心")
    warn_note = next((n for n in reversed(notes) if any(k in str(n) for k in warn_keys)), None)
    ok_note = next((n for n in reversed(notes) if any(k in str(n) for k in ok_keys)), None)
    if warn_note:
        red_state, red_detail = "warn", str(warn_note)
    elif ok_note and red_state != "ok":
        red_state, red_detail = "ok", str(ok_note)
    elif ok_note and red_state == "ok" and not (isinstance(today, dict) and today.get("claimed")):
        red_detail = str(ok_note)
    checks.append({"label": "红心任务", "state": red_state, "detail": red_detail})
    cancel_on = vip_state.get("cancel_enabled", True)
    checks.append({
        "label": "红心策略", "state": "ok" if cancel_on else "warn",
        "detail": "红心 3 首 → 服务端进度 3/3 → 一键领取并核验 +3 到账 → 取消临时红心（次日复核不扣回；历史用过的歌不复用）"
        if cancel_on else "已停止自动取消：复核发现扣回时保留红心",
    })
    for note in notes:
        if any(k in str(note) for k in ("尚未到账", "未核验到")):
            alerts.append({
                "level": "warn", "title": "红心任务 +3 成长值尚未核验到账",
                "detail": str(note),
                "fix": "每天 12:00 会自动重试：探针实测需进度 3/3 后再调一次一键领取才会记入成长值；若下个整点仍未到账，请到网易云 App 会员中心确认该任务状态。",
                "run_url": run_url,
            })
        if "被扣回 -" in str(note) and "已停止" in str(note):
            alerts.append({
                "level": "warn", "title": "取消红心后成长值被扣回",
                "detail": str(note),
                "fix": "已自动恢复红心并停用取消策略；之后会保留红心，不再自动取消。",
                "run_url": run_url,
            })
    return metrics, checks, alerts


def now_bj() -> datetime.datetime:
    return datetime.datetime.now(BJ)


def iso_bj(dt: datetime.datetime) -> str:
    return dt.astimezone(BJ).strftime("%Y-%m-%d %H:%M:%S")


def parse_iso(s: str) -> datetime.datetime:
    return datetime.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)


def api(token: str, path: str, raw: bool = False, accept: str = "application/vnd.github+json"):
    req = urllib.request.Request(
        API + path,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": accept,
            "User-Agent": "checkin-monitor",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            body = resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError("HTTP %s %s" % (exc.code, path.split("?")[0])) from exc
    return body if raw else json.loads(body)


def next_run(points, now: datetime.datetime) -> str:
    best = None
    for h, m in points:
        for day in (0, 1):
            cand = (now + datetime.timedelta(days=day)).replace(
                hour=h, minute=m, second=0, microsecond=0
            )
            if cand > now:
                if best is None or cand < best:
                    best = cand
                break
    return iso_bj(best) if best else ""


def strip_ts(text: str) -> str:
    return "\n".join(TS_RE.sub("", line) for line in text.splitlines())


def download_log_text(token: str, repo: str, run_id: int) -> str:
    blob = api(token, "/repos/%s/actions/runs/%s/logs" % (repo, run_id), raw=True)
    zf = zipfile.ZipFile(io.BytesIO(blob))
    parts = []
    for name in sorted(zf.namelist()):
        if name.endswith("/system.txt") or name == "system.txt":
            continue
        parts.append(zf.read(name).decode("utf-8", "replace"))
    return strip_ts("\n".join(parts))


# ---------------------------------------------------------------------------
# 日志解析
# ---------------------------------------------------------------------------

def parse_workbuddy(log: str) -> dict:
    def last(pat, cast=str, default=None, flags=0):
        found = re.findall(pat, log, flags)
        return cast(found[-1]) if found else default

    pending = re.findall(r'"title":\s*"([^"]+)",\s*"reward_credit":\s*(\d+)', log)
    return {
        "check_only": "CHECK_ONLY_OK" in log,
        "ok": last(r'"ok":\s*(true|false)') == "true",
        "result": last(r'"result":\s*"([A-Z_]+)"'),
        "credits_gained": last(r'"credits_gained":\s*(-?\d+)', int),
        "remaining_credits": last(r'"remaining_credits":\s*(-?\d+)', int),
        "total_credits": last(r'"total_credits":\s*(-?\d+)', int),
        "streak_days": last(r'"streak_days":\s*(-?\d+)', int),
        "needs_attention": last(r'"needs_attention":\s*(true|false)') == "true",
        "report": last(r'"report":\s*"((?:[^"\\]|\\.)*)"'),
        "pending": [{"title": t, "reward": int(r)} for t, r in pending],
    }


def parse_hub(log: str) -> dict:
    out = {
        "bilibili": {"success": 0, "fail": 0, "skipped": False, "items": []},
        "netease": {"success": 0, "fail": 0, "skipped": False, "items": []},
        "mid": None,
        "vip": None,
        "nick": None,
        "yunbei_lottery": 0,
        "lottery_day": None,
        "reserve_tomorrow": 0,
        "yunbei_today": 0,
        "account_failed": False,
    }
    section = None
    for raw_line in log.splitlines():
        line = raw_line.strip()
        m = re.match(
            r"^(bilibili|netease|tieba|workbuddy)\s+(跳过|成功\s*(\d+)\s*/\s*失败\s*(\d+))$",
            line,
        )
        if m:
            section = m.group(1)
            if section in out and isinstance(out[section], dict):
                if "跳过" in line:
                    out[section]["skipped"] = True
                else:
                    out[section]["success"] = int(m.group(3))
                    out[section]["fail"] = int(m.group(4))
            continue
        if line.startswith("- 账号") and section in ("bilibili", "netease"):
            out[section]["items"].append(line[2:])
    m = re.search(r"登录成功\s+mid=(\d+)\s+大会员=(是|否)", log)
    if m:
        out["mid"], out["vip"] = m.group(1), m.group(2)
    m = re.search(r"昵称：(\S+)", log)
    if m:
        out["nick"] = m.group(1)
    m = re.search(r"连签抽奖：到账 \+(\d+) 云贝", log)
    if m:
        out["yunbei_lottery"] = int(m.group(1))
    m = re.search(r"连签抽奖：\+\d+ 云贝（第 (\d+) 天档）", log)
    if m:
        out["lottery_day"] = int(m.group(1))
    m = re.search(r"预约领云贝：已预约（明日 \+(\d+)）", log)
    if m:
        out["reserve_tomorrow"] = int(m.group(1))
    m = re.search(r"云贝流水：今日 \+(\d+) 云贝", log)
    if m:
        out["yunbei_today"] = int(m.group(1))
    if re.search(r"(Cookie (已)?失效|登录失败|未登录|invalid cookie|账号异常)", log, re.I):
        out["account_failed"] = True
    return out


# ---------------------------------------------------------------------------
# 平台状态组装
# ---------------------------------------------------------------------------

def cred_state(updated_at: str | None, ttl_days: int | None, note: str, name: str, now: datetime.datetime) -> dict:
    cred = {"label": name, "updated_at": updated_at, "ttl_days": ttl_days, "note": note}
    if updated_at and ttl_days:
        try:
            age = (now - parse_iso(updated_at)).total_seconds() / 86400.0
            remain = ttl_days - age
            cred["age_days"] = round(age, 1)
            cred["remain_days"] = round(remain, 1)
            cred["percent_used"] = max(0, min(100, round(age / ttl_days * 100)))
        except Exception:
            pass
    return cred


def build_alerts(platform_id: str, name: str, status: str, last_run: dict, cred: dict,
                 extra: list, now: datetime.datetime) -> list:
    alerts = list(extra)
    if last_run:
        concl = last_run.get("conclusion")
        if concl == "failure":
            alerts.append({
                "level": "danger",
                "title": "%s 最近一次运行失败" % name,
                "detail": "运行 #%s 执行结果为 failure，通常是 Cookie/令牌失效、接口改版或脚本报错。" % last_run["id"],
                "fix": "点开运行日志查看报错行，把日志发给 WorkBuddy，我会定位原因并给你修复步骤。",
                "run_url": last_run.get("url"),
            })
        elif concl not in ("success", None):
            alerts.append({
                "level": "warn",
                "title": "%s 最近一次运行未完成（%s）" % (name, concl),
                "detail": "可能是被取消或被跳过，也可能是 GitHub 调度延迟。",
                "fix": "在 GitHub Actions 页面手动重新触发一次确认。",
                "run_url": last_run.get("url"),
            })
    if last_run and last_run.get("conclusion") == "success" and now - last_run["_created"] > datetime.timedelta(hours=26):
        hours = int((now - last_run["_created"]).total_seconds() // 3600)
        alerts.append({
            "level": "warn",
            "title": "%s 已 %d 小时没有成功运行记录" % (name, hours),
            "detail": "定时任务可能被 GitHub 暂停（仓库 60 天无提交会自动暂停）或调度被跳过。",
            "fix": "打开 Actions 页面确认工作流状态；若是 paused 请启用，或让 WorkBuddy 帮你触发一次。",
            "run_url": last_run.get("url"),
        })
    remain = cred.get("remain_days")
    if remain is not None:
        if remain <= 0:
            alerts.append({
                "level": "danger",
                "title": "%s 凭据已超过建议有效期" % name,
                "detail": "%s 上次更新于 %s，距今 %.0f 天（建议 %s 天内续期）。" % (
                    cred.get("label"), (cred.get("updated_at") or "")[:10], cred.get("age_days") or 0,
                    cred.get("ttl_days")),
                "fix": cred.get("note", ""),
            })
        elif remain <= 7:
            alerts.append({
                "level": "warn",
                "title": "%s 凭据即将到期（剩余约 %.0f 天）" % (name, remain),
                "detail": "%s 上次更新于 %s。" % (cred.get("label"), (cred.get("updated_at") or "")[:10]),
                "fix": cred.get("note", ""),
            })
    return alerts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="rongbin153/workbuddy-checkin-public")
    ap.add_argument("--token", default=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "")
    ap.add_argument("--out", default="status/status.json")
    args = ap.parse_args()
    if not args.token:
        print("missing token", file=sys.stderr)
        return 2
    repo, token = args.repo, args.token
    now = now_bj()

    # 1) 读取已有 status.json（用于在拿不到 Secrets 更新时间时沿用旧值）
    old_creds = {}
    try:
        raw = api(token, "/repos/%s/contents/status/status.json" % repo)
        old = json.loads(base64_bytes(raw["content"]))
        for p in old.get("platforms", []):
            old_creds[p["id"]] = p.get("credential", {})
    except Exception:
        old = {}

    # 2) Secrets 更新时间（GITHUB_TOKEN 可能无权限，失败则回退旧值）
    secret_updated = {}
    try:
        sec = api(token, "/repos/%s/actions/secrets" % repo)
        secret_updated = {s["name"]: s["updated_at"] for s in sec.get("secrets", [])}
    except Exception:
        for pid, c in old_creds.items():
            if c.get("label"):
                secret_updated.setdefault(c["label"], c.get("updated_at"))

    def cred_for(meta):
        name = meta["credential_name"]
        up = secret_updated.get(name) or old_creds.get(meta["id"], {}).get("updated_at")
        return cred_state(up, meta["credential_ttl"], meta["credential_note"], name, now)

    # 3) 每个工作流的最近运行
    runs_by_wf = {}
    wf_meta = {}
    for wf_file in ("checkin.yml", "checkinhub.yml", "doubaowork.yml"):
        try:
            data = api(token, "/repos/%s/actions/workflows/%s/runs?per_page=12" % (repo, wf_file))
            runs_by_wf[wf_file] = data.get("workflow_runs", [])
            wfs = api(token, "/repos/%s/actions/workflows/%s" % (repo, wf_file))
            wf_meta[wf_file] = {"name": wfs.get("name"), "url": wfs.get("html_url"), "state": wfs.get("state")}
        except Exception as exc:
            runs_by_wf[wf_file] = []
            wf_meta[wf_file] = {"error": str(exc)}

    def run_summary(r):
        created = parse_iso(r["created_at"])
        started = parse_iso(r.get("run_started_at") or r["created_at"])
        updated = parse_iso(r["updated_at"])
        dur = int((updated - started).total_seconds())
        event = "手动触发" if r["event"] == "workflow_dispatch" else ("定时触发" if r["event"] == "schedule" else r["event"])
        return {
            "id": r["id"],
            "event": r["event"],
            "event_text": event,
            "title": r.get("display_title") or r.get("name"),
            "status": r["status"],
            "conclusion": r["conclusion"],
            "created_at": iso_bj(created),
            "created_at_iso": created.astimezone(BJ).isoformat(),
            "duration_s": dur,
            "url": r["html_url"],
            "_created": created,
        }

    def pick_metric_run(runs, is_valid=None):
        """返回 (最近一次运行, 最近一次有效运行)。"""
        if not runs:
            return None, None
        latest = run_summary(runs[0])
        for r in runs:
            if r["conclusion"] == "success" and (is_valid is None or is_valid(r)):
                return latest, run_summary(r)
        return latest, None

    def history(runs, limit=8):
        return [{
            "id": r["id"], "conclusion": r["conclusion"], "status": r["status"],
            "created_at": iso_bj(parse_iso(r["created_at"])), "event": r["event"], "url": r["html_url"],
        } for r in runs[:limit]]

    platforms = []
    all_alerts = []

    # ---------------- WorkBuddy ----------------
    meta_wb = PLATFORMS[0]
    wb_runs = runs_by_wf.get("checkin.yml", [])
    wb_latest, wb_metric_run = pick_metric_run(
        wb_runs, lambda r: not (r.get("inputs") or {}).get("check_only") in (True, "true"))
    wb_log = download_log_text(token, repo, wb_metric_run["id"]) if wb_metric_run else ""
    wb = parse_workbuddy(wb_log) if wb_log else {}
    wb_cred = cred_for(meta_wb)

    wb_metrics = []
    if wb:
        if wb.get("remaining_credits") is not None:
            wb_metrics.append({"label": "可用积分余额", "value": str(wb["remaining_credits"]), "unit": "积分", "tone": "primary"})
        if wb.get("credits_gained") is not None:
            wb_metrics.append({"label": "本次获得", "value": "+%d" % wb["credits_gained"], "unit": "积分", "tone": "good"})
        if wb.get("streak_days") is not None:
            wb_metrics.append({"label": "连续签到", "value": str(wb["streak_days"]), "unit": "天", "tone": "normal"})
        if wb.get("total_credits") is not None:
            wb_metrics.append({"label": "累计签到积分", "value": str(wb["total_credits"]), "unit": "积分", "tone": "normal"})
    if not wb_metrics:
        wb_metrics.append({"label": "指标", "value": "—", "unit": "", "tone": "muted"})

    wb_checks = []
    if wb:
        result_text = {"ALREADY": "今日已签到（幂等跳过）", "AUTO": "自动签到成功", "SKIP": "跳过"}.get(wb.get("result") or "", wb.get("result") or "未知")
        wb_checks.append({"label": "每日签到", "state": "ok" if wb.get("ok") else "warn", "detail": result_text})
        if wb.get("report"):
            report = wb["report"].replace(
                "：prerequisite not met: first_buddy (no buddy instance found)",
                "：需先领养 Buddy 后才能完成",
            )
            wb_checks.append({"label": "成长中心", "state": "ok", "detail": report[:170]})
        if wb.get("pending"):
            wb_checks.append({"label": "待完成活动", "state": "info", "detail": "有 %d 项需要真人操作（不影响自动签到）" % len(wb["pending"])})
    wb_todos = [{"title": t["title"], "reward": "+%d 积分" % t["reward"]} for t in (wb.get("pending") or [])]

    wb_status = "ok"
    wb_extra = []
    if wb_latest and wb_latest["conclusion"] == "failure":
        wb_status = "down"
    elif wb.get("needs_attention"):
        wb_status = "warn"
        wb_extra.append({
            "level": "warn", "title": "WorkBuddy 有需要关注的事项",
            "detail": "脚本标记了 needs_attention，可能有任务无法自动完成。",
            "fix": "点开最近一次运行日志查看 report 字段，把内容发给 WorkBuddy。",
            "run_url": wb_latest.get("url") if wb_latest else None,
        })
    wb_alerts = build_alerts("workbuddy", "WorkBuddy", wb_status, wb_latest, wb_cred, wb_extra, now)
    wb_status = "down" if any(a["level"] == "danger" for a in wb_alerts) else ("warn" if any(a["level"] == "warn" for a in wb_alerts) else "ok")

    platforms.append({
        "id": "workbuddy", "name": meta_wb["name"], "emoji": meta_wb["emoji"], "subtitle": meta_wb["subtitle"],
        "status": wb_status,
        "status_text": {"ok": "运行正常", "warn": "需要关注", "down": "运行失败", "paused": "已搁置"}.get(wb_status, wb_status),
        "workflow": {"file": "checkin.yml", "name": (wf_meta.get("checkin.yml") or {}).get("name"), "url": (wf_meta.get("checkin.yml") or {}).get("url")},
        "schedule_text": meta_wb["schedule_text"], "next_run_at": next_run(meta_wb["schedule_points"], now),
        "last_run": wb_latest or None, "metric_run_id": wb_metric_run["id"] if wb_metric_run else None,
        "metrics": wb_metrics, "checks": wb_checks, "todos": wb_todos,
        "credential": wb_cred, "history": history(wb_runs), "alerts": wb_alerts,
        "run_note": "运行模式：真实签到 + 小小熊成长中心（幂等，已签到不会重复领）。",
    })
    all_alerts += [dict(a, platform="WorkBuddy") for a in wb_alerts]

    # ---------------- CheckinHub（网易云 / B站） ----------------
    hub_runs = runs_by_wf.get("checkinhub.yml", [])
    hub_latest, hub_metric_run = pick_metric_run(hub_runs)
    hub_log = download_log_text(token, repo, hub_metric_run["id"]) if hub_metric_run else ""
    hub = parse_hub(hub_log) if hub_log else {}
    hub_hist = history(hub_runs)

    def hub_status_for(kind: str) -> tuple[str, list]:
        extra = []
        st = "ok"
        if hub_latest and hub_latest["conclusion"] == "failure":
            st = "down"
        seg = hub.get(kind) or {}
        if seg.get("fail", 0) > 0:
            st = "warn" if st == "ok" else st
            extra.append({
                "level": "warn", "title": "%s 有 %d 项任务失败" % ("B站" if kind == "bilibili" else "网易云音乐", seg["fail"]),
                "detail": "最近一次成功运行中该平台有任务返回失败，可能是个别接口变动或登录态异常。",
                "fix": "点开运行日志查看失败项；如果是 Cookie 失效，重新登录复制 Cookie 写入对应 Secret。",
                "run_url": hub_latest.get("url") if hub_latest else None,
            })
        if hub.get("account_failed"):
            st = "down"
            extra.append({
                "level": "danger", "title": "%s 登录态可能已失效" % ("B站" if kind == "bilibili" else "网易云音乐"),
                "detail": "日志中出现登录失败/ Cookie 失效特征。",
                "fix": "重新登录网页版复制整行 Cookie，把新值保存到 .creds 并让 WorkBuddy 更新 Secret（或直接在 GitHub 仓库改 Secret）。",
                "run_url": hub_latest.get("url") if hub_latest else None,
            })
        return st, extra

    netease_st, netease_extra = hub_status_for("netease")
    bili_st, bili_extra = hub_status_for("bilibili")
    ne_cred = cred_for(PLATFORMS[1])
    bl_cred = cred_for(PLATFORMS[2])

    ne_seg = hub.get("netease") or {}
    vip_metrics, vip_checks, vip_alerts = vip_task_report(
        load_vip_state(), hub_latest.get("url") if hub_latest else None)
    ne_metrics = vip_metrics + [
        {"label": "今日云贝收益", "value": "+%d" % (hub.get("yunbei_lottery", 0) + hub.get("yunbei_today", 0)), "unit": "云贝", "tone": "good"},
        {"label": "连签抽奖", "value": ("+%d" % hub.get("yunbei_lottery", 0)) if hub.get("yunbei_lottery") else "—", "unit": "云贝", "tone": "primary"},
        {"label": "今日成功", "value": "%d" % ne_seg.get("success", 0), "unit": "项", "tone": "normal"},
        {"label": "失败", "value": "%d" % ne_seg.get("fail", 0), "unit": "项", "tone": "normal"},
    ]
    ne_checks = list(vip_checks)
    checks_map = {"黑胶乐签": "黑胶乐签", "云贝签到": "云贝签到", "云贝任务": "云贝任务", "会员任务奖励": "会员任务奖励"}
    seen_checks = set()
    for it in ne_seg.get("items", []):
        label = it.split("：", 1)[1].split("：", 1)[0] if "：" in it else it
        if "云贝流水" in it or label in ("红心VIP单曲", "成长值") or label.startswith("浏览任务["):
            continue
        detail = it.split("：", 1)[1] if "：" in it else it
        if (label, detail) in seen_checks:
            continue
        seen_checks.add((label, detail))
        if any(k in it for k in ("失败", "未成功", "没有可用")):
            state = "warn"
        elif "未完成" in it:
            state = "info"
        elif any(k in it for k in ("成功", "已领过", "抽奖", "已领取", "已上报", "已完成", "已触发")):
            state = "ok"
        else:
            state = "info"
        ne_checks.append({"label": label, "state": state, "detail": detail})
    if hub.get("nick"):
        ne_checks.insert(0, {"label": "账号", "state": "ok", "detail": "昵称：%s" % hub["nick"]})
    ne_checks.append({"label": "已关闭项", "state": "muted", "detail": "听歌打卡 / 免费听 / 小众听歌（按你的要求不执行）"})

    ne_alerts = build_alerts("netease", "网易云音乐", netease_st, hub_latest, ne_cred, netease_extra, now) + vip_alerts
    netease_st = "down" if any(a["level"] == "danger" for a in ne_alerts) else ("warn" if any(a["level"] == "warn" for a in ne_alerts) else "ok")

    platforms.append({
        "id": "netease", "name": "网易云音乐", "emoji": "\U0001f3b5", "subtitle": "黑胶乐签 · 云贝签到 · 云贝任务",
        "status": netease_st,
        "status_text": {"ok": "运行正常", "warn": "需要关注", "down": "运行失败", "paused": "已搁置"}.get(netease_st, netease_st),
        "workflow": {"file": "checkinhub.yml", "name": (wf_meta.get("checkinhub.yml") or {}).get("name"), "url": (wf_meta.get("checkinhub.yml") or {}).get("url")},
        "schedule_text": PLATFORMS[1]["schedule_text"], "next_run_at": next_run(PLATFORMS[1]["schedule_points"], now),
        "last_run": hub_latest or None, "metric_run_id": hub_metric_run["id"] if hub_metric_run else None,
        "metrics": ne_metrics, "checks": ne_checks, "todos": [], "credential": ne_cred,
        "history": hub_hist, "alerts": ne_alerts,
        "run_note": "精简模式：只做乐签/云贝签到/云贝任务，听歌打卡与免费听已关闭。",
    })
    all_alerts += [dict(a, platform="网易云音乐") for a in ne_alerts]

    bl_seg = hub.get("bilibili") or {}
    exp_gain = 0
    for it in bl_seg.get("items", []):
        m = re.search(r"\+(\d+)\s*经验", it)
        if m:
            exp_gain += int(m.group(1))
    bl_metrics = [
        {"label": "今日经验", "value": "+%d" % exp_gain, "unit": "经验", "tone": "good"},
        {"label": "今日成功", "value": "%d" % bl_seg.get("success", 0), "unit": "项", "tone": "normal"},
        {"label": "失败", "value": "%d" % bl_seg.get("fail", 0), "unit": "项", "tone": "normal"},
        {"label": "大会员", "value": hub.get("vip") or "—", "unit": "", "tone": "normal"},
    ]
    bl_checks = []
    if hub.get("mid"):
        bl_checks.append({"label": "账号", "state": "ok", "detail": "登录成功 mid=%s（大会员=%s）" % (hub["mid"], hub.get("vip") or "否")})
    for it in bl_seg.get("items", []):
        label = it.split("：", 1)[1].split("：", 1)[0] if "：" in it else it
        state = "ok" if "成功" in it else "info"
        bl_checks.append({"label": label, "state": state, "detail": it.split("：", 1)[1] if "：" in it else it})
    bl_checks.append({"label": "已关闭项", "state": "muted", "detail": "投币 / 粉丝牌点亮（按你的要求不执行）"})

    bl_alerts = build_alerts("bilibili", "B站", bili_st, hub_latest, bl_cred, bili_extra, now)
    bili_st = "down" if any(a["level"] == "danger" for a in bl_alerts) else ("warn" if any(a["level"] == "warn" for a in bl_alerts) else "ok")

    platforms.append({
        "id": "bilibili", "name": "B站", "emoji": "\U0001f4fa", "subtitle": "每日经验 · 观看/分享 · 银瓜子换硬币",
        "status": bili_st,
        "status_text": {"ok": "运行正常", "warn": "需要关注", "down": "运行失败", "paused": "已搁置"}.get(bili_st, bili_st),
        "workflow": {"file": "checkinhub.yml", "name": (wf_meta.get("checkinhub.yml") or {}).get("name"), "url": (wf_meta.get("checkinhub.yml") or {}).get("url")},
        "schedule_text": PLATFORMS[2]["schedule_text"], "next_run_at": next_run(PLATFORMS[2]["schedule_points"], now),
        "last_run": hub_latest or None, "metric_run_id": hub_metric_run["id"] if hub_metric_run else None,
        "metrics": bl_metrics, "checks": bl_checks, "todos": [], "credential": bl_cred,
        "history": hub_hist, "alerts": bl_alerts,
        "run_note": "精简模式：观看视频 + 分享视频 + 银瓜子换硬币，不投币、不点粉丝牌。",
    })
    all_alerts += [dict(a, platform="B站") for a in bl_alerts]

    # ---------------- 豆包（2027-01-01 起：本机计划任务） ----------------
    db_runs = runs_by_wf.get("doubaowork.yml", [])
    db_latest, db_metric_run = pick_metric_run(db_runs)
    db_alerts = [{
        "level": "info", "title": "豆包签到：已改本机定时",
        "detail": "2027-01-01 起改由本机 Windows 计划任务 DoubaoDailyCheckin 完成（D:/programfiles/doubao-checkin/，每天 09:30 + 登录补跑；Playwright 驱动系统 Edge 打开活动页点「立即签到」）。2027-01-01 首次实测已领 +200 额度、连签 1 天。",
        "fix": "活动页 1 月 15 日下线；若日志报登录失效/找不到按钮，在浏览器重新登录 doubao.com 复制 Cookie 覆盖 D:/programfiles/doubao-checkin/cookie.txt。",
        "run_url": db_latest.get("url") if db_latest else None,
    }]
    platforms.append({
        "id": "doubao", "name": "豆包", "emoji": "\U0001f4ac", "subtitle": "每日签到领额度（本机定时）",
        "status": "ok", "status_text": "本机定时",
        "workflow": {"file": "doubaowork.yml", "name": (wf_meta.get("doubaowork.yml") or {}).get("name"), "url": (wf_meta.get("doubaowork.yml") or {}).get("url")},
        "schedule_text": PLATFORMS[3]["schedule_text"], "next_run_at": "",
        "last_run": db_latest or None, "metric_run_id": db_metric_run["id"] if db_metric_run else None,
        "metrics": [
            {"label": "每日额度", "value": "200", "unit": "额度", "tone": "ok"},
            {"label": "最近实测", "value": "+200", "unit": "2027-01-01", "tone": "ok"},
            {"label": "活动页", "value": "1/15", "unit": "下线", "tone": "muted"},
        ],
        "checks": [
            {"label": "本机计划任务", "state": "ok", "detail": "DoubaoDailyCheckin：每天 09:30 + 登录补跑 → 2027-01-01 已领 +200 额度（连签 1 天）"},
            {"label": "运行日志", "state": "info", "detail": "D:/programfiles/doubao-checkin/checkin.log"},
        ],
        "todos": [], "credential": {"label": ""}, "history": history(db_runs), "alerts": db_alerts,
        "run_note": "已改本机计划任务签到（Edge 无头 + 网页 Cookie）；云端 doubaowork.yml 保留仅作备用。",
    })
    all_alerts += [dict(a, platform="豆包") for a in db_alerts]

    summary = {
        "total": len(platforms),
        "ok": sum(1 for p in platforms if p["status"] == "ok"),
        "warn": sum(1 for p in platforms if p["status"] == "warn"),
        "down": sum(1 for p in platforms if p["status"] == "down"),
        "paused": sum(1 for p in platforms if p["status"] == "paused"),
        "alerts_danger": sum(1 for a in all_alerts if a["level"] == "danger"),
        "alerts_warn": sum(1 for a in all_alerts if a["level"] == "warn"),
    }
    # 清理仅用于内存计算的内部字段
    for p in platforms:
        if p.get("last_run"):
            p["last_run"] = {k: v for k, v in p["last_run"].items() if not k.startswith("_")}
    status = {
        "schema": 1,
        "generated_at": iso_bj(now),
        "generated_at_iso": now.isoformat(),
        "repo": repo,
        "repo_url": "https://github.com/" + repo,
        "summary": summary,
        "alerts": all_alerts,
        "platforms": platforms,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(status, fh, ensure_ascii=False, indent=2)
    print("status written:", args.out, "| platforms:", len(platforms), "| alerts:", len(all_alerts))
    return 0


def base64_bytes(b64: str) -> bytes:
    import base64 as _b64
    return _b64.b64decode(b64)


if __name__ == "__main__":
    raise SystemExit(main())
