#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第九轮探针：拉流（256KB）→真实等待歌曲时长→refill→trialsong，验证听歌任务是否推进。"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount, _weapi_encrypt  # noqa: E402


def listen_row(acc):
    body = acc.call("POST", "/vip/tasks/v1", soft=True, quiet=True, json={"id": acc.uid}) or {}
    for item in body.get("data") or []:
        basic = item.get("basicMissionDTO") or {}
        if basic.get("actionType") == "vip_growth_listen":
            return {"status": item.get("missionStatus"), "rate": item.get("progressRate"),
                    "total": item.get("totalCompleteNum")}
    return {}


def show(acc, tag):
    growth, today = acc._vip_meta()
    print("### %s growth=%s today=%s listen=%s" % (tag, growth, today, listen_row(acc)), flush=True)


def weapi_song_url(acc, sid):
    payload = {"ids": "[%d]" % sid, "level": "standard", "encodeType": "aac", "trialMode": "31"}
    for part in acc.cookie.split(";"):
        if part.strip().startswith("__csrf="):
            payload["csrf_token"] = part.strip().split("=", 1)[1]
    form = _weapi_encrypt(payload)
    headers = {"Cookie": acc.cookie, "Referer": "https://music.163.com/", "Origin": "https://music.163.com",
               "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0 Safari/537.36"}
    resp = acc.session.post("https://music.163.com/weapi/song/enhance/player/url/v1", data=form,
                            headers=headers, timeout=30)
    body = resp.json()
    data = body.get("data") if isinstance(body, dict) else None
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return data[0].get("url") or ""
    return ""


def eapi(acc, path, payload):
    form = dict(payload)
    form.update({"header": "{}", "deviceId": acc._device_id(), "os": "android", "verifyId": 1, "e_r": True})
    return acc._task_eapi(path, form, quiet=True, label="")


def main():
    accounts = [row for row in split_accounts(env("NETEASE_ACCOUNTS"), 2) if row[0]]
    cookie, playlist = accounts[0]
    acc = NeteaseAccount(env("NETEASE_API_BASE") or "http://127.0.0.1:3000", cookie, playlist, 1)
    acc.account_info()
    show(acc, "基线")
    payload = acc.call("GET", "/playlist/track/all", query_cookie=True, soft=True, quiet=True, label="任务歌单",
                       params={"id": "8402996200", "limit": "10"})
    song = (payload.get("songs") or [])[0]
    sid = int(song["id"])
    aid = int((song.get("al") or {}).get("id") or 0)
    dt = int((song.get("dt") or 180000) // 1000)
    print("song:", sid, song.get("name"), "album", aid, "dt", dt, flush=True)
    url = weapi_song_url(acc, sid)
    print("player url:", "YES" if url else "NONE", flush=True)
    if not url:
        return 2
    start = time.time()
    got = 0
    try:
        stream = acc.session.get(url, headers={"Range": "bytes=0-262143"}, timeout=30, stream=True)
        for chunk in stream.iter_content(65536):
            got += len(chunk)
        stream.close()
    except Exception as exc:  # noqa: BLE001
        print("stream fetch error:", type(exc).__name__, flush=True)
    print("fetched bytes:", got, "elapsed %.1fs" % (time.time() - start), flush=True)
    remain = dt - (time.time() - start)
    print("sleep %.1fs (full track duration)" % max(0, remain), flush=True)
    if remain > 0:
        time.sleep(remain)
    start_sec = int(start)
    r1 = eapi(acc, "/vipactivity/app/refill/card/listen/info",
              {"bizExtend": json.dumps({"songId": str(sid)}, separators=(",", ":")),
               "resourceId": "%s_%d" % (sid, start_sec), "incrAmount": dt})
    print("refill after full wait ->", r1.get("code"), r1.get("data"), flush=True)
    r2 = eapi(acc, "/vipmall/interest/trialsong/listen", {"songId": str(sid), "albumId": str(aid), "scene": 31})
    print("trialsong ->", r2.get("code"), r2.get("data"), flush=True)
    for i in range(5):
        time.sleep(30)
        show(acc, "等待 %ds" % (30 * (i + 1)))
        if (listen_row(acc) or {}).get("status") == 100:
            break
    details = acc._vip_growth_details(10)
    print("details:", [(d["descript"][:16], d["point"], time.strftime("%m-%d %H:%M", time.localtime(d["time"] / 1000))) for d in details])
    return 0


if __name__ == "__main__":
    sys.exit(main())
