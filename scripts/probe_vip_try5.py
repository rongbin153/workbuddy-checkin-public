#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第八轮探针：完整播放链路验证——拉流下载→等满歌曲时长→refill→trialsong listen，轮询任务进度。"""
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
    print("### %s growth=%s today=%s listen=%s" % (tag, growth, today, listen_row(acc)))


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
    print("song:", sid, song.get("name"), "album", aid, "dt", dt)
    url = weapi_song_url(acc, sid)
    print("player url:", "YES" if url else "NONE")
    if not url:
        return 2
    start = time.time()
    got = 0
    stream = acc.session.get(url, headers={"Range": "bytes=0-"}, timeout=60, stream=True)
    for chunk in stream.iter_content(65536):
        got += len(chunk)
    stream.close()
    print("downloaded bytes:", got, "in %.1fs" % (time.time() - start))
    remain = dt - (time.time() - start)
    print("sleep remaining %.1fs to finish full playback" % max(0, remain))
    if remain > 0:
        time.sleep(remain)
    start_sec = int(start)
    form = {"bizExtend": json.dumps({"songId": str(sid)}, separators=(",", ":")),
            "resourceId": "%s_%d" % (sid, start_sec), "incrAmount": dt, "header": "{}",
            "deviceId": acc._device_id(), "os": "android", "verifyId": 1, "e_r": True}
    r1 = acc._task_eapi("/vipactivity/app/refill/card/listen/info", form, quiet=True, label="refill")
    print("refill ->", r1.get("code"), r1.get("data"))
    form2 = {"songId": str(sid), "albumId": str(aid), "scene": 31, "header": "{}",
             "deviceId": acc._device_id(), "os": "android", "verifyId": 1, "e_r": True}
    r2 = acc._task_eapi("/vipmall/interest/trialsong/listen", form2, quiet=True, label="trialsong")
    print("trialsong ->", r2.get("code"), r2.get("data"))
    for i in range(6):
        time.sleep(30)
        show(acc, "等待 %ds" % (30 * (i + 1)))
        if (listen_row(acc) or {}).get("status") == 100:
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
