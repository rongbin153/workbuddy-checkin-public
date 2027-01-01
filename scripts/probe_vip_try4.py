#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第七轮探针：复刻 01-01 凌晨成功的 scrobble 参数（time=61），对会员雷达歌单 8402996200 上报并长轮询。"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount  # noqa: E402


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


def main():
    accounts = [row for row in split_accounts(env("NETEASE_ACCOUNTS"), 2) if row[0]]
    cookie, playlist = accounts[0]
    acc = NeteaseAccount(env("NETEASE_API_BASE") or "http://127.0.0.1:3000", cookie, playlist, 1)
    acc.account_info()
    show(acc, "基线")
    payload = acc.call("GET", "/playlist/track/all", query_cookie=True, soft=True, quiet=True, label="任务歌单",
                       params={"id": "8402996200", "limit": "10"})
    songs = []
    for song in (payload.get("songs") or [])[:3]:
        songs.append((int(song["id"]), str(song.get("name") or ""), int((song.get("dt") or 180000) // 1000)))
    print("songs:", songs)

    print("## 复刻 scrobble(time=61) + scrobble/v1 + trialsong")
    for sid, name, total in songs:
        params = {"id": str(sid), "sourceid": "8402996200", "time": "61", "name": name, "total": str(total)}
        r = acc.call("GET", "/scrobble/v1", query_cookie=True, soft=True, quiet=True, label="scrobble v1",
                     params=dict(params))
        print("  scrobble/v1", sid, "->", str(r.get("code") if isinstance(r, dict) else r),
              "data=", str(r.get("data") if isinstance(r, dict) else "")[:40])
        r2 = acc.call("GET", "/scrobble", query_cookie=True, soft=True, quiet=True, label="scrobble",
                      params=dict(params))
        print("  scrobble", sid, "->", str(r2.get("code") if isinstance(r2, dict) else r2),
              "data=", str(r2.get("data") if isinstance(r2, dict) else "")[:40])
        form = {"songId": str(sid), "albumId": "28552", "scene": 31, "header": "{}",
                "deviceId": acc._device_id(), "os": "android", "verifyId": 1, "e_r": True}
        r3 = acc._task_eapi("/vipmall/interest/trialsong/listen", form, quiet=True, label="trialsong")
        print("  trialsong", sid, "->", r3.get("code") if isinstance(r3, dict) else r3,
              "data=", (r3.get("data") if isinstance(r3, dict) else None))
        time.sleep(1.0)

    for i in range(6):
        time.sleep(30)
        show(acc, "等待 %ds" % (30 * (i + 1)))
        if (listen_row(acc) or {}).get("status") == 100:
            break
    details = acc._vip_growth_details(10)
    print("details:", [(d["descript"][:16], d["point"], time.strftime("%m-%d %H:%M", time.localtime(d["time"] / 1000))) for d in details])
    return 0


if __name__ == "__main__":
    sys.exit(main())
