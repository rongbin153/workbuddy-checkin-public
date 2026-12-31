#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时探针：核对黑胶会员成长值任务当前状态（只读 + 尝试领奖接口）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount  # noqa: E402

YESTERDAY_LIKED = (255858, 108640, 108254)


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
    print("uid=%s" % acc.uid, flush=True)

    def growth(tag):
        print("%s growth=%s" % (tag, acc._growth_point()), flush=True)

    growth("T0")

    # 旧版任务列表（/vip/tasks -> weapi level/task/list）
    old = acc.call("GET", "/vip/tasks", query_cookie=True, soft=True, quiet=True, label="旧任务列表")
    tasks = old.get("data") if isinstance(old, dict) else None
    print("old tasks type=%s keys=%s" % (type(tasks).__name__, list(old.keys())[:8]), flush=True)
    flat = []
    if isinstance(tasks, list):
        for seq in tasks:
            if isinstance(seq, dict) and isinstance(seq.get("taskItems"), list):
                flat.extend(seq["taskItems"])
            elif isinstance(seq, dict):
                flat.append(seq)
    elif isinstance(tasks, dict):
        for key in ("taskList", "list", "tasks"):
            val = tasks.get(key)
            if isinstance(val, list):
                flat.extend([v for v in val if isinstance(v, dict)])
    for item in flat:
        name = str(item.get("name") or "")
        if "红心" in name or "会员单曲" in name:
            print("old item => %s" % brief(item, 600), flush=True)
    print("old flat count=%d names=%s" % (len(flat), [str(i.get("name"))[:12] for i in flat[:12]]), flush=True)
    all_unget = []
    for seq in (tasks if isinstance(tasks, list) else []):
        if isinstance(seq, dict) and isinstance(seq.get("taskItems"), list):
            for it in seq["taskItems"]:
                u = it.get("unGetIds")
                if u:
                    all_unget.append((it.get("name"), u))
    print("old unGetIds=%s" % brief(all_unget, 500), flush=True)
    if isinstance(tasks, dict):
        print("old top unGetIds=%s" % brief(tasks.get("unGetIds"), 300), flush=True)

    # 尝试领取：taskIds=missionId
    for ids_value in ("5045011",):
        resp = acc.call(
            "GET", "/vip/growthpoint/get", query_cookie=True, soft=True, quiet=True,
            label="growthpoint/get", params={"ids": ids_value},
        )
        print("get ids=%s => %s" % (ids_value, brief(resp, 300)), flush=True)
        growth("after get ids=" + ids_value)

    # weapi 直连 reward/get
    resp = acc.weapi_post(
        "/weapi/vipnewcenter/app/level/task/reward/get", {"taskIds": "5045011"},
        quiet=True, label="reward/get",
    )
    print("weapi reward/get => %s" % brief(resp, 300), flush=True)
    growth("after reward/get")

    # 再看一次新版任务状态
    row = next(
        (r for r in acc._vip_task_rows()
         if (r.get("basicMissionDTO") or {}).get("actionType") == "vip_growth_redot_song_add"),
        None,
    )
    if row:
        stages = [
            {"stageStatus": s.get("stageStatus"), "worth": s.get("worth"),
             "userRewardId": s.get("userRewardId"), "userProgressId": s.get("userProgressId")}
            for s in (row.get("stageProgressDTOS") or [])
        ]
        print("T1 rate=%s missionStatus=%s stages=%s" % (
            row.get("progressRate"), row.get("missionStatus"), brief(stages, 300)), flush=True)

    # 昨日三首现状：是否红心 + 歌曲名/是否 VIP
    liked = acc._liked_song_ids()
    print("yesterday_three_in_liked=%s" % [sid in liked for sid in YESTERDAY_LIKED], flush=True)
    for sid in YESTERDAY_LIKED:
        detail = acc.call(
            "GET", "/song/detail", query_cookie=True, soft=True, quiet=True,
            label="歌曲详情", params={"ids": str(sid)},
        )
        songs = detail.get("songs") if isinstance(detail, dict) else None
        if songs:
            song = songs[0]
            fee = song.get("fee")
            print("song %s name=%s fee=%s vip=%s" % (
                sid, song.get("name"), fee,
                fee in (1, 4) or bool((song.get("privilege") or {}).get("vip", False))), flush=True)
        else:
            print("song %s detail unavailable" % sid, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
