#!/usr/bin/env python3
"""实测：红心任务达到 3/3 后，检查 progress/list 字段并尝试领取 +3 成长值。"""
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

liked = acc._liked_song_ids()
print("liked n=%d has316793=%s" % (len(liked), 316793 in liked), flush=True)

payload = acc.weapi_post("/weapi/middle/vip/mission/user/progress/list", {}, quiet=True, label="progress")
rows = payload.get("data") if isinstance(payload, dict) else None
print("progress/list code=%s rows=%s" % ((payload or {}).get("code"), len(rows) if isinstance(rows, list) else rows), flush=True)
target = None
if isinstance(rows, list):
    for m in rows:
        if not isinstance(m, dict):
            continue
        b = m.get("basicMissionDTO") or {}
        if b.get("actionType") == VIP_LIKE_ACTION or "红心" in str(b.get("name")):
            target = m
            print("RED_MISSION=", json.dumps(m, ensure_ascii=False)[:2500], flush=True)
    if target is None:
        print("rows sample=", json.dumps(rows[:2], ensure_ascii=False)[:1500], flush=True)

growth, today = acc._vip_meta()
print("before growth=%s today=%s" % (growth, today), flush=True)

if isinstance(target, dict):
    for stage in target.get("stageProgressDTOS") or []:
        print("stage=", json.dumps(stage, ensure_ascii=False)[:600], flush=True)
        if not isinstance(stage, dict):
            continue
        rid, pid = stage.get("userRewardId"), stage.get("userProgressId")
        print("userRewardId=%s userProgressId=%s stageStatus=%s" % (rid, pid, stage.get("stageStatus")), flush=True)
        if rid and pid and stage.get("stageStatus") in (20, 100):
            resp = acc.weapi_post(
                "/weapi/middle/vip/mission/user/reward/receive",
                {"userRewardId": str(rid), "userProgressId": str(pid)},
                quiet=True, label="weapi领取",
            )
            print("weapi receive ->", json.dumps(resp, ensure_ascii=False)[:500], flush=True)

for label, fn in [
    ("getall", lambda: acc.call("POST", "/vip/growthpoint/getall", soft=True, quiet=True, label="getall")),
    ("tasks/v1 after", lambda: None),
]:
    try:
        r = fn()
        if r is not None:
            print(label, "->", json.dumps(r, ensure_ascii=False)[:300], flush=True)
    except Exception as exc:  # noqa: BLE001
        print(label, "err", type(exc).__name__, flush=True)

time.sleep(4)
growth2, today2 = acc._vip_meta()
print("after growth=%s today=%s" % (growth2, today2), flush=True)
for d in acc._vip_growth_details(6):
    print("D|%s|%+d|%s" % (time.strftime("%m-%d %H:%M", time.localtime(d["time"] / 1000)), d["point"], d["descript"]), flush=True)
