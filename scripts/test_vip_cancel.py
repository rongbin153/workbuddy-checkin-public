#!/usr/bin/env python3
"""实测：已拿 +3 后取消 1 首临时红心，观察任务进度与成长值是否回退/扣回。"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount, VIP_LIKE_ACTION  # noqa: E402

TARGET = 316793
cookie, playlist_id = split_accounts(env("NETEASE_ACCOUNTS"), 2)[0]
acc = NeteaseAccount(env("NETEASE_API_BASE"), cookie, playlist_id, 1)
if not acc.account_info():
    print("login failed")
    sys.exit(0)


def red():
    rows = acc._vip_task_rows()
    return next((r for r in rows if (r.get("basicMissionDTO") or {}).get("actionType") == VIP_LIKE_ACTION), None)


def show(tag):
    r = red() or {}
    st = (r.get("stageProgressDTOS") or [{}])[0]
    growth, today = acc._vip_meta()
    print("[%s] progressRate=%s missionStatus=%s stageStatus=%s userRewardId=%s | growth=%s today=%s" % (
        tag, r.get("progressRate"), r.get("missionStatus"), st.get("stageStatus"),
        st.get("userRewardId") is not None, growth, today), flush=True)


liked = acc._liked_song_ids()
print("liked n=%d has_target=%s" % (len(liked), TARGET in liked), flush=True)
show("取消前")

resp = acc.call("POST", "/song/like", soft=True, quiet=True, label="取消红心",
                json={"trackId": TARGET, "like": "false", "time": "3"})
print("cancel resp=", json.dumps(resp, ensure_ascii=False)[:200], flush=True)
time.sleep(2)
liked = acc._liked_song_ids()
print("after cancel liked n=%d has_target=%s" % (len(liked), TARGET in liked), flush=True)

for i in range(8):
    time.sleep(15)
    show("t+%ds" % (15 * (i + 1)))

for d in acc._vip_growth_details(6):
    print("D|%s|%+d|%s" % (time.strftime("%m-%d %H:%M", time.localtime(d["time"] / 1000)), d["point"], d["descript"]), flush=True)
