#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第六轮探针：只测「每日听3首VIP歌曲」——拉播放地址→拉流→trialsong listen，并长时间轮询任务进度。"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount, _cn_date, _weapi_encrypt  # noqa: E402


def listen_row(acc):
    body = acc.call("POST", "/vip/tasks/v1", soft=True, quiet=True, json={"id": acc.uid}) or {}
    for item in body.get("data") or []:
        basic = item.get("basicMissionDTO") or {}
        if basic.get("actionType") == "vip_growth_listen":
            stages = item.get("stageProgressDTOS") or []
            return {
                "status": item.get("missionStatus"), "rate": item.get("progressRate"),
                "total": item.get("totalCompleteNum"), "stages": len(stages),
                "stage_status": [s.get("stageStatus") for s in stages],
                "reward_cnt": [s.get("rewardCount") for s in stages],
            }
    return {}


def show(acc, tag):
    growth, today = acc._vip_meta()
    print("### %s growth=%s today=%s listen=%s" % (tag, growth, today, listen_row(acc)))
    details = acc._vip_growth_details(6)
    print("    details:", [(d["descript"][:14], d["point"]) for d in details])


def weapi_song_url(acc, sid):
    payload = {"ids": "[%d]" % sid, "level": "standard", "encodeType": "aac", "trialMode": "31"}
    csrf = ""
    for part in acc.cookie.split(";"):
        if part.strip().startswith("__csrf="):
            csrf = part.strip().split("=", 1)[1]
    if csrf:
        payload["csrf_token"] = csrf
    form = _weapi_encrypt(payload)
    headers = {"Cookie": acc.cookie, "Referer": "https://music.163.com/", "Origin": "https://music.163.com",
               "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0 Safari/537.36"}
    try:
        resp = acc.session.post("https://music.163.com/weapi/song/enhance/player/url/v1", data=form,
                                headers=headers, timeout=30)
        body = resp.json()
    except Exception as exc:  # noqa: BLE001
        print("  weapi player url failed:", type(exc).__name__)
        return ""
    data = body.get("data") if isinstance(body, dict) else None
    url = ""
    if isinstance(data, list) and data and isinstance(data[0], dict):
        url = data[0].get("url") or ""
    print("  player url", sid, "code=%s url=%s" % (body.get("code") if isinstance(body, dict) else "?", "YES" if url else "NONE"))
    return url


def eapi(acc, path, payload, label):
    form = dict(payload)
    form.setdefault("header", "{}")
    form.setdefault("deviceId", acc._device_id())
    form.setdefault("os", "android")
    form.setdefault("verifyId", 1)
    form["e_r"] = True
    resp = acc._task_eapi(path, form, quiet=True, label=label)
    print("  eapi %s -> code=%s data=%s" % (label, resp.get("code") if isinstance(resp, dict) else "?",
                                             resp.get("data") if isinstance(resp, dict) else "?"))
    return resp


def main():
    accounts = [row for row in split_accounts(env("NETEASE_ACCOUNTS"), 2) if row[0]]
    if not accounts:
        print("no accounts")
        return 1
    cookie, playlist = accounts[0]
    acc = NeteaseAccount(env("NETEASE_API_BASE") or "http://127.0.0.1:3000", cookie, playlist, 1)
    acc.account_info()
    show(acc, "基线")
    if (listen_row(acc) or {}).get("status") == 100 and False:
        print("already done")
        return 0

    payload = acc.call("GET", "/playlist/track/all", query_cookie=True, soft=True, quiet=True, label="任务歌单",
                       params={"id": "8402996200", "limit": "10"})
    songs = []
    for song in (payload.get("songs") or [])[:3]:
        alb = song.get("al") or {}
        songs.append((int(song["id"]), int(alb.get("id") or 0), int((song.get("dt") or 180000) // 1000),
                      str(song.get("name") or "")))
    print("songs:", songs)

    print("## step A: player url + 拉流 + trialsong listen(scene 31)")
    for sid, aid, dt, name in songs:
        url = weapi_song_url(acc, sid)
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
        eapi(acc, "/vipmall/interest/trialsong/listen", {"songId": str(sid), "albumId": str(aid), "scene": 31},
             "trialsong listen %s" % sid)
        time.sleep(1.0)

    for i in range(4):
        time.sleep(30)
        show(acc, "A 后等待 %ds" % (30 * (i + 1)))
        if (listen_row(acc) or {}).get("status") == 100:
            break

    print("## step B: refill card listen info（start=now-dt）")
    for sid, aid, dt, name in songs:
        start_sec = int(time.time()) - dt
        eapi(acc, "/vipactivity/app/refill/card/listen/info",
             {"bizExtend": json.dumps({"songId": str(sid)}, separators=(",", ":")),
              "resourceId": "%s_%d" % (sid, start_sec), "incrAmount": dt}, "refill listen %s" % sid)
        time.sleep(1.0)
    for i in range(2):
        time.sleep(30)
        show(acc, "B 后等待 %ds" % (30 * (i + 1)))
        if (listen_row(acc) or {}).get("status") == 100:
            break

    print("## step C: /scrobble/v1 + /scrobble (旧接口)")
    for sid, aid, dt, name in songs:
        params = {"id": str(sid), "sourceid": "8402996200", "time": str(dt), "name": name, "total": str(dt)}
        r1 = acc.call("GET", "/scrobble/v1", query_cookie=True, soft=True, quiet=True, label="scrobble v1 %s" % sid,
                      params=dict(params))
        print("  scrobble/v1", sid, "->", str(r1)[:80])
        r2 = acc.call("GET", "/scrobble", query_cookie=True, soft=True, quiet=True, label="scrobble %s" % sid,
                      params=dict(params))
        print("  scrobble", sid, "->", str(r2)[:80])
        time.sleep(0.8)
    for i in range(2):
        time.sleep(30)
        show(acc, "C 后等待 %ds" % (30 * (i + 1)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
