#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时只读探针：核对红心任务执行后成长值/任务列表/红心状态是否变化。"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from checkin.common import env, split_accounts
from checkin.netease import NeteaseAccount

LIKED_TARGETS = [255858, 108640, 108254]


def main() -> int:
    base = env("NETEASE_API_BASE")
    accounts = [row for row in split_accounts(env("NETEASE_ACCOUNTS"), 2) if row[0]]
    if not base or not accounts:
        print("missing env")
        return 1
    account = NeteaseAccount(base, accounts[0][0], accounts[0][1], 1)
    account.account_info()
    uid = account.uid
    print("uid=%s time=%s" % (uid, time.strftime("%Y-%m-%d %H:%M:%S")), flush=True)

    gp = account.call("GET", "/vip/growthpoint", query_cookie=True, soft=True, quiet=True)
    level = ((gp or {}).get("data") or {}).get("userLevel") if isinstance(gp, dict) else None
    print("\n=== growthpoint ===")
    print(json.dumps(level, ensure_ascii=False)[:600], flush=True)

    details = account.call(
        "GET", "/vip/growthpoint/details", query_cookie=True, soft=True, quiet=True,
        params={"limit": 20, "offset": 0},
    )
    print("\n=== details ===")
    for row in (((details or {}).get("data") or {}).get("details") or []):
        print("%s | +%s | %s" % (
            time.strftime("%Y-%m-%d %H:%M", time.localtime(int(row.get("time", 0)) / 1000)),
            row.get("growthPoint"), row.get("descript"),
        ), flush=True)

    rows = account.call("POST", "/vip/tasks/v1", soft=True, quiet=True, json={"id": uid})
    print("\n=== vip tasks ===")
    for row in ((rows or {}).get("data") or []):
        basic = row.get("basicMissionDTO") or {}
        schema = {}
        try:
            schema = json.loads(basic.get("schemaContent") or "{}")
        except Exception:  # noqa: BLE001
            pass
        stages = [
            "%s/%s/%s/%s" % (s.get("worth"), s.get("stageStatus"), s.get("completeNum"), s.get("userRewardId"))
            for s in (row.get("stageProgressDTOS") or []) if isinstance(s, dict)
        ]
        print("- %s | action=%s | status=%s | totalDone=%s | rate=%s | needReceive=%s | stages=%s | btn=%s" % (
            basic.get("name"), basic.get("actionType"), row.get("missionStatus"),
            row.get("totalCompleteNum"), row.get("progressRate"), basic.get("needToReceive"),
            stages, schema.get("taskRewardWaitingReceiveButton") or schema.get("taskInitButton"),
        ), flush=True)

    liked = account.call("GET", "/likelist", query_cookie=True, soft=True, quiet=True,
                         params={"uid": str(uid)})
    ids = set(liked.get("ids") or []) if isinstance(liked, dict) else set()
    print("\n=== liked ===")
    print("liked_count=%s targets_in_liked=%s" % (
        len(ids), {str(x): (x in ids) for x in LIKED_TARGETS}), flush=True)

    songs = account.call("GET", "/song/detail", query_cookie=True, soft=True, quiet=True,
                         params={"ids": ",".join(str(x) for x in LIKED_TARGETS)})
    print("\n=== target songs ===")
    for song in ((songs or {}).get("songs") or []):
        fee = song.get("fee")
        privilege = ((songs or {}).get("privileges") or [])
        priv = next((p for p in privilege if p.get("id") == song.get("id")), {})
        print("%s | %s | fee=%s | st=%s | pl=%s | vip=%s" % (
            song.get("id"), song.get("name"), fee, priv.get("st"), priv.get("pl"), priv.get("fee"),
        ), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
