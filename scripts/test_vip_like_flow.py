#!/usr/bin/env python3
"""实测「红心3首VIP单曲」奖励机制（可写，仅本轮内红心/取消测试歌曲）：

1. 读当前任务进度 progressRate、成长值、成长值流水；
2. 进度不足 3 时，从任务歌单挑未红心且不在 excluded 的歌补到 3，逐首打印进度变化；
3. 达到 3 后等 6 秒，查成长值/流水是否出现「红心…+3」到账；
4. 随后取消本轮新加的歌，再等 6 秒，查进度回退与成长值是否被扣回。
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount, VIP_LIKE_ACTION, VIP_LIKE_COUNT  # noqa: E402


def red_row(acc: NeteaseAccount):
    rows = acc._vip_task_rows()
    return next(
        (r for r in rows if (r.get("basicMissionDTO") or {}).get("actionType") == VIP_LIKE_ACTION),
        None,
    )


def brief(row) -> str:
    if not row:
        return "row=None"
    stages = row.get("stageProgressDTOS") or []
    return "progressRate=%s total=%s missionStatus=%s stage=%s record=%s" % (
        row.get("progressRate"), row.get("totalCompleteNum"), row.get("missionStatus"),
        [(s.get("completeNum"), s.get("progressRate"), s.get("stageStatus"),
          s.get("worth"), s.get("userRewardId")) for s in stages],
        row.get("latestRecordTime"),
    )


def snapshot(acc: NeteaseAccount, tag: str) -> None:
    growth, today = acc._vip_meta()
    row = red_row(acc)
    print("[%s] growth=%s today=%s | %s" % (tag, growth, today, brief(row)), flush=True)
    for d in acc._vip_growth_details(6):
        print("   D %s %+d %s" % (
            time.strftime("%m-%d %H:%M", time.localtime(d["time"] / 1000)), d["point"], d["descript"]),
            flush=True)


def main() -> None:
    base = env("NETEASE_API_BASE")
    cookie, playlist_id = split_accounts(env("NETEASE_ACCOUNTS"), 2)[0]
    acc = NeteaseAccount(base, cookie, playlist_id, 1)
    if not acc.account_info():
        print("login failed")
        return

    state_path = os.path.join(ROOT, "status", "vip_task.json")
    try:
        state = json.load(open(state_path, encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    excluded = {int(x) for x in (state.get("excluded") or [])}

    snapshot(acc, "初始")
    row = red_row(acc)
    if row is None:
        print("今日无红心任务")
        return
    rate = int(row.get("progressRate") or 0)
    liked = acc._liked_song_ids()
    print("liked count=%d" % len(liked), flush=True)

    added: list[int] = []
    if rate < VIP_LIKE_COUNT:
        need = VIP_LIKE_COUNT - rate
        cand = [s for s in acc._playlist_song_ids(acc._task_playlist_id(row), limit=40)
                if s not in liked and s not in excluded][:need]
        print("需要补 %d 首，候选=%s" % (need, cand), flush=True)
        for sid in cand:
            resp = acc.call("POST", "/like", soft=True, quiet=True, label="红心测试",
                            json={"id": sid, "like": "true"})
            ok = isinstance(resp, dict) and resp.get("code") in (200, 0)
            added.append(sid) if ok else None
            print("红心 %s -> %s" % (sid, "ok" if ok else json.dumps(resp, ensure_ascii=False)[:160]), flush=True)
            time.sleep(1.0)
            r = red_row(acc)
            print("   进度 -> progressRate=%s" % (r or {}).get("progressRate"), flush=True)
        time.sleep(6.0)
        snapshot(acc, "补满后")
    else:
        print("进度已是 %d，无需补歌" % rate, flush=True)

    if added:
        print("=== 开始取消本轮新加的 %s ===" % added, flush=True)
        for sid in added:
            resp = acc.call("POST", "/like", soft=True, quiet=True, label="取消红心测试",
                            json={"id": sid, "like": "false"})
            ok = isinstance(resp, dict) and resp.get("code") in (200, 0)
            print("取消红心 %s -> %s" % (sid, "ok" if ok else json.dumps(resp, ensure_ascii=False)[:160]), flush=True)
            time.sleep(1.0)
            r = red_row(acc)
            print("   进度 -> progressRate=%s" % (r or {}).get("progressRate"), flush=True)
        time.sleep(6.0)
        snapshot(acc, "取消后")


if __name__ == "__main__":
    main()
