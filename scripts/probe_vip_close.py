#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时探针：尝试 eapi 通道核验/领取黑胶会员成长值任务奖励。"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount  # noqa: E402


def brief(obj, n=500):
    try:
        return json.dumps(obj, ensure_ascii=False)[:n]
    except Exception:  # noqa: BLE001
        return str(obj)[:n]


def main():
    base = env("NETEASE_API_BASE")
    rows = [r for r in split_accounts(env("NETEASE_ACCOUNTS"), 2) if r[0]]
    if not base or not rows:
        print("missing config")
        return 1
    acc = NeteaseAccount(base, rows[0][0], rows[0][1], 1)
    acc.account_info()
    dev = acc._device_id()
    print("uid=%s dev=%s.." % (acc.uid, dev[:6]), flush=True)

    def growth(tag):
        print("%s growth=%s" % (tag, acc._growth_point()), flush=True)

    growth("T0")

    basic = acc._task_eapi(
        "/vipnewcenter/app/level/growhpoint/basic",
        {"header": "{}", "deviceId": dev, "os": "android", "verifyId": 1},
        quiet=True, label="eapi growth basic",
    )
    data = basic.get("data") if isinstance(basic, dict) else None
    ul = (data or {}).get("userLevel") if isinstance(data, dict) else None
    if isinstance(ul, dict):
        print("eapi basic code=%s growthPoint=%s ext=%s" % (
            basic.get("code"), ul.get("growthPoint"), brief(ul.get("extJson"), 300)), flush=True)
    else:
        print("eapi basic => %s" % brief(basic, 300), flush=True)

    payloads = [
        ("A-android", {"header": "{}", "deviceId": dev, "os": "android", "verifyId": 1}),
        ("B-ios", {"deviceId": dev, "os": "iOS", "verifyId": 1, "header": "{}", "e_r": True}),
        ("C-empty", {}),
    ]
    for name, payload in payloads:
        resp = acc._task_eapi(
            "/vipnewcenter/app/level/task/reward/getall", payload,
            quiet=True, label="eapi reward getall " + name,
        )
        print("eapi getall[%s] => %s" % (name, brief(resp, 260)), flush=True)
        growth("after eapi getall " + name)

    # 再试 eapi 任务列表看红心任务状态
    tl = acc._task_eapi(
        "/vipnewcenter/app/level/task/list",
        {"header": "{}", "deviceId": dev, "os": "android", "verifyId": 1},
        quiet=True, label="eapi task list",
    )
    rows_t = tl.get("data") if isinstance(tl, dict) else None
    print("eapi task list code=%s type=%s" % (
        tl.get("code") if isinstance(tl, dict) else "?", type(rows_t).__name__), flush=True)
    items = rows_t if isinstance(rows_t, list) else []
    flat = []
    for seq in items:
        if isinstance(seq, dict) and isinstance(seq.get("taskItems"), list):
            flat.extend(seq["taskItems"])
    for it in flat:
        nm = str(it.get("name") or "")
        if "红心" in nm:
            print("eapi redot item => %s" % brief(it, 500), flush=True)
    print("eapi flat=%d sample=%s" % (len(flat), [str(i.get("name"))[:10] for i in flat[:10]]), flush=True)

    row = next(
        (r for r in acc._vip_task_rows()
         if (r.get("basicMissionDTO") or {}).get("actionType") == "vip_growth_redot_song_add"),
        None,
    )
    if row:
        print("v1 redot rate=%s status=%s stages=%s" % (
            row.get("progressRate"), row.get("missionStatus"),
            brief([{"s": s.get("stageStatus"), "w": s.get("worth"),
                    "rid": s.get("userRewardId"), "pid": s.get("userProgressId")}
                   for s in (row.get("stageProgressDTOS") or [])], 300)), flush=True)
    time.sleep(1)
    growth("T1")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
