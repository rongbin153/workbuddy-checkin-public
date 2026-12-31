#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时探针：核对红心成长值任务（已完成待领取）用什么接口/ID 能领到。"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from checkin.common import env, split_accounts
from checkin.netease import NeteaseAccount


def growth(account: NeteaseAccount) -> int | None:
    payload = account.call("GET", "/vip/growthpoint", query_cookie=True, soft=True, quiet=True)
    try:
        return int(payload["data"]["userLevel"]["growthPoint"])
    except Exception:  # noqa: BLE001
        return None


def show(title: str, payload) -> None:
    text = json.dumps(payload, ensure_ascii=False)[:800]
    print("%s => %s" % (title, text), flush=True)


def main() -> int:
    base = env("NETEASE_API_BASE")
    accounts = [row for row in split_accounts(env("NETEASE_ACCOUNTS"), 2) if row[0]]
    account = NeteaseAccount(base, accounts[0][0], accounts[0][1], 1)
    account.account_info()
    uid = account.uid

    rows = account.call("POST", "/vip/tasks/v1", soft=True, quiet=True, json={"id": uid})
    row = next((r for r in ((rows or {}).get("data") or [])
                if ((r.get("basicMissionDTO") or {}).get("actionType") == "vip_growth_redot_song_add")), None)
    mission_id = (row or {}).get("basicMissionDTO", {}).get("missionId")
    stages = (row or {}).get("stageProgressDTOS") or [{}]
    reward_id = stages[0].get("rewardId") if stages else None
    print("missionId=%s rewardId=%s rate=%s" % (mission_id, reward_id, (row or {}).get("progressRate")), flush=True)
    print("before=%s time=%s" % (growth(account), time.strftime("%H:%M:%S")), flush=True)

    payload = account.call("POST", "/vip/growthpoint/getall", soft=True, quiet=True)
    show("getall", payload)
    after = growth(account)
    print("after getall = %s" % after, flush=True)

    if after == 370 or after is None:
        payload = account.call("POST", "/vip/growthpoint/get", soft=True, quiet=True,
                               json={"ids": str(mission_id)})
        show("get(missionId)", payload)
        after2 = growth(account)
        print("after get(missionId) = %s" % after2, flush=True)
        if after2 == 370 or after2 is None:
            payload = account.call("POST", "/vip/growthpoint/get", soft=True, quiet=True,
                                   json={"ids": str(reward_id)})
            show("get(rewardId)", payload)
            print("after get(rewardId) = %s" % growth(account), flush=True)

    details = account.call("GET", "/vip/growthpoint/details", query_cookie=True, soft=True, quiet=True,
                           params={"limit": 5, "offset": 0})
    print("=== latest details ===", flush=True)
    for item in (((details or {}).get("data") or {}).get("details") or []):
        print("%s | +%s | %s" % (
            time.strftime("%m-%d %H:%M", time.localtime(int(item.get("time", 0)) / 1000)),
            item.get("growthPoint"), item.get("descript")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
