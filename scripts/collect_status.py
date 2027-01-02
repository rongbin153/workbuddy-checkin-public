#!/usr/bin/env python3
"""汇总各平台每日签到结果，生成数据面板使用的 status.json 与每日历史。

模型（v2，按「天」看结果）：
- 每个平台：今日结果（成功/部分失败/失败/待运行）、今日获得、当前余额、关键任务检查项、失败明细；
- 自动和昨天对比（昨日成功 / 昨日失败 / 相比昨日恢复或变差 / 首日无记录）；
- 每天的结果写入 status/daily_history.json，供次日对比与近 3 天走势展示；
- 历史数据只保留最近 3 天（今天 / 昨天 / 前天），更早的自动清理，不长期保存；
- 每个平台附带 yesterday.detail（昨日详细结果，抖音含昨日分组名单），供「昨日数据」入口查看；
- 只输出面板需要的信息，不输出任何凭据内容。
"""
from __future__ import annotations

import argparse
import base64
import datetime
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile

API = "https://api.github.com"
BJ = datetime.timezone(datetime.timedelta(hours=8))
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\s?")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 历史数据只保留最近 KEEP_DAYS 天（今天 / 昨天 / 前天），更早的自动清理
KEEP_DAYS = 3

PLATFORMS = [
    {
        "id": "workbuddy",
        "name": "WorkBuddy",
        "emoji": "\u26a1",
        "subtitle": "积分签到 + 小小熊成长中心",
        "workflow_file": "checkin.yml",
        "schedule_text": "每天 5 轮：00:15 / 08:15 / 12:15 / 16:15 / 20:15",
        "schedule_points": [(0, 15), (8, 15), (12, 15), (16, 15), (20, 15)],
        "credential_name": "WB_REFRESH_TOKEN",
        "credential_ttl": 60,
        "credential_note": "WorkBuddy 长效令牌（约 60 天有效）。重新登录后在本机重跑 scripts/sync_token_to_github.py 即可续期。",
        "fix": "打开最近运行日志查看报错；常见为长效令牌过期，重新登录后在本机重跑 scripts/sync_token_to_github.py。",
    },
    {
        "id": "netease",
        "name": "网易云音乐",
        "emoji": "\U0001f3b5",
        "subtitle": "黑胶乐签 · 成长值任务 · 云贝",
        "workflow_file": "checkinhub.yml",
        "schedule_text": "每天 08:00",
        "schedule_points": [(8, 0)],
        "credential_name": "NETEASE_ACCOUNTS",
        "credential_ttl": 30,
        "credential_note": "网易云 MUSIC_U Cookie。失效后重新登录网页版复制整行 Cookie，写入 Secret 即可。",
        "fix": "打开运行日志查看失败项；Cookie 失效时重新登录网页版复制整行 Cookie 更新 Secret NETEASE_ACCOUNTS。",
    },
    {
        "id": "bilibili",
        "name": "B站",
        "emoji": "\U0001f4fa",
        "subtitle": "每日经验 · 观看 / 分享",
        "workflow_file": "checkinhub.yml",
        "schedule_text": "每天 08:00",
        "schedule_points": [(8, 0)],
        "credential_name": "BILIBILI_ACCOUNTS",
        "credential_ttl": 30,
        "credential_note": "B站 SESSDATA Cookie。失效后重新登录复制整行 Cookie，写入 Secret 即可。",
        "fix": "打开运行日志查看失败项；Cookie 失效时重新登录复制整行 Cookie 更新 Secret BILIBILI_ACCOUNTS。",
    },
    {
        "id": "doubao",
        "name": "豆包",
        "emoji": "\U0001f4ac",
        "subtitle": "每日签到领额度（本机定时）",
        "workflow_file": "doubaowork.yml",
        "schedule_text": "每天 08:00（本机计划任务）",
        "schedule_points": [(8, 0)],
        "credential_name": "",
        "credential_ttl": 30,
        "credential_note": "浏览器登录 doubao.com 复制整行 Cookie（含 sessionid）覆盖 D:/programfiles/doubao-checkin/cookie.txt。",
        "fix": "查看本机日志 D:/programfiles/doubao-checkin/checkin.log；Cookie 失效时浏览器登录 doubao.com 复制整行 Cookie 覆盖 D:/programfiles/doubao-checkin/cookie.txt。",
    },
    {
        "id": "douyin",
        "name": "抖音火花",
        "emoji": "\U0001f525",
        "subtitle": "云端 23:30 自动续火 · 次日 0 点出统计",
        "workflow_file": "douyin.yml",
        "schedule_text": "每天 23:15 云端触发 → 23:30 起补发（23:30~23:59）· 次日 0 点更新统计",
        "schedule_points": [(23, 15)],
        "credential_name": "DOUYIN_STORAGE_B64",
        "credential_ttl": 45,
        "credential_note": "抖音网页版登录态（storage_state）加密存放在仓库 Secret DOUYIN_STORAGE_B64；失效后双击 D:/programfiles/douyin-spark/登录抖音.vbs，用抖音 App 扫码，登录态会自动上传云端。",
        "fix": "登录失效时双击 D:/programfiles/douyin-spark/登录抖音.vbs 重新扫码（自动上传登录态并检测一次）；运行日志看 GitHub Actions 的 douyin.yml。",
    },
]

STATE_LABEL = {"ok": "成功", "warn": "部分失败", "fail": "失败", "pending": "待运行", None: "无记录"}
TODAY_TEXT = {"ok": "今日成功", "warn": "部分失败", "fail": "今日失败", "pending": "待运行"}
TASK_SHORT = {
    "福利券": "福利券",
    "查看AI调音大师": "AI调音大师",
    "分享单曲到站外": "分享单曲",
    "云贝互相导流任务": "云贝导流",
    "设置开机启动图": "开机启动图",
    "关注网易云会员小红书账号": "小红书·会员",
    "关注装扮bot小红书账号": "小红书·装扮bot",
    "每日听3首VIP歌曲": "听3首VIP歌",
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def now_bj() -> datetime.datetime:
    return datetime.datetime.now(BJ)


def iso_bj(dt: datetime.datetime) -> str:
    return dt.astimezone(BJ).strftime("%Y-%m-%d %H:%M:%S")


def parse_iso(s: str) -> datetime.datetime:
    return datetime.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)


def bj_date(created_at: str) -> str:
    return parse_iso(created_at).astimezone(BJ).strftime("%Y-%m-%d")


def bj_time(created_at: str) -> str:
    return parse_iso(created_at).astimezone(BJ).strftime("%H:%M")


def next_run(points, now: datetime.datetime) -> str:
    best = None
    for h, m in points:
        for day in (0, 1):
            cand = (now + datetime.timedelta(days=day)).replace(hour=h, minute=m, second=0, microsecond=0)
            if cand > now:
                if best is None or cand < best:
                    best = cand
                break
    return iso_bj(best) if best else ""


def api(token: str, path: str, raw: bool = False):
    req = urllib.request.Request(
        API + path,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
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


def strip_ts(text: str) -> str:
    return "\n".join(TS_RE.sub("", line) for line in text.splitlines())


def download_log_text(token: str, repo: str, run_id: int, cache: dict) -> str:
    if run_id in cache:
        return cache[run_id]
    blob = b""
    last_exc = None
    for attempt in range(3):
        try:
            blob = api(token, "/repos/%s/actions/runs/%s/logs" % (repo, run_id), raw=True)
            last_exc = None
            break
        except Exception as exc:  # 网络抖动/超时：重试
            last_exc = exc
            time.sleep(2 + attempt * 3)
    if last_exc is not None:
        raise last_exc
    zf = zipfile.ZipFile(io.BytesIO(blob))
    parts = []
    for name in sorted(zf.namelist()):
        if name.endswith("/system.txt") or name == "system.txt":
            continue
        parts.append(zf.read(name).decode("utf-8", "replace"))
    text = strip_ts("\n".join(parts))
    cache[run_id] = text
    return text


def load_json_file(path: str, default):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data
    except (OSError, ValueError):
        return default


def fmt_num(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if abs(f - round(f)) < 0.005:
        return str(int(round(f)))
    return ("%.2f" % f).rstrip("0").rstrip(".")


def run_meta(r: dict) -> dict:
    created = parse_iso(r["created_at"])
    updated = parse_iso(r["updated_at"])
    started = parse_iso(r.get("run_started_at") or r["created_at"])
    return {
        "id": r["id"],
        "conclusion": r.get("conclusion"),
        "status": r.get("status"),
        "date": created.astimezone(BJ).strftime("%Y-%m-%d"),
        "time": created.astimezone(BJ).strftime("%H:%M"),
        "duration_s": int((updated - started).total_seconds()),
        "url": r.get("html_url"),
    }


# ---------------------------------------------------------------------------
# 日志解析
# ---------------------------------------------------------------------------

def parse_workbuddy(log: str) -> dict:
    def last(pat, cast=str, default=None, flags=0):
        found = re.findall(pat, log, flags)
        if not found:
            return default
        try:
            return cast(found[-1])
        except Exception:
            return default

    pending = re.findall(r'"title":\s*"([^"]+)",\s*"reward_credit":\s*(\d+)', log)
    raw_report = last(r'"report":\s*"((?:[^"\\]|\\.)*)"')
    report = raw_report or ""
    if report:
        try:
            report = json.loads('"' + report + '"')
        except Exception:
            pass
    return {
        "check_only": "CHECK_ONLY_OK" in log,
        "ok": last(r'"ok":\s*(true|false)') == "true",
        "result": last(r'"result":\s*"([A-Z_]+)"'),
        "credits_gained": last(r'"credits_gained":\s*(-?\d+)', int, 0),
        "remaining_credits": last(r'"remaining_credits":\s*(-?\d+(?:\.\d+)?)', float),
        "total_credits": last(r'"total_credits":\s*(-?\d+)', int),
        "streak_days": last(r'"streak_days":\s*(-?\d+)', int),
        "needs_attention": last(r'"needs_attention":\s*(true|false)') == "true",
        "report": report,
        "pending": [{"title": t, "reward": int(r)} for t, r in pending],
    }


def parse_hub(log: str) -> dict:
    out: dict = {
        "bilibili": {"success": 0, "fail": 0, "skipped": False, "items": []},
        "netease": {"success": 0, "fail": 0, "skipped": False, "items": []},
        "present": {"bilibili": False, "netease": False},
        "cookie_failed": {"bilibili": False, "netease": False},
        "mid": None,
        "vip": None,
        "bili_account": {},
        "yunbei_today": 0,
        "account_failed": False,
    }
    section = None
    cur_plat = None
    cookie_re = re.compile(r"(Cookie (已)?失效|Cookie 无效|登录失败|未登录|invalid cookie|账号异常|已失效)", re.I)
    for raw_line in log.splitlines():
        line = raw_line.strip()
        mp = re.match(r"^▶\s*(bilibili|netease)\b", line)
        if mp:
            cur_plat = mp.group(1)
            continue
        if line.startswith("汇总"):
            cur_plat = None
        if cur_plat and cookie_re.search(line):
            # 单个平台登录态失效只归到该平台，不污染另一个平台的结果
            out["cookie_failed"][cur_plat] = True
        m = re.match(r"^(bilibili|netease)\s+(跳过|成功\s*(\d+)\s*/\s*失败\s*(\d+))$", line)
        if m:
            section = m.group(1)
            out["present"][section] = True
            if "跳过" in line:
                out[section]["skipped"] = True
            else:
                out[section]["success"] = int(m.group(3))
                out[section]["fail"] = int(m.group(4))
            continue
        if line.startswith("- 账号") and section in ("bilibili", "netease"):
            out[section]["items"].append(line[2:])
    m = re.search(
        r"登录成功\s+mid=(\d+)\s+大会员=(是|否)(?:\s+等级=(\d+)\s+当前经验=(\d+)\s+硬币=([\d.]+))?",
        log,
    )
    if m:
        out["mid"], out["vip"] = m.group(1), m.group(2)
        if m.group(3):
            out["bili_account"] = {
                "level": int(m.group(3)),
                "exp": int(m.group(4)),
                "coins": m.group(5),
            }
    m = re.search(r"云贝流水：今日 \+(\d+) 云贝", log)
    if m:
        out["yunbei_today"] = int(m.group(1))
    # 兜底：没有 ▶ 分节标记的旧日志，按全文判断
    if not any(out["cookie_failed"].values()) and cookie_re.search(log):
        for k in ("bilibili", "netease"):
            if out["present"].get(k):
                out["cookie_failed"][k] = True
    out["account_failed"] = any(out["cookie_failed"].values())
    return out


def hub_failed_for(hub: dict, pid: str) -> bool:
    """该平台登录态是否失效（per-platform，避免 B 站 Cookie 过期把网易云也判失败）。"""
    cf = hub.get("cookie_failed")
    if isinstance(cf, dict) and pid in cf:
        return bool(cf[pid])
    return bool(hub.get("account_failed"))


def item_map(items: list) -> dict:
    """把「账号1：标签：内容」转成 {标签: 内容}，重复标签保留最后一条。"""
    out: dict = {}
    for it in items:
        parts = str(it).split("：", 2)
        if len(parts) >= 3:
            out[parts[1]] = parts[2]
        elif len(parts) == 2:
            out[parts[0]] = parts[1]
    return out


# ---------------------------------------------------------------------------
# 各平台「今日结果」构造
# ---------------------------------------------------------------------------

def empty_daily(date: str, summary: str) -> dict:
    return {
        "date": date, "ok": None, "state": "pending", "summary": summary,
        "rewards": [], "balances": [], "checks": [], "failures": [],
        "run_time": "", "duration_s": None, "run_url": None,
    }


def wb_report_short(report: str) -> str:
    if not report:
        return ""
    report = report.replace("：prerequisite not met: first_buddy (no buddy instance found)", "（需先领养 Buddy）")
    segs = [s.strip() for s in report.split("；") if s.strip()]
    keep = []
    for i, seg in enumerate(segs):
        if i == 0:
            keep.append(seg)
        elif "领旅行礼物" in seg or "本次 +共" in seg:
            keep.append(seg)
    text = "；".join(keep)
    if len(text) > 86:
        text = text[:84] + "…"
    return text


def build_workbuddy(today: str, runs_today: list, token: str, repo: str, cache: dict) -> tuple[dict, list]:
    if not runs_today:
        return empty_daily(today, "今日待运行（计划 00:15 起）"), []
    runs_today = sorted(runs_today, key=lambda r: r["created_at"])
    parsed: list = []
    failed: list = []
    for r in runs_today:
        if r.get("status") != "completed":
            continue
        if r.get("conclusion") != "success":
            failed.append(r)
            continue
        p = parse_workbuddy(download_log_text(token, repo, r["id"], cache))
        if p.get("check_only"):
            continue
        parsed.append((r, p))
    if not parsed:
        if failed:
            r = failed[-1]
            d = empty_daily(today, "运行失败（#%d）" % r["id"])
            d.update(state="fail", ok=False, failures=["工作流运行失败（#%d）" % r["id"]])
            meta = run_meta(r)
            d.update(run_time=meta["time"], duration_s=meta["duration_s"], run_url=meta["url"])
            return d, meta
        return empty_daily(today, "今日运行中…"), []

    r, p = parsed[-1]
    meta = run_meta(r)
    gain = sum(max(0, int(x.get("credits_gained") or 0)) for _, x in parsed)
    failures: list = []
    if failed:
        failures.append("最近一次运行失败（#%d）" % failed[-1]["id"])
    if not p.get("ok"):
        failures.append("签到未成功（%s）" % (p.get("result") or "失败"))
    if p.get("needs_attention"):
        failures.append("脚本标记需要关注")
    state = "ok" if (p.get("ok") and not failures) else ("warn" if p.get("ok") else "fail")

    rewards = [{"label": "今日积分", "value": "+%d" % gain, "unit": "", "tone": "good"}]
    balances = []
    if p.get("remaining_credits") is not None:
        balances.append({"label": "积分余额", "value": fmt_num(p["remaining_credits"]), "unit": "", "tone": "primary"})
    if p.get("streak_days") is not None:
        balances.append({"label": "连续签到", "value": "%d" % p["streak_days"], "unit": "天", "tone": "normal"})

    checks = []
    result_text = {"ALREADY": "今日已签到（幂等跳过）", "AUTO": "自动签到成功"}.get(p.get("result") or "", p.get("result") or "未知")
    checks.append({"label": "每日签到", "state": "ok" if p.get("ok") else "warn", "detail": result_text})
    if p.get("report"):
        checks.append({"label": "成长中心", "state": "ok" if p.get("ok") else "warn", "detail": wb_report_short(p["report"])})
    if p.get("pending"):
        names = "、".join(x["title"] for x in p["pending"][:2])
        checks.append({"label": "待手动活动", "state": "info", "detail": "%d 项需真人操作（%s 等，不影响自动签到）" % (len(p["pending"]), names)})

    summary = "今日 +%d 积分" % gain
    if p.get("streak_days") is not None:
        summary += " · 连续 %d 天" % p["streak_days"]
    daily = {
        "date": today, "ok": state == "ok", "state": state, "summary": summary,
        "rewards": rewards, "balances": balances, "checks": checks, "failures": failures,
        "run_time": meta["time"], "duration_s": meta["duration_s"], "run_url": meta["url"],
    }
    return daily, meta


def vip_red_check(vip_state: dict, today: str, items: dict) -> tuple[dict, list]:
    """红心任务：以闭环状态文件为准，日志里的「红心VIP单曲」做兜底。"""
    failures: list = []
    if not vip_state:
        text = items.get("红心VIP单曲", "")
        if "已核验到账" in text:
            return {"label": "红心任务", "state": "ok", "detail": "今日 +3 成长值已到账"}, failures
        return {"label": "红心任务", "state": "info", "detail": "今日暂无记录"}, failures
    cur = vip_state.get("today") if isinstance(vip_state.get("today"), dict) else {}
    watch = vip_state.get("watch") if isinstance(vip_state.get("watch"), dict) else {}
    if cur.get("date") == today and cur.get("claimed"):
        n = len(cur.get("ids") or [])
        canceled = len(cur.get("canceled") or [])
        detail = "红心 %d 首 → +3 已到账" % n
        if canceled:
            detail += " · 已取消临时红心 %d 首" % canceled
        return {"label": "红心任务", "state": "ok", "detail": detail}, failures
    if watch.get("date") == today and watch.get("ids"):
        check_on = watch.get("check_on") or "次日"
        return {"label": "红心任务", "state": "info", "detail": "已取消临时红心 %d 首，%s 复核是否扣回" % (len(watch["ids"]), check_on)}, failures
    if vip_state.get("cancel_enabled") is False:
        failures.append("自动取消红心已停用（复核发现扣回）")
        return {"label": "红心任务", "state": "warn", "detail": "已停止自动取消红心，保留红心"}, failures
    text = items.get("红心VIP单曲", "")
    if "已核验到账" in text:
        return {"label": "红心任务", "state": "ok", "detail": "今日 +3 成长值已到账"}, failures
    return {"label": "红心任务", "state": "info", "detail": "今日尚未完成红心任务"}, failures


def build_netease(today: str, hub: dict, vip_state: dict, run: dict) -> tuple[dict, list]:
    seg = hub.get("netease") or {}
    items = item_map(seg.get("items") or [])
    failures: list = []
    checks: list = []

    sign_detail = items.get("黑胶乐签", "")
    sign_ok = ("成功" in sign_detail) or ("已签" in sign_detail)
    if sign_detail:
        if sign_ok:
            checks.append({"label": "黑胶乐签", "state": "ok", "detail": "成功"})
        else:
            st = "warn" if "失败" in sign_detail else "info"
            checks.append({"label": "黑胶乐签", "state": st, "detail": sign_detail})
            if st == "warn":
                failures.append("黑胶乐签：%s" % sign_detail)

    red, red_fail = vip_red_check(vip_state, today, items)
    checks.append(red)
    failures.extend(red_fail)

    task_detail = items.get("成长值任务", "")
    if task_detail:
        done = re.findall(r"已完成\s*([^；]+)", task_detail)
        left = re.findall(r"未完成\s*(.+)$", task_detail)
        done_names = [x.strip() for x in (done[0].split("、") if done else []) if x.strip()]
        left_names = [x.strip() for x in (left[0].split("、") if left else []) if x.strip()]
        short = lambda s: TASK_SHORT.get(s, s)
        detail = "已完成 %d 项" % len(done_names)
        if done_names:
            detail += "（%s）" % "、".join(short(x) for x in done_names)
        if left_names:
            detail += " · 未完成 %d 项需手动" % len(left_names)
        checks.append({"label": "成长值任务", "state": "ok" if done_names else "info", "detail": detail})

    yb_sign = items.get("云贝签到", "")
    chest = items.get("开宝箱", "")
    yb_today = hub.get("yunbei_today") or 0
    yb_parts = []
    yb_state = "info"
    if yb_sign:
        yb_ok = "成功" in yb_sign or "已签" in yb_sign
        yb_parts.append("签到" + ("成功" if yb_ok else yb_sign))
        yb_state = "ok" if yb_ok else ("warn" if "失败" in yb_sign else "info")
        if yb_state == "warn":
            failures.append("云贝签到：%s" % yb_sign)
    if chest:
        m = re.search(r"\+(\d+)", chest)
        yb_parts.append("开宝箱 +%s" % m.group(1) if m else chest)
    if yb_today:
        yb_parts.append("流水 +%d" % yb_today)
    if yb_parts:
        checks.append({"label": "云贝", "state": yb_state, "detail": " · ".join(yb_parts)})

    yb_task = items.get("云贝任务", "")
    if yb_task:
        if "失败" in yb_task:
            checks.append({"label": "云贝任务", "state": "warn", "detail": yb_task})
            failures.append("云贝任务：%s" % yb_task)
        elif "成功" in yb_task:
            checks.append({"label": "云贝任务", "state": "ok", "detail": yb_task})
        else:
            checks.append({"label": "云贝任务", "state": "info", "detail": yb_task})

    lc = vip_state.get("last_check") if isinstance(vip_state.get("last_check"), dict) else {}
    rewards = []
    balances = []
    if lc.get("date") == today and lc.get("today_score") is not None:
        rewards.append({"label": "成长值", "value": "+%s" % lc["today_score"], "unit": "", "tone": "good"})
    if yb_today:
        rewards.append({"label": "云贝", "value": "+%d" % yb_today, "unit": "", "tone": "good"})
    growth = lc.get("growth") if lc.get("date") == today else None
    if growth is None:
        m = re.search(r"当前\s*(\d+)", items.get("成长值", ""))
        if m:
            growth = int(m.group(1))
    if growth is not None:
        balances.append({"label": "黑胶成长值", "value": str(growth), "unit": "", "tone": "primary"})

    acc_failed = hub_failed_for(hub, "netease")
    if acc_failed:
        failures.insert(0, "网易云登录态失效（Cookie 可能过期），请更新 Secret NETEASE_ACCOUNTS")
    if not sign_detail and not seg.get("success"):
        failures.append("没有解析到任务结果")
    if acc_failed:
        state = "fail"
    else:
        if not sign_ok and not any(f.startswith("黑胶乐签") for f in failures):
            failures.append("黑胶乐签未成功")
        state = "warn" if failures else "ok"

    meta = run_meta(run)
    parts = []
    if lc.get("date") == today and lc.get("today_score") is not None:
        parts.append("成长值 +%s" % lc["today_score"])
    if yb_today:
        parts.append("云贝 +%d" % yb_today)
    summary = " · ".join(parts) if parts else ("全部成功" if state == "ok" else "需关注")
    daily = {
        "date": today, "ok": state == "ok", "state": state, "summary": summary,
        "rewards": rewards, "balances": balances, "checks": checks, "failures": failures,
        "run_time": meta["time"], "duration_s": meta["duration_s"], "run_url": meta["url"],
    }
    return daily, meta


def _bili_daily(today: str, hub: dict, run: dict) -> tuple[dict, list]:
    seg = hub.get("bilibili") or {}
    items = item_map(seg.get("items") or [])
    failures: list = []
    checks: list = []
    exp_gain = 0
    for label in ("大会员签到", "观看视频", "分享视频", "银瓜子换硬币"):
        detail = items.get(label, "")
        if not detail:
            continue
        ok = ("成功" in detail) or ("已领" in detail) or ("已签" in detail)
        if ok:
            st = "ok"
        elif "失败" in detail:
            st = "warn"
            failures.append("%s：%s" % (label, detail))
        else:
            st = "info"
        checks.append({"label": label, "state": st, "detail": detail})
        m = re.search(r"\+(\d+)\s*经验", detail)
        if m:
            exp_gain += int(m.group(1))
    if not checks:
        checks.append({"label": "每日任务", "state": "info", "detail": "今日没有记录到任务项"})
    acc_failed = hub_failed_for(hub, "bilibili")
    if acc_failed:
        failures.insert(0, "B站登录态失效（SESSDATA / bili_jct 无效或过期），请重新登录后更新 Secret BILIBILI_ACCOUNTS")

    rewards = [{"label": "今日经验", "value": "+%d" % exp_gain, "unit": "", "tone": "good"}]
    balances = []
    acc = hub.get("bili_account") or {}
    if acc:
        if acc.get("coins") is not None:
            balances.append({"label": "硬币", "value": str(acc["coins"]), "unit": "", "tone": "primary"})
        if acc.get("level") is not None:
            balances.append({"label": "等级", "value": "LV%s" % acc["level"], "unit": "", "tone": "normal"})

    if acc_failed:
        state = "fail"
    elif failures:
        state = "warn"
    elif seg.get("success") or checks:
        state = "ok"
    else:
        state = "warn"

    meta = run_meta(run)
    summary = "今日 +%d 经验" % exp_gain
    if acc.get("coins") is not None:
        summary += " · 硬币 %s" % acc["coins"]
    daily = {
        "date": today, "ok": state == "ok", "state": state, "summary": summary,
        "rewards": rewards, "balances": balances, "checks": checks, "failures": failures,
        "run_time": meta["time"], "duration_s": meta["duration_s"], "run_url": meta["url"],
    }
    return daily, meta


def doubao_state(rec: dict) -> str:
    st = rec.get("state")
    if st in ("ok", "warn", "fail"):
        return st
    if rec.get("ok"):
        return "ok"
    return "warn" if rec.get("status") == "clicked" else "fail"


def doubao_summary(rec: dict) -> str:
    parts = []
    if rec.get("reward") is not None:
        parts.append("+%s 额度" % rec["reward"])
    if rec.get("streak") is not None:
        parts.append("连签 %s 天" % rec["streak"])
    return " · ".join(parts) if parts else ("今日已签到" if doubao_state(rec) == "ok" else "今日未签到")


def build_doubao(today: str, db_days: dict) -> dict:
    rec = db_days.get(today)
    if not isinstance(rec, dict):
        return empty_daily(today, "今日待运行（计划 08:00）")
    state = doubao_state(rec)
    rewards = []
    balances = []
    if rec.get("reward") is not None:
        rewards.append({"label": "今日额度", "value": "+%s" % rec["reward"], "unit": "", "tone": "good"})
    if rec.get("streak") is not None:
        balances.append({"label": "连签", "value": "%s" % rec["streak"], "unit": "天", "tone": "primary"})
    checks = [{
        "label": "每日签到",
        "state": "ok" if state == "ok" else "warn",
        "detail": str(rec.get("message") or ""),
    }]
    failures = [] if state == "ok" else [str(rec.get("message") or "今日签到未成功")]
    return {
        "date": today, "ok": state == "ok", "state": state, "summary": doubao_summary(rec),
        "rewards": rewards, "balances": balances, "checks": checks, "failures": failures,
        "run_time": str(rec.get("at") or ""), "duration_s": None, "run_url": None,
    }


# ---------------------------------------------------------------------------
# 抖音火花（云端 GitHub Actions 每天 23:15；结果由 scripts/douyin_publish.py 写入 status/douyin_streak.json）
# ---------------------------------------------------------------------------

DY_RESULT_TEXT = {
    "done": "已续上",
    "waiting_peer": "我已发·等对方",
    "sent": "自动补发成功",
    "sent_risk": "已补发·对方未发",
    "broken": "已断（当天无法续回）",
    "relight_sent": "已断·已发重燃",
    "send_failed": "发送失败",
    "open_failed": "打开会话失败",
    "skipped_window": "未发送（时间窗外）",
    "skipped_max": "未发送（超上限）",
    "dry_send": "演练·未发送",
    "dry_relight_send": "演练·未发送",
    "no_spark": "无火花",
}


DY_FAIL_RESULTS = ("send_failed", "open_failed", "skipped_window", "skipped_max", "dry_send")


def _douyin_health(rec: dict) -> tuple:
    """抖音火花的成功/失败口径（只有成功 ok / 失败 fail，没有「部分失败」）：
    - 失败：运行/登录失败；或存在「该我发却发送失败 / 未发送」；或记录显示今天我未发。
    - 成功：正常续火的都续上了；重燃中我自己已发；对方没发导致断火但我已发；
      我已发等对方回 / 已补发对方未回（对方不回才会断，不算我的失败）。
    返回 (state, 失败明细列表)。
    """
    if not isinstance(rec, dict):
        return "fail", []
    if str(rec.get("status") or "ok") not in ("ok", ""):
        return "fail", [str(rec.get("error") or rec.get("summary") or "运行失败")]
    reasons = []
    fr = rec.get("friends") if isinstance(rec.get("friends"), list) else []
    for f in fr:
        if not isinstance(f, dict):
            continue
        name = str(f.get("name") or "")
        res = str(f.get("result") or "")
        spark = str(f.get("spark") or "")
        if res in DY_FAIL_RESULTS:
            reasons.append("%s：%s" % (name, DY_RESULT_TEXT.get(res, res)))
            continue
        if f.get("me_today") is False and res not in ("sent", "sent_risk", "relight_sent"):
            reasons.append("%s：我今日未发（%s）" % (name, DY_RESULT_TEXT.get(res, res or "未发送")))
            continue
        if spark in ("lit", "dim") and res not in ("done", "waiting_peer", "sent", "sent_risk"):
            reasons.append("%s：今日火花未续上（%s）" % (name, DY_RESULT_TEXT.get(res, res or "未处理")))
    return ("fail" if reasons else "ok"), reasons


def douyin_state(rec: dict) -> str:
    st, _ = _douyin_health(rec)
    return st


DY_GROUPS = [
    ("ok", "已续上"),
    ("wait", "等对方回"),
    ("sent", "已补发"),
    ("relight", "重燃中"),
    ("broken", "已断（当天断火）"),
    ("fail", "发送失败 / 未发送"),
    ("other", "其他"),
]


def _douyin_relight(f: dict) -> str:
    """重燃进度文本，如 '2/3'（已互发天数/所需天数）；没有则 ''。"""
    p = f.get("relight_progress")
    if isinstance(p, str) and re.match(r"^\d{1,2}/\d{1,2}$", p.strip()):
        return p.strip()
    try:
        rd, rn = int(f.get("relight_done") or 0), int(f.get("relight_need") or 0)
    except Exception:
        rd, rn = 0, 0
    if 1 <= rn <= 10 and 0 <= rd <= rn:
        return "%d/%d" % (rd, rn)
    return ""


def _douyin_group_key(f: dict, prev_map: dict | None = None) -> str:
    """分组：
    - 断火且有重燃进度（重燃中 x/y）→ relight；
    - 断火无进度：昨天记录里还亮/灰（活着）→ 今天 0 点刚断 → broken（已断·当天断火）；
      昨天已断或无历史 → relight（重燃中，进度未知）；
    - 其余同原判定。
    """
    res = str(f.get("result") or "")
    spark = str(f.get("spark") or "")
    blob = " ".join([str(f.get("detail") or ""), str(f.get("reason") or "")])
    if spark == "relight" or res in ("relight_sent", "dry_relight_send"):
        return "relight"
    if res == "done":
        return "ok"
    if res == "waiting_peer":
        return "wait"
    if res in ("sent", "sent_risk"):
        return "sent"
    if res in ("send_failed", "open_failed", "skipped_window", "skipped_max", "dry_send"):
        return "fail"
    if spark == "broken" or res == "broken" or "重燃" in blob:
        prev = (prev_map or {}).get(str(f.get("name") or ""))
        # 刚断（昨天还亮/灰，今天断）→ 已断（当天断火）；昨天已断或查不到 → 重燃中
        if isinstance(prev, dict) and str(prev.get("spark") or "") in ("lit", "dim"):
            return "broken"
        return "relight"
    return "other"


def _douyin_flags(f: dict) -> tuple:
    """规范化「今日我发 / 对方发」：True 已发，False 未发，None 未知。"""
    res = str(f.get("result") or "")
    me, peer = f.get("me_today"), f.get("peer_today")
    if res == "done":
        return True, True
    if res in ("waiting_peer", "sent_risk"):
        return True, False
    if res == "sent":
        return True, True
    return me, peer


def _douyin_note(f: dict, key: str = "") -> str:
    res = str(f.get("result") or "")
    if key == "relight":
        return ""
    if key == "broken":
        return "今天断火"
    if res == "waiting_peer":
        return "等对方"
    if res == "sent":
        return "对方已发"
    if res == "sent_risk":
        return "对方未发"
    if res in ("relight_sent", "dry_relight_send"):
        return "重燃"
    if res in ("send_failed", "open_failed", "skipped_window", "skipped_max", "dry_send"):
        return DY_RESULT_TEXT.get(res, res)
    return ""


def build_douyin_groups(friends: list, prev_friends: list | None = None) -> list:
    """按状态分组：已续上 / 等对方回 / 已补发 / 重燃中 / 已断（当天断火） / 失败。

    prev_friends：前一天记录的好友列表，用来判断「今天 0 点刚断」（昨天还亮/灰 → 今天断）。
    重燃中项带 relight='x/y'（已互发天数/所需天数）。
    """
    prev_map: dict = {}
    for pf in (prev_friends or []):
        if isinstance(pf, dict) and pf.get("name"):
            prev_map[str(pf.get("name"))] = pf
    buckets: dict = {}
    for f in friends:
        if not isinstance(f, dict):
            continue
        if f.get("spark") in (None, "none") and not f.get("result"):
            continue
        key = _douyin_group_key(f, prev_map)
        me, peer = _douyin_flags(f)
        buckets.setdefault(key, []).append({
            "name": str(f.get("name") or ""),
            "days": int(f.get("days") or 0),
            "me": me,
            "peer": peer,
            "note": _douyin_note(f, key),
            "sent": str(f.get("sent_text") or ""),
            "relight": _douyin_relight(f) if key == "relight" else "",
        })
    out = []
    for key, label in DY_GROUPS:
        items = buckets.get(key) or []
        if not items:
            continue
        if key == "relight":
            def _prog(x):
                try:
                    return int((x.get("relight") or "0/0").split("/")[0])
                except Exception:
                    return 0
            items.sort(key=lambda x: (-_prog(x), -(x["days"] or 0), x["name"]))
        else:
            items.sort(key=lambda x: (-(x["days"] or 0), x["name"]))
        out.append({"key": key, "label": label, "count": len(items), "items": items})
    # 「已断（当天断火）」常驻显示：当天没有刚断火花的也给出 0 人空组（排在重燃中之后、失败之前）
    if not any(g["key"] == "broken" for g in out):
        broken_label = dict(DY_GROUPS).get("broken", "已断（当天断火）")
        pos = next((i for i, g in enumerate(out) if g["key"] in ("fail", "other")), len(out))
        out.insert(pos, {"key": "broken", "label": broken_label, "count": 0, "items": []})
    return out


def _douyin_groups_summary(groups: list) -> str:
    """按分组重算摘要，例如「已续 23 · 重燃中 4」（旧文案「已断 4」不再使用）。"""
    by = {str(g.get("key") or ""): int(g.get("count") or 0) for g in (groups or []) if isinstance(g, dict)}
    parts = []
    if by.get("ok"):
        parts.append("已续 %d" % by["ok"])
    if by.get("sent"):
        parts.append("我新发 %d" % by["sent"])
    if by.get("wait"):
        parts.append("等对方 %d" % by["wait"])
    if by.get("relight"):
        parts.append("重燃中 %d" % by["relight"])
    if by.get("broken"):
        parts.append("当天断火 %d" % by["broken"])
    if by.get("fail"):
        parts.append("发送失败 %d" % by["fail"])
    if by.get("other"):
        parts.append("其他 %d" % by["other"])
    return " · ".join(parts)


def _douyin_prev_friends(dy_days: dict, date_str: str) -> list:
    """取 date_str 之前最近一条记录的好友列表（用于判断当天断火）。"""
    earlier = [d for d in (dy_days or {}).keys()
               if isinstance(d, str) and d < date_str and isinstance((dy_days or {}).get(d), dict)]
    if not earlier:
        return []
    rec = dy_days[max(earlier)]
    fr = rec.get("friends")
    return fr if isinstance(fr, list) else []


def _douyin_daily_from_rec(day: str, rec: dict, dy_days: dict) -> dict:
    """由某天的抖音记录还原当天完整结果（今日卡片与「昨日数据」共用）。"""
    state, reasons = _douyin_health(rec)
    counts = rec.get("counts") if isinstance(rec.get("counts"), dict) else {}
    friends = rec.get("friends") if isinstance(rec.get("friends"), list) else []
    groups = build_douyin_groups(friends, _douyin_prev_friends(dy_days, day))
    rewards = []
    if counts or friends:
        rewards.append({"label": "今日已续", "value": str(counts.get("kept", 0)), "unit": "人", "tone": "good"})
        rewards.append({"label": "自动补发", "value": str(counts.get("sent", 0)), "unit": "条", "tone": "primary"})
        rewards.append({"label": "火花总数", "value": str(counts.get("tracked", len(friends))), "unit": "个", "tone": "normal"})
    checks = []
    for g in groups:
        checks.append({
            "label": g["label"],
            "state": "ok" if g["key"] in ("ok", "wait", "sent", "relight") else "warn",
            "detail": "%d 人" % g["count"],
        })
    if not checks:
        checks.append({
            "label": "火花检测",
            "state": "ok" if state == "ok" else "warn",
            "detail": str(rec.get("summary") or ("登录失效" if state == "fail" else "")),
        })
    failures = []
    for g in groups:
        if g["key"] == "fail" and g["count"]:
            detail = "、".join(
                (it["name"] + ("（" + it["note"] + "）" if it.get("note") else "")) for it in g["items"]
            )
            failures.append("发送失败 / 未发送 %d 人：%s" % (g["count"], detail))
    if not failures:
        failures = reasons
    if not failures and state == "fail":
        failures = [str(rec.get("summary") or rec.get("error") or "今日自动续火失败")]
    summary = _douyin_groups_summary(groups) or str(rec.get("summary") or "")
    return {
        "date": day, "ok": state == "ok", "state": state, "summary": summary,
        "rewards": rewards, "balances": [], "checks": checks, "failures": failures[:4], "groups": groups,
        "groups_date": day, "groups_summary": _douyin_groups_summary(groups),
        "run_time": str(rec.get("at") or ""), "duration_s": None, "run_url": None,
    }


def build_douyin(today: str, dy_days: dict) -> dict:
    rec = dy_days.get(today)
    if not isinstance(rec, dict):
        # 今日还没跑（23:30 前）：状态仍是「今日待运行」，但卡片继续展示最近一次（即昨天 0 点后出的统计）分组名单
        prev_dates = [d for d in dy_days.keys()
                      if isinstance(d, str) and d < today and isinstance(dy_days.get(d), dict)]
        if prev_dates:
            pdate = max(prev_dates)
            prev = dy_days[pdate]
            out = empty_daily(today, "今日待运行（计划 23:30 发送）· 昨日统计 %s" % pdate[5:])
            out["groups"] = build_douyin_groups(
                prev.get("friends") if isinstance(prev.get("friends"), list) else [],
                _douyin_prev_friends(dy_days, pdate),
            )
            out["groups_date"] = pdate
            out["groups_summary"] = _douyin_groups_summary(out["groups"]) or str(prev.get("summary") or "")
            out["groups_state"] = douyin_state(prev)
            return out
        return empty_daily(today, "今日待运行（计划 23:30 发送）")
    return _douyin_daily_from_rec(today, rec, dy_days)


def build_yesterday_detail(pid: str, yday: str, y_state, y_summary: str,
                           dy_days: dict, db_days: dict, hist_days: dict):
    """构造昨日详细结果（供面板「昨日数据」入口展示）；昨日无记录返回 None。"""
    if not y_state:
        return None
    rec = None
    if pid == "douyin":
        r = dy_days.get(yday)
        if isinstance(r, dict):
            d = _douyin_daily_from_rec(yday, r, dy_days)
            rec = {
                "date": yday, "state": d["state"], "summary": d["summary"],
                "rewards": d["rewards"], "groups": d["groups"],
                "groups_summary": d.get("groups_summary", ""),
                "failures": d.get("failures") or [], "run_time": d.get("run_time") or "",
            }
    elif pid == "doubao":
        r = db_days.get(yday)
        if isinstance(r, dict):
            d = build_doubao(yday, db_days)
            rec = {
                "date": yday, "state": d["state"], "summary": d["summary"],
                "rewards": d["rewards"], "balances": d.get("balances") or [],
                "failures": d.get("failures") or [], "run_time": d.get("run_time") or "",
            }
    if rec is None:
        h = (hist_days.get(yday) or {}).get(pid)
        if isinstance(h, dict):
            rewards = h.get("rewards") if isinstance(h.get("rewards"), list) else []
            rec = {
                "date": yday, "state": norm_state(h) or y_state, "summary": str(h.get("summary") or y_summary),
                "rewards": rewards, "failures": [], "run_time": "",
            }
    if rec is None:
        rec = {"date": yday, "state": y_state, "summary": y_summary or "", "rewards": [], "failures": [], "run_time": ""}
    rec["label"] = STATE_LABEL.get(rec.get("state"), "无记录")
    return rec


# ---------------------------------------------------------------------------
# 昨日对比 / 历史
# ---------------------------------------------------------------------------

def norm_state(rec) -> str | None:
    if not isinstance(rec, dict):
        return None
    st = rec.get("state")
    if st in ("ok", "warn", "fail"):
        return st
    if rec.get("ok") is True:
        return "ok"
    if rec.get("ok") is False:
        return "fail"
    return None


def build_compare(today_state: str, y_state: str | None) -> dict:
    tl = STATE_LABEL.get(today_state, today_state)
    yl = STATE_LABEL.get(y_state)
    if y_state is None:
        return {"state": "first", "text": "首次记录 · 明天起自动与昨日对比"}
    if today_state == "pending":
        return {"state": "pending", "text": "今日待运行 · 昨日%s" % yl}
    if y_state == "ok" and today_state == "ok":
        return {"state": "same_ok", "text": "与昨日一致：成功"}
    if y_state == "ok" and today_state in ("warn", "fail"):
        return {"state": "regressed", "text": "较昨日变差：昨日成功 → 今日%s" % tl}
    if y_state in ("warn", "fail") and today_state == "ok":
        return {"state": "recovered", "text": "较昨日恢复：昨日%s → 今日成功" % yl}
    if today_state in ("warn", "fail") and y_state in ("warn", "fail"):
        return {"state": "same_bad", "text": "连续未完全成功：昨日%s → 今日%s" % (yl, tl)}
    return {"state": "same", "text": "昨日%s → 今日%s" % (yl, tl)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="rongbin153/workbuddy-checkin-public")
    ap.add_argument("--token", default=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "")
    ap.add_argument("--out", default=os.path.join(ROOT, "status", "status.json"))
    ap.add_argument("--history", default=os.path.join(ROOT, "status", "daily_history.json"))
    args = ap.parse_args()
    if not args.token:
        print("missing token", file=sys.stderr)
        return 2
    repo, token = args.repo, args.token
    now = now_bj()
    today = now.strftime("%Y-%m-%d")
    yday = (now - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    # 只保留最近 KEEP_DAYS 天（今天 / 昨天 / 前天）：更早的数据读取时忽略、写入历史时自动清理
    cutoff = (now - datetime.timedelta(days=KEEP_DAYS - 1)).strftime("%Y-%m-%d")
    dates3 = [(now - datetime.timedelta(days=i)).strftime("%Y-%m-%d") for i in range(KEEP_DAYS - 1, -1, -1)]
    cache: dict = {}

    # 1) 本地/仓库状态文件
    vip_state = load_json_file(os.path.join(ROOT, "status", "vip_task.json"), {})
    db_doc = load_json_file(os.path.join(ROOT, "status", "doubao_daily.json"), {})
    db_days = db_doc.get("days") if isinstance(db_doc.get("days"), dict) else {}
    dy_doc = load_json_file(os.path.join(ROOT, "status", "douyin_streak.json"), {})
    dy_days = dy_doc.get("days") if isinstance(dy_doc.get("days"), dict) else {}
    # 只认最近 3 天的数据（更早的即使文件里还有也不展示、不参与统计）
    db_days = {k: v for k, v in db_days.items() if isinstance(k, str) and k >= cutoff}
    dy_days = {k: v for k, v in dy_days.items() if isinstance(k, str) and k >= cutoff}
    history = load_json_file(args.history, {"version": 1, "days": {}})
    hist_days = history.get("days") if isinstance(history.get("days"), dict) else {}
    hist_days = {k: v for k, v in hist_days.items() if isinstance(v, dict) and isinstance(k, str) and k >= cutoff}

    # 2) GitHub Actions 运行记录
    runs_by_wf = {}
    wf_meta = {}
    for wf_file in ("checkin.yml", "checkinhub.yml", "douyin.yml"):
        try:
            data = api(token, "/repos/%s/actions/workflows/%s/runs?per_page=30" % (repo, wf_file))
            runs_by_wf[wf_file] = data.get("workflow_runs", [])
            wfs = api(token, "/repos/%s/actions/workflows/%s" % (repo, wf_file))
            wf_meta[wf_file] = {"name": wfs.get("name"), "url": wfs.get("html_url")}
        except Exception as exc:
            print("fetch %s failed: %s" % (wf_file, exc), file=sys.stderr)
            runs_by_wf[wf_file] = []
            wf_meta[wf_file] = {}

    # 3) WorkBuddy 今日
    wb_runs = runs_by_wf.get("checkin.yml", [])
    wb_today = [
        r for r in wb_runs
        if bj_date(r["created_at"]) == today
        and not (r.get("inputs") or {}).get("check_only") in (True, "true")
    ]
    wb_daily, wb_meta = build_workbuddy(today, wb_today, token, repo, cache)

    # 4) CheckinHub（网易云 / B站）今日
    hub_runs = runs_by_wf.get("checkinhub.yml", [])
    hub_state: dict = {}

    def pick_hub(pid: str):
        """返回 (run, hub, fails, own_fail)。

        - run+h：该平台有可用结果（含「整体 workflow 失败但本平台成功」，如另一平台 Cookie 过期）
        - own_fail=(run, hub)：本平台自身失败但有日志（如 Cookie 失效），按具体原因展示
        - fails：失败且没拿到该平台日志的运行（只能展示「工作流运行失败」）
        """
        cands = []
        for r in hub_runs:
            if bj_date(r["created_at"]) != today:
                continue
            plat = str((r.get("inputs") or {}).get("platform") or "all").lower()
            if plat not in ("all", pid):
                continue
            cands.append(r)
        cands.sort(key=lambda r: r["created_at"], reverse=True)
        fails = []
        own_fail = None
        for r in cands:
            if r.get("status") != "completed":
                continue
            log = download_log_text(token, repo, r["id"], cache)
            h = parse_hub(log)
            seg = h.get(pid) or {}
            present = bool(h["present"].get(pid))
            acc_failed = hub_failed_for(h, pid)
            ran_ok = (present and not seg.get("skipped") and not acc_failed
                      and int(seg.get("fail") or 0) == 0 and int(seg.get("success") or 0) > 0)
            if r.get("conclusion") == "success":
                if present and not acc_failed:
                    return r, h, fails, None
                continue
            if ran_ok:
                # 整体运行失败是另一个平台导致，本平台结果有效
                return r, h, fails, None
            if present:
                if own_fail is None:
                    own_fail = (r, h)
                continue
            fails.append(r)
        return None, None, fails, own_fail

    def build_platforms_today():
        result = {}
        builders = {"netease": (build_netease, True), "bilibili": (_bili_daily, False)}
        for pid, (builder, need_vip) in builders.items():
            r, h, fails, own_fail = pick_hub(pid)
            if r and h:
                daily, meta = builder(today, h, vip_state, r) if need_vip else builder(today, h, r)
                result[pid] = (daily, meta)
            elif own_fail:
                fr, fh = own_fail
                daily, meta = builder(today, fh, vip_state, fr) if need_vip else builder(today, fh, fr)
                if not daily.get("failures"):
                    daily["failures"] = ["运行失败（#%d）" % meta["id"]]
                result[pid] = (daily, meta)
            elif fails:
                m = run_meta(fails[0])
                d = empty_daily(today, "运行失败（#%d）" % m["id"])
                d.update(state="fail", ok=False, failures=["工作流运行失败（#%d）" % m["id"]],
                         run_time=m["time"], duration_s=m["duration_s"], run_url=m["url"])
                result[pid] = (d, m)
            else:
                result[pid] = (empty_daily(today, "今日待运行（计划 08:00）"), None)
        return result

    hub_state = build_platforms_today()
    db_daily = build_doubao(today, db_days)
    dy_daily = build_douyin(today, dy_days)
    dy_run = None
    for _r in runs_by_wf.get("douyin.yml", []):
        try:
            if bj_date(_r["created_at"]) == today:
                dy_run = run_meta(_r)
                break
        except Exception:
            continue

    daily_map = {
        "workbuddy": (wb_daily, wb_meta),
        "netease": hub_state["netease"],
        "bilibili": hub_state["bilibili"],
        "doubao": (db_daily, None),
        "douyin": (dy_daily, dy_run),
    }

    # 5) 写入今日结果到历史（待运行不覆盖）
    today_hist = dict(hist_days.get(today) or {})
    for pid, (daily, _meta) in daily_map.items():
        if daily["state"] == "pending":
            continue
        today_hist[pid] = {
            "ok": daily["ok"],
            "state": daily["state"],
            "summary": daily["summary"],
            "rewards": [{"label": x["label"], "value": x["value"], "unit": x.get("unit", "")} for x in daily.get("rewards", [])],
            "updated_at": iso_bj(now),
        }
    hist_days[today] = today_hist
    # 数据每 3 天自动清理：只保留最近 3 天（今天 / 昨天 / 前天），前第三天及更早的删掉，不长期保存
    hist_days = {k: hist_days[k] for k in sorted(hist_days.keys()) if k >= cutoff}
    history_out = {"version": 1, "updated_at": iso_bj(now), "days": hist_days,
                   "keep_days": KEEP_DAYS, "cutoff": cutoff}
    try:
        os.makedirs(os.path.dirname(os.path.abspath(args.history)), exist_ok=True)
        with open(args.history, "w", encoding="utf-8") as fh:
            json.dump(history_out, fh, ensure_ascii=False, indent=1)
    except OSError as exc:
        print("history write failed: %s" % exc, file=sys.stderr)

    def lookup(pid: str, date: str):
        if pid == "doubao":
            rec = db_days.get(date)
            if isinstance(rec, dict):
                return {"state": doubao_state(rec), "summary": doubao_summary(rec)}
        if pid == "douyin":
            rec = dy_days.get(date)
            if isinstance(rec, dict):
                gs = build_douyin_groups(
                    rec.get("friends") if isinstance(rec.get("friends"), list) else [],
                    _douyin_prev_friends(dy_days, date),
                )
                return {"state": douyin_state(rec), "summary": _douyin_groups_summary(gs) or str(rec.get("summary") or "")}
        rec = (hist_days.get(date) or {}).get(pid)
        if isinstance(rec, dict):
            st = norm_state(rec)
            if st:
                return {"state": st, "summary": str(rec.get("summary") or "")}
        return None

    # 6) 凭据到期提醒（仅在 7 天内时提示）
    secret_updated: dict = {}
    try:
        sec = api(token, "/repos/%s/actions/secrets" % repo)
        secret_updated = {s["name"]: s["updated_at"] for s in sec.get("secrets", [])}
    except Exception:
        secret_updated = {}

    platforms_out = []
    all_alerts = []
    summary_counts = {"ok": 0, "issue": 0, "pending": 0}
    y_ok = 0
    y_issue = 0

    for meta in PLATFORMS:
        pid = meta["id"]
        daily, run_info = daily_map[pid]
        t_state = daily["state"]
        y_rec = lookup(pid, yday)
        y_state = y_rec["state"] if y_rec else None
        y_sum = y_rec["summary"] if y_rec else ""
        if y_state == "ok":
            y_ok += 1
        elif y_state in ("warn", "fail"):
            y_issue += 1
        if t_state == "ok":
            summary_counts["ok"] += 1
        elif t_state in ("warn", "fail"):
            summary_counts["issue"] += 1
        else:
            summary_counts["pending"] += 1

        compare = build_compare(t_state, y_state)
        y_detail = build_yesterday_detail(pid, yday, y_state, y_sum, dy_days, db_days, hist_days)
        days_strip = []
        for d in dates3:
            if d == today:
                st = t_state
            else:
                rec = lookup(pid, d)
                st = rec["state"] if rec else None
            days_strip.append({
                "date": d, "short": d[5:], "state": st or "none",
                "label": STATE_LABEL.get(st, "无记录"), "is_today": d == today,
                "future": d > today,
            })

        p_alerts = []
        fix = meta["fix"]
        run_url = daily.get("run_url")
        if t_state == "fail":
            p_alerts.append({
                "level": "danger",
                "title": "今日自动续火失败" if pid == "douyin" else "今日签到失败",
                "detail": "；".join(daily["failures"]) or daily["summary"],
                "fix": fix, "run_url": run_url,
            })
        elif t_state == "warn":
            p_alerts.append({
                "level": "warn",
                "title": "火花已断 / 需关注" if pid == "douyin" else "今日部分失败",
                "detail": "；".join(daily["failures"]) or daily["summary"],
                "fix": fix, "run_url": run_url,
            })
        # 凭据 7 天内到期提醒
        up = secret_updated.get(meta["credential_name"]) if meta["credential_name"] else None
        if up and meta["credential_ttl"]:
            try:
                age = (now - parse_iso(up)).total_seconds() / 86400.0
                remain = meta["credential_ttl"] - age
                if remain <= 7:
                    p_alerts.append({
                        "level": "warn" if remain > 0 else "danger",
                        "title": "凭据%s" % ("已过期" if remain <= 0 else "即将到期（约 %.0f 天）" % remain),
                        "detail": "%s 上次更新于 %s。" % (meta["credential_name"], up[:10]),
                        "fix": meta["credential_note"], "run_url": None,
                    })
            except Exception:
                pass

        for a in p_alerts:
            all_alerts.append(dict(a, platform=meta["name"]))

        if pid == "doubao":
            log_url = None
            footer = "本机计划任务 08:00 · 日志 checkin.log"
        else:
            log_url = (run_info or {}).get("url") or run_url
            if run_info:
                dur = run_info.get("duration_s")
                footer = "最近运行 %s" % run_info.get("time", "")
                if dur is not None:
                    footer += " · 耗时 %s" % (("%d 分 %d 秒" % (dur // 60, dur % 60)) if dur >= 60 else "%d 秒" % dur)
            else:
                footer = "今日暂无运行记录"

        platforms_out.append({
            "id": pid,
            "name": meta["name"],
            "emoji": meta["emoji"],
            "subtitle": meta["subtitle"],
            "today_state": t_state,
            "today_text": TODAY_TEXT.get(t_state, t_state),
            "today": daily,
            "yesterday": {"date": yday, "state": y_state, "label": STATE_LABEL.get(y_state, "无记录"),
                          "summary": y_sum, "detail": y_detail},
            "compare": compare,
            "schedule_text": meta["schedule_text"],
            "next_run_at": next_run(meta["schedule_points"], now),
            "days": days_strip,
            "alerts": p_alerts,
            "wf_url": (wf_meta.get(meta["workflow_file"]) or {}).get("url"),
            "log_url": log_url,
            "footer": footer,
        })

    order = {"danger": 0, "warn": 1}
    all_alerts.sort(key=lambda a: order.get(a.get("level"), 9))

    status = {
        "schema": 2,
        "generated_at": iso_bj(now),
        "generated_at_iso": now.isoformat(),
        "repo": repo,
        "repo_url": "https://github.com/" + repo,
        "today": today,
        "yesterday": yday,
        "summary": {
            "total": len(platforms_out),
            "today_ok": summary_counts["ok"],
            "today_issue": summary_counts["issue"],
            "today_pending": summary_counts["pending"],
            "yesterday_ok": y_ok,
            "yesterday_issue": y_issue,
            "alerts_danger": sum(1 for a in all_alerts if a["level"] == "danger"),
            "alerts_warn": sum(1 for a in all_alerts if a["level"] == "warn"),
        },
        "alerts": all_alerts,
        "platforms": platforms_out,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(status, fh, ensure_ascii=False, indent=2)
    print("status written:", args.out, "| today ok/issue/pending: %d/%d/%d | alerts: %d" % (
        summary_counts["ok"], summary_counts["issue"], summary_counts["pending"], len(all_alerts)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
