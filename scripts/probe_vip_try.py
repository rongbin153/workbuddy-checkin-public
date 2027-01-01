#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第四轮探针：实测听歌/分享/福利券/浏览类成长值任务能否通过接口推进（只推进，不领奖）。"""
import json
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount, _AegisSession, _weapi_encrypt  # noqa: E402

ORIGIN = "https://music.163.com"
IOS_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_6_1 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) Mobile/15E148 CloudMusic/0.1.1 NeteaseMusic/9.4.95")

TASKS_WANTED = [
    ("vip_growth_startUp", 9155501, "开机启动图"),
    ("vip_growth_view_activity_page", 16212254, "AI调音大师"),
    ("vip_growth_view_activity_page", 17158255, "小红书会员"),
    ("vip_growth_view_activity_page", 17133250, "小红书装扮bot"),
    ("vip_growth_view_activity_page", 16309251, "云贝中心"),
    ("vip_growth_benefit", 5044010, "福利券"),
    ("vip_growth_share_specific_song", 16289256, "分享单曲"),
]


def post_weapi(acc, url, payload, headers=None):
    form = _weapi_encrypt(payload)
    h = {"Cookie": acc.cookie, "Referer": ORIGIN + "/", "Origin": ORIGIN, "User-Agent": IOS_UA}
    if headers:
        h.update(headers)
    try:
        resp = acc.session.post(url, data=form, headers=h, timeout=30)
        try:
            return resp.json()
        except Exception:  # noqa: BLE001
            return {"http": resp.status_code, "text": resp.text[:160]}
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__}


def task_rows(acc):
    body = acc.call("POST", "/vip/tasks/v1", soft=True, quiet=True, json={"id": acc.uid}) or {}
    rows = []
    for item in body.get("data") or []:
        basic = item.get("basicMissionDTO") or {}
        stages = item.get("stageProgressDTOS") or []
        stage = stages[0] if stages and isinstance(stages[0], dict) else {}
        try:
            schema = json.loads(basic.get("schemaContent") or "{}")
        except Exception:  # noqa: BLE001
            schema = {}
        rows.append({
            "action": basic.get("actionType"), "name": basic.get("name"),
            "missionId": basic.get("missionId"), "status": item.get("missionStatus"),
            "rate": item.get("progressRate"), "total": item.get("totalCompleteNum"),
            "stage": stage.get("stageStatus"), "worth": stage.get("worth"),
            "jump": schema.get("jumpUrl") or "",
        })
    return rows


def show(acc, tag):
    growth, today = acc._vip_meta()
    print("### %s growth=%s today=%s" % (tag, growth, today))
    for row in task_rows(acc):
        print("  [%s] %s mid=%s status=%s rate=%s/%s stage=%s worth=%s" % (
            row["name"], row["action"], row["missionId"], row["status"],
            row["rate"], row["total"], row["stage"], row["worth"]))


def pick_songs(acc, n=3):
    payload = acc.call("GET", "/playlist/track/all", query_cookie=True, soft=True, quiet=True,
                       label="任务歌单", params={"id": "8402996200", "limit": "30"})
    songs = payload.get("songs") or []
    out = []
    for song in songs[:n]:
        alb = song.get("al") or song.get("album") or {}
        out.append((int(song["id"]), int(alb.get("id") or 0), int((song.get("dt") or 180000) // 1000)))
    return out


def eapi(acc, path, payload, label):
    form = dict(payload)
    form.setdefault("header", "{}")
    form.setdefault("deviceId", acc._device_id())
    form.setdefault("os", "android")
    form.setdefault("verifyId", 1)
    form["e_r"] = True
    resp = acc._task_eapi(path, form, quiet=True, label=label)
    code = resp.get("code") if isinstance(resp, dict) else None
    data = resp.get("data") if isinstance(resp, dict) else None
    msg = resp.get("message") if isinstance(resp, dict) else None
    print("  eapi %s -> code=%s data=%s msg=%s" % (label, code, str(data)[:80], str(msg)[:60]))
    return resp


def try_listen(acc):
    print("## listen")
    songs = pick_songs(acc, 3)
    print("  songs:", songs)
    for sid, aid, dt in songs:
        eapi(acc, "/vipmall/interest/trialsong/listen",
             {"songId": str(sid), "albumId": str(aid), "scene": 31}, "听歌上报 %s" % sid)
        eapi(acc, "/vipactivity/app/refill/card/listen/info",
             {"bizExtend": json.dumps({"songId": str(sid)}, separators=(",", ":")),
              "resourceId": "%s_%d" % (sid, int(time.time())), "incrAmount": dt}, "听歌时长 %s" % sid)
        time.sleep(0.5)


def try_share(acc):
    print("## share")
    songs = pick_songs(acc, 1)
    if not songs:
        print("  no song")
        return
    sid = songs[0][0]
    for channel in ("wxsession", "copylink"):
        resp = eapi(acc, "/music/song/share/trigger",
                    {"songId": str(sid), "channel": channel}, "分享触发 %s" % channel)
        if isinstance(resp, dict) and resp.get("code") in (200, 0) and resp.get("data"):
            break
    aegis = _AegisSession(acc)
    try:
        r = aegis.call("/music/song/share/trigger",
                       {"header": "{}", "e_r": "true", "songId": str(sid), "channel": "wxsession"})
        print("  xeapi share -> code=%s data=%s msg=%s" % (
            r.get("code"), str(r.get("data"))[:60], str(r.get("message"))[:60]))
    except Exception as exc:  # noqa: BLE001
        print("  xeapi share failed:", type(exc).__name__, str(exc)[:100])


def try_benefit(acc):
    print("## benefit")
    lst = eapi(acc, "/vipnewcenter/app/benefitcenter/benefits/category/list",
               {"category": "1291816"}, "福利券列表")
    data = lst.get("data") if isinstance(lst, dict) else None
    if isinstance(data, list):
        print("  benefits:", [(b.get("id"), b.get("name"), b.get("benefitGet")) for b in data[:6] if isinstance(b, dict)])
        target = next((b for b in data if isinstance(b, dict) and not b.get("benefitGet") and b.get("id")), None)
        if target:
            get = eapi(acc, "/vipcenter/benefits/get", {"id": str(target["id"])}, "领券 %s" % target.get("name"))
            print("  benefit get result:", str(get.get("result"))[:100])
    else:
        print("  no benefit list:", str(lst)[:200])


def page_codes(jump):
    codes = []
    parsed = urllib.parse.urlparse(jump)
    q = urllib.parse.parse_qs(parsed.query)
    for key in ("component", "route"):
        val = (q.get(key) or [""])[0]
        if val:
            cleaned = val.replace("-", "_")
            for item in ("music_vip_" + cleaned, cleaned, "music_vip_" + val, val):
                if item not in codes:
                    codes.append(item)
    if len(codes) > 4:
        codes = codes[:4]
    if not codes:
        last = parsed.path.rsplit("/", 1)[-1]
        if last:
            codes = ["music_vip_" + last, last]
    if not codes:
        codes = ["music_vip_sound_effect_detail"]
    return codes


def view_report(acc, action, task_id, task_type, view_ms, jump_url, task_business, resource_type, code):
    data = {
        "actionType": action, "time": int(time.time() * 1000), "taskId": str(task_id),
        "taskType": int(task_type), "viewTime": int(view_ms), "jumpUrl": jump_url,
        "taskBusiness": task_business, "resourceType": resource_type, "pageCode": code,
    }
    webkit = json.dumps({"webViewId": "1800000001", "href": jump_url.replace("/", "\\/"), "newebkit": 1},
                        separators=(",", ":"))
    payload = {"data": json.dumps(data, ensure_ascii=False, separators=(",", ":"))}
    return post_weapi(acc, "https://interface.music.163.com/weapi/middle/page/view/report", payload,
                      headers={"netease_webkit_context": webkit})


def build_views(rows):
    out = []
    by_mid = {int(r["missionId"]): r for r in rows if r.get("missionId")}
    for action, mid, label in TASKS_WANTED:
        row = by_mid.get(mid) or next((r for r in rows if r.get("action") == action), None)
        if not row:
            print("  skip(no task):", label)
            continue
        if row["status"] == 100:
            print("  skip(done):", label)
            continue
        jump = row["jump"]
        parsed = urllib.parse.urlparse(jump)
        q = urllib.parse.parse_qs(parsed.query)
        task_id = (q.get("view_task_id") or q.get("taskId") or [str(mid)])[0]
        view_time = int((q.get("view_time") or ["15"])[0])
        business = (q.get("view_task_business") or ["music.vip_growth"])[0]
        if action == "vip_growth_startUp":
            sep = "&" if "?" in jump else "?"
            jump = jump + sep + "view_task_id=%s&view_task_business=music.vip_growth&view_time=15" % mid
            business = "music.vip_growth"
        if action == "vip_growth_benefit" and "view_task_id" not in jump:
            jump = jump + "&view_task_id=%s&view_task_business=music.vip_growth&view_time=15" % mid
            business = "music.vip_growth"
        out.append({"label": label, "mid": mid, "action": action, "task_id": task_id, "view_time": view_time,
                    "jump": jump, "business": business, "codes": page_codes(jump)})
    return out


def try_views(acc, rows):
    print("## views")
    views = build_views(rows)
    for v in views:
        print("  plan %s mid=%s taskId=%s view=%ss codes=%s" % (
            v["label"], v["mid"], v["task_id"], v["view_time"], v["codes"]))
        for code in v["codes"]:
            for rtype in ("vip_growth", v["business"]):
                r = view_report(acc, "viewStart", v["task_id"], 200, 0, v["jump"], v["business"], rtype, code)
                print("    start %s/%s -> code=%s data=%s" % (code, rtype, r.get("code"), r.get("data")))
                time.sleep(0.3)
    wait = max([int(v["view_time"]) for v in views] or [15]) + 2
    print("  ...等待 %ds 模拟页面停留" % wait)
    time.sleep(wait)
    for v in views:
        for code in v["codes"]:
            for rtype in ("vip_growth", v["business"]):
                r = view_report(acc, "viewEnd", v["task_id"], 200, int(v["view_time"]) * 1000, v["jump"], v["business"], rtype, code)
                print("    end %s/%s -> code=%s data=%s" % (code, rtype, r.get("code"), r.get("data")))
                time.sleep(0.3)


def main():
    accounts = [row for row in split_accounts(env("NETEASE_ACCOUNTS"), 2) if row[0]]
    if not accounts:
        print("no accounts")
        return 1
    cookie, playlist = accounts[0]
    acc = NeteaseAccount(env("NETEASE_API_BASE") or "http://127.0.0.1:3000", cookie, playlist, 1)
    acc.account_info()
    print("uid:", acc.uid)
    show(acc, "基线")

    try_listen(acc)
    try_share(acc)
    try_benefit(acc)

    time.sleep(20)
    show(acc, "听歌/分享/福利券后")

    try_views(acc, task_rows(acc))
    time.sleep(35)
    show(acc, "浏览上报后")

    resp = acc.call("POST", "/vip/growthpoint/getall", soft=True, quiet=True, label="领取")
    print("getall ->", str(resp)[:120])
    time.sleep(4)
    show(acc, "领取后")
    return 0


if __name__ == "__main__":
    sys.exit(main())
