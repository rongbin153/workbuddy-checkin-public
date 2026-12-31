#!/usr/bin/env python3
"""只读探针：核对黑胶会员「红心3首VIP单曲」任务真实进度与歌曲 VIP 属性。

不写任何数据、不改状态文件；仅打印任务字段、红心列表、歌曲 fee/privilege、成长值流水。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount, VIP_LIKE_ACTION  # noqa: E402


def song_flags(acc: NeteaseAccount, ids: list[int]) -> dict[int, dict]:
    """批量查歌曲 fee / privilege.fee / st / 名称。"""
    out: dict[int, dict] = {}
    if not ids:
        return out
    for start in range(0, len(ids), 30):
        chunk = ids[start:start + 30]
        payload = acc.call(
            "GET", "/song/detail", query_cookie=True, soft=True, quiet=True,
            label="歌曲详情", params={"ids": ",".join(str(i) for i in chunk)},
        )
        priv = {}
        if isinstance(payload, dict) and isinstance(payload.get("privileges"), list):
            for p in payload["privileges"]:
                if isinstance(p, dict) and p.get("id"):
                    priv[int(p["id"])] = p
        songs = payload.get("songs") if isinstance(payload, dict) else None
        for s in songs or []:
            if not isinstance(s, dict) or not s.get("id"):
                continue
            sid = int(s["id"])
            p = priv.get(sid) or {}
            out[sid] = {
                "name": s.get("name"),
                "fee": s.get("fee"),
                "priv_fee": p.get("fee"),
                "st": p.get("st"),
                "pl": p.get("pl"),
                "ar": ",".join(a.get("name", "") for a in (s.get("ar") or [])[:2]),
            }
    return out


def main() -> None:
    base = env("NETEASE_API_BASE")
    accounts = split_accounts(env("NETEASE_ACCOUNTS"), 2)
    cookie, playlist_id = accounts[0]
    acc = NeteaseAccount(base, cookie, playlist_id, 1)
    if not acc.account_info():
        print("login failed")
        return
    print("uid=", acc.uid)

    rows = acc._vip_task_rows()
    print("=== tasks total=%d" % len(rows))
    for row in rows:
        b = row.get("basicMissionDTO") or {}
        st = row.get("stageProgressDTOS") or []
        print("TASK|%s|action=%s|progressRate=%s|totalCompleteNum=%s|missionStatus=%s|needReceive=%s|stage=%s" % (
            b.get("name"), b.get("actionType"), row.get("progressRate"),
            row.get("totalCompleteNum"), row.get("missionStatus"), b.get("needToReceive"),
            [(s.get("completeNum"), s.get("progressRate"), s.get("stageStatus"),
              s.get("worth"), s.get("userRewardId") is not None) for s in st],
        ))

    red = next(
        (r for r in rows if (r.get("basicMissionDTO") or {}).get("actionType") == VIP_LIKE_ACTION),
        None,
    )
    if red is None:
        print("no red task today")
        return
    try:
        schema = json.loads((red.get("basicMissionDTO") or {}).get("schemaContent") or "{}")
    except ValueError:
        schema = {}
    print("=== red schema taskTitle=", schema.get("taskTitle"), "jumpUrl=", schema.get("jumpUrl"))
    print("=== red full keys=", json.dumps(red, ensure_ascii=False)[:3000])

    liked = acc._liked_song_ids()
    print("=== liked count=%d" % len(liked))

    state_path = os.path.join(ROOT, "status", "vip_task.json")
    try:
        with open(state_path, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {}
    pend = [int(x) for x in ((state.get("pending") or {}).get("ids") or [])]
    print("=== pending from state=", pend, "still liked=", [s for s in pend if s in liked])

    pl_id = acc._task_playlist_id(red)
    print("=== task playlist id=", pl_id)
    pl_songs = acc._playlist_song_ids(pl_id, limit=30)
    print("=== playlist songs n=%d ids=%s" % (len(pl_songs), pl_songs[:30]))

    need = list(dict.fromkeys(pend + pl_songs[:30] + sorted(liked)[:20]))
    flags = song_flags(acc, need)
    print("=== song flags (pending first) ===")
    for sid in pend:
        print("P|%s|liked=%s|%s" % (sid, sid in liked, json.dumps(flags.get(sid) or {}, ensure_ascii=False)))
    print("=== song flags (playlist) ===")
    for sid in pl_songs[:30]:
        f = flags.get(sid) or {}
        print("L|%s|liked=%s|fee=%s|priv_fee=%s|st=%s|pl=%s|%s|%s" % (
            sid, sid in liked, f.get("fee"), f.get("priv_fee"), f.get("st"), f.get("pl"), f.get("name"), f.get("ar")))

    growth, today_score = acc._vip_meta()
    print("=== growth=%s today_score=%s" % (growth, today_score))
    print("=== growth details ===")
    for d in acc._vip_growth_details(20):
        print("D|%s|%+d|%s" % (d.get("time"), d.get("point"), d.get("descript")))


if __name__ == "__main__":
    main()
