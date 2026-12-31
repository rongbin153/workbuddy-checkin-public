#!/usr/bin/env python3
"""只读：打印红心任务当前进度、成长值、流水与红心列表。"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount, VIP_LIKE_ACTION  # noqa: E402

cookie, playlist_id = split_accounts(env("NETEASE_ACCOUNTS"), 2)[0]
acc = NeteaseAccount(env("NETEASE_API_BASE"), cookie, playlist_id, 1)
if not acc.account_info():
    print("login failed")
    sys.exit(0)

rows = acc._vip_task_rows()
print("=== all tasks ===")
for r in rows:
    b = r.get("basicMissionDTO") or {}
    print("T|%s|%s|progressRate=%s|total=%s|status=%s|record=%s|stage=%s" % (
        b.get("name"), b.get("actionType"), r.get("progressRate"), r.get("totalCompleteNum"),
        r.get("missionStatus"), r.get("latestRecordTime"),
        [(s.get("completeNum"), s.get("progressRate"), s.get("stageStatus"), s.get("userRewardId") is not None)
         for s in (r.get("stageProgressDTOS") or [])]))

growth, today = acc._vip_meta()
print("=== growth=%s today=%s" % (growth, today))
for d in acc._vip_growth_details(8):
    print("D|%s|%+d|%s" % (time.strftime("%m-%d %H:%M", time.localtime(d["time"] / 1000)), d["point"], d["descript"]))

liked = acc._liked_song_ids()
print("=== liked n=%d has255858=%s has28283344=%s has316793=%s" % (len(liked), 255858 in liked, 28283344 in liked, 316793 in liked))
red = next((r for r in rows if (r.get("basicMissionDTO") or {}).get("actionType") == VIP_LIKE_ACTION), None)
if red is not None and (red.get("basicMissionDTO") or {}).get("schemaContent"):
    schema = json.loads((red.get("basicMissionDTO") or {}).get("schemaContent") or "{}")
    print("=== red taskTitle=%s" % schema.get("taskTitle"))

pl = acc.call("GET", "/playlist/detail", query_cookie=True, soft=True, quiet=True, label="任务歌单", params={"id": "8402996200"})
plj = (pl or {}).get("playlist") or {}
print("=== playlist trackCount=%s name=%s" % (plj.get("trackCount"), plj.get("name")))
