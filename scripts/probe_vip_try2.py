#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第五轮探针：补齐页面 GET + 正确 pageCode 重试 AI调音/小红书/开机启动图，并试听歌完整上报链路。"""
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
    print("  eapi %s -> code=%s data=%s msg=%s" % (label, code, str(data)[:60], str(msg)[:40]))
    return resp


def webkit_ctx(view_id, url):
    return json.dumps({"webViewId": str(view_id), "href": url.replace("/", "\\/"), "newebkit": 1},
                      separators=(",", ":"))


def view_report(acc, action, task_id, view_ms, jump_url, business, rtype, code, ctx):
    data = {
        "actionType": action, "time": int(time.time() * 1000), "taskId": str(task_id),
        "taskType": 200, "viewTime": int(view_ms), "jumpUrl": jump_url, "taskBusiness": business,
        "resourceType": rtype, "pageCode": code,
    }
    payload = {"data": json.dumps(data, ensure_ascii=False, separators=(",", ":"))}
    return post_weapi(acc, "https://interface.music.163.com/weapi/middle/page/view/report", payload,
                      headers={"netease_webkit_context": ctx})


def get_page(acc, url, ctx):
    if not url.startswith("http"):
        print("  skip GET (non-http):", url[:60])
        return
    try:
        resp = acc.session.get(url, headers={
            "User-Agent": IOS_UA, "Referer": ORIGIN + "/", "netease_webkit_context": ctx,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh-Hans;q=0.9",
        }, timeout=25)
        print("  GET %s -> %s (%d bytes)" % (url.split("?")[0][-40:], resp.status_code, len(resp.content)))
    except Exception as exc:  # noqa: BLE001
        print("  GET failed:", type(exc).__name__)


VIEW_PLANS = [
    # (label, missionId, pageCodes)
    ("AI调音大师", 16212254, ["music_vip_sound_effect_detail", "sound_effect_detail"]),
    ("开机启动图", 9155501, ["music_vip_startuplist", "startuplist", "music_vip_st_startuplist"]),
    ("小红书会员", 17158255, ["music_vip_99024ed9e4b94c6081077d36af42dbfc", "music_vip_yida", "yida"]),
    ("小红书装扮bot", 17133250, ["music_vip_126a5c636cc34a28af6b34aae5907a84", "music_vip_yida", "yida"]),
]


def try_views(acc):
    rows = {int(r["missionId"]): r for r in task_rows(acc) if r.get("missionId")}
    plans = []
    for idx, (label, mid, codes) in enumerate(VIEW_PLANS):
        row = rows.get(mid)
        if not row or row["status"] == 100:
            print("  skip:", label)
            continue
        jump = row["jump"]
        q = urllib.parse.parse_qs(urllib.parse.urlparse(jump).query)
        task_id = (q.get("view_task_id") or q.get("taskId") or [str(mid)])[0]
        view_time = int((q.get("view_time") or ["15"])[0])
        business = (q.get("view_task_business") or ["music.vip_growth"])[0]
        if "view_task_id" not in jump:
            jump = jump + ("&" if "?" in jump else "?") + "view_task_id=%s&view_task_business=music.vip_growth&view_time=15" % mid
        ctx = webkit_ctx(1800000010 + idx, jump)
        plans.append({"label": label, "mid": mid, "task_id": task_id, "view_time": view_time,
                      "business": business, "jump": jump, "codes": codes, "ctx": ctx})
        print("## plan", label, "taskId", task_id, "view", view_time, "codes", codes)
        get_page(acc, jump, ctx)
    for p in plans:
        for code in p["codes"]:
            for rtype in ("vip_growth", p["business"]):
                r = view_report(acc, "viewStart", p["task_id"], 0, p["jump"], p["business"], rtype, code, p["ctx"])
                print("    start", p["label"], code, rtype, "->", r.get("code"), r.get("data"))
                time.sleep(0.3)
    wait = max([p["view_time"] for p in plans] or [15]) + 2
    print("  ...wait %ds" % wait)
    time.sleep(wait)
    for p in plans:
        for code in p["codes"]:
            for rtype in ("vip_growth", p["business"]):
                r = view_report(acc, "viewEnd", p["task_id"], p["view_time"] * 1000, p["jump"], p["business"],
                                rtype, code, p["ctx"])
                print("    end", p["label"], code, rtype, "->", r.get("code"), r.get("data"))
                time.sleep(0.3)


def try_listen(acc):
    print("## listen")
    payload = acc.call("GET", "/playlist/track/all", query_cookie=True, soft=True, quiet=True, label="任务歌单",
                       params={"id": "8402996200", "limit": "10"})
    songs = []
    for song in (payload.get("songs") or [])[:3]:
        alb = song.get("al") or {}
        songs.append((int(song["id"]), int(alb.get("id") or 0), int((song.get("dt") or 180000) // 1000),
                      str(song.get("name") or "")))
    print("  songs:", songs)
    for sid, aid, dt, name in songs:
        urlr = acc.call("GET", "/song/enhance/player/url/v1", query_cookie=True, soft=True, quiet=True,
                        label="播放地址", params={"id": str(sid), "level": "standard", "encodeType": "aac",
                                                  "trialMode": "31"})
        url = ""
        if isinstance(urlr, dict):
            data = urlr.get("data")
            if isinstance(data, list) and data and isinstance(data[0], dict):
                url = data[0].get("url") or ""
        print("  player url", sid, "->", (url[:60] if url else "NONE"), "code=", urlr.get("code") if isinstance(urlr, dict) else "?")
        if url:
            try:
                stream = acc.session.get(url, headers={"Range": "bytes=0-262143"}, timeout=25, stream=True)
                got = 0
                for chunk in stream.iter_content(65536):
                    got += len(chunk)
                    if got >= 262144:
                        break
                stream.close()
                print("  fetched audio bytes:", got)
            except Exception as exc:  # noqa: BLE001
                print("  fetch audio failed:", type(exc).__name__)
        start_sec = int(time.time()) - dt
        eapi(acc, "/vipactivity/app/refill/card/listen/info",
             {"bizExtend": json.dumps({"songId": str(sid)}, separators=(",", ":")),
              "resourceId": "%s_%d" % (sid, start_sec), "incrAmount": dt}, "听歌时长 %s" % sid)
        eapi(acc, "/vipmall/interest/trialsong/listen",
             {"songId": str(sid), "albumId": str(aid), "scene": 31}, "听歌上报 %s" % sid)
        acc.call("GET", "/scrobble", query_cookie=True, soft=True, quiet=True, label="旧scrobble",
                 params={"id": str(sid), "sourceid": "8402996200", "time": str(dt), "name": name, "total": str(dt)})
        time.sleep(1.0)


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
    details = acc._vip_growth_details(8)
    print("growth details:", [(d["descript"][:16], d["point"], time.strftime("%m-%d %H:%M", time.localtime(d["time"] / 1000))) for d in details])
    try_views(acc)
    try_listen(acc)
    time.sleep(45)
    show(acc, "views+listen 后")
    print("details:", [(d["descript"][:16], d["point"]) for d in acc._vip_growth_details(8)])
    return 0


if __name__ == "__main__":
    sys.exit(main())
