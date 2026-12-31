#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时探针：用 weapi 核对新版会员成长任务阶段状态并尝试领取。"""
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


def main() -> int:
    base = env("NETEASE_API_BASE")
    accounts = [row for row in split_accounts(env("NETEASE_ACCOUNTS"), 2) if row[0]]
    account = NeteaseAccount(base, accounts[0][0], accounts[0][1], 1)
    account.account_info()

    print("before=%s" % growth(account), flush=True)
    payload = account.weapi_post("/weapi/middle/vip/mission/user/progress/list", {}, quiet=True, label="weapi任务")
    print("weapi code=%s msg=%s" % (payload.get("code"), payload.get("message")), flush=True)
    for mission in (payload.get("data") or []):
        if not isinstance(mission, dict):
            continue
        basic = mission.get("basicMissionDTO") or {}
        for stage in (mission.get("stageProgressDTOS") or []):
            if not isinstance(stage, dict):
                continue
            print("- %s | rate=%s | stageStatus=%s | worth=%s | userRewardId=%s | userProgressId=%s" % (
                basic.get("name"), mission.get("progressRate"), stage.get("stageStatus"),
                stage.get("worth"), stage.get("userRewardId"), stage.get("userProgressId")), flush=True)

    account.vip_mission_reward()
    print("notes=%s" % account.notes, flush=True)
    print("after=%s time=%s" % (growth(account), time.strftime("%H:%M:%S")), flush=True)
    details = account.call("GET", "/vip/growthpoint/details", query_cookie=True, soft=True, quiet=True,
                           params={"limit": 5, "offset": 0})
    for item in (((details or {}).get("data") or {}).get("details") or []):
        print("%s | +%s | %s" % (
            time.strftime("%m-%d %H:%M", time.localtime(int(item.get("time", 0)) / 1000)),
            item.get("growthPoint"), item.get("descript")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
