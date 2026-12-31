#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时探针：核对黑胶会员成长值任务当前状态（只读 + 尝试官方领奖接口）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount, summarize  # noqa: E402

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
    info = acc.account_info()
    print("uid=%s ok=%s" % (acc.uid, bool(info)), flush=True)

    def growth(tag):
        print("%s growth=%s" % (tag, acc._growth_point()), flush=True)

    def task_line(tag):
        row = next(
            (r for r in acc._vip_task_rows()
             if (r.get("basicMissionDTO") or {}).get("actionType") == "vip_growth_redot_song_add"),
            None,
        )
        if row is None:
            print("%s task=missing" % tag, flush=True)
            return
        stages = [
            {
                "stageStatus": s.get("stageStatus"),
                "worth": s.get("worth"),
                "rewardName": s.get("rewardName"),
                "userRewardId": s.get("userRewardId"),
                "userProgressId": s.get("userProgressId"),
            }
            for s in (row.get("stageProgressDTOS") or [])
        ]
        print("%s rate=%s missionStatus=%s needToReceive=%s total=%s stages=%s" % (
            tag, row.get("progressRate"), row.get("missionStatus"),
            (row.get("basicMissionDTO") or {}).get("needToReceive"),
            row.get("totalCompleteNum"), brief(stages, 400)), flush=True)
        return row

    growth("T0")
    row = task_line("T0")

    detail = acc.call(
        "GET", "/vip/growthpoint/details", query_cookie=True, soft=True, quiet=True,
        label="成长值明细", params={"limit": "8", "offset": "0"},
    )
    print("details keys=%s" % list(detail.keys())[:8], flush=True)
    print("details raw=%s" % brief(detail, 900), flush=True)

    liked = acc._liked_song_ids()
    print("liked_total=%d yesterday_three_in_liked=%s" % (
        len(liked), [sid in liked for sid in YESTERDAY_LIKED]), flush=True)
    playlist_id = acc._task_playlist_id(row) if row else "8402996200"
    songs = acc._playlist_song_ids(playlist_id)
    print("playlist=%s songs=%d candidates=%d" % (
        playlist_id, len(songs), len([s for s in songs if s not in liked])), flush=True)

    # 尝试官方批量领取接口（weapi）
    for path in (
        "/weapi/vipnewcenter/app/level/task/reward/getall",
        "/api/vipnewcenter/app/level/task/reward/getall",
    ):
        resp = acc.weapi_post(path, {}, quiet=True, label="官方批量领取")
        print("weapi %s => %s" % (path, brief(resp, 300)), flush=True)
        growth("after " + path)
    resp = acc.call("POST", "/vip/growthpoint/getall", label="getall", soft=True, quiet=True)
    print("api-enhanced getall => %s" % brief(resp, 200), flush=True)
    growth("after getall")

    # 尝试单任务领取（api-enhanced /vip/growthpoint/get）
    if row is not None:
        mid = (row.get("basicMissionDTO") or {}).get("missionId")
        stage = (row.get("stageProgressDTOS") or [{}])[0]
        rid = stage.get("rewardId")
        print("ids missionId=%s rewardId=%s" % (mid, rid), flush=True)
        for label, params in (
            ("missionId", {"missionId": str(mid)}),
            ("rewardId", {"rewardId": str(rid)}),
        ):
            resp = acc.call(
                "GET", "/vip/growthpoint/get", query_cookie=True, soft=True, quiet=True,
                label="单任务领取(%s)" % label, params=params,
            )
            print("get(%s) => %s" % (label, brief(resp, 200)), flush=True)
        growth("after get")

    task_line("T1")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
