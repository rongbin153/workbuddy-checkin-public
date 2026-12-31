#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时探针：打印网易云黑胶会员成长值任务中心的任务列表（脱敏摘要）。

只读，不领奖、不做任务；用于确认任务接口在当前账号上的任务项与状态。
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from checkin.common import env, split_accounts
from checkin.netease import NeteaseAccount


def short(value, limit: int = 160) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "..."


def dump_v1(payload) -> None:
    print("\n=== /vip/tasks/v1 summary ===", flush=True)
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        print("unexpected:", short(payload, 600), flush=True)
        return
    print("total=%d" % len(rows), flush=True)
    for row in rows:
        if not isinstance(row, dict):
            continue
        basic = row.get("basicMissionDTO") or {}
        schema = {}
        try:
            schema = json.loads(basic.get("schemaContent") or "{}")
        except Exception:  # noqa: BLE001
            pass
        stages = []
        for stage in row.get("stageProgressDTOS") or []:
            if isinstance(stage, dict):
                stages.append(
                    "worth=%s/status=%s/completeNum=%s/done=%s"
                    % (stage.get("worth"), stage.get("stageStatus"),
                       stage.get("completeNum"), stage.get("progressRate"))
                )
        print(
            "- name=%s | code=%s | actionType=%s | missionId=%s | missionStatus=%s "
            "| completeNum=%s | period=%s | sort=%s | schemaTitle=%s | button=%s | jump=%s"
            % (
                basic.get("name"), basic.get("missionCode"), basic.get("actionType"),
                basic.get("missionId"), row.get("missionStatus"), row.get("totalCompleteNum"),
                basic.get("timePeriod"), basic.get("sortValue"), schema.get("taskTitle"),
                schema.get("taskInitButton") or schema.get("taskRewardWaitingReceiveButton"),
                short(schema.get("jumpUrl"), 120),
            ),
            flush=True,
        )
        for stage in stages:
            print("    stage:", stage, flush=True)
        if row.get("children"):
            print("    children:", short(row.get("children"), 400), flush=True)


def dump_legacy(payload) -> None:
    print("\n=== /vip/tasks summary ===", flush=True)
    data = payload.get("data") if isinstance(payload, dict) else None
    lists = (data or {}).get("taskList") if isinstance(data, dict) else None
    if not isinstance(lists, list):
        print("unexpected:", short(payload, 600), flush=True)
        return
    print("taskScore=%s" % (data or {}).get("taskScore"), flush=True)
    for group in lists:
        if not isinstance(group, dict):
            continue
        print("group seq=%s %s type=%s" % (
            group.get("seq"), group.get("seqName"), group.get("taskType")), flush=True)
        for item in group.get("taskItems") or []:
            if not isinstance(item, dict):
                continue
            print(
                "  - %s | desc=%s | taskId=%s | actionType=%s | status=%s | progress=%s | "
                "needReceive=%s | url=%s"
                % (
                    item.get("action"), item.get("description"), item.get("taskId"),
                    item.get("actionType"), item.get("status"), item.get("currentProgress"),
                    item.get("needReceive"), short(item.get("url"), 120),
                ),
                flush=True,
            )


def main() -> int:
    base = env("NETEASE_API_BASE")
    accounts = [row for row in split_accounts(env("NETEASE_ACCOUNTS"), 2) if row[0]]
    if not base or not accounts:
        print("missing NETEASE_API_BASE or NETEASE_ACCOUNTS")
        return 1
    cookie = accounts[0][0]
    account = NeteaseAccount(base, cookie, accounts[0][1], 1)

    account.account_info()
    uid = account.uid
    print("uid=%s" % uid, flush=True)

    dump_legacy(account.call("POST", "/vip/tasks", soft=True, quiet=True, label="vip/tasks"))

    if uid:
        payload = account.call(
            "POST", "/vip/tasks/v1", soft=True, quiet=True, label="vip/tasks/v1",
            json={"id": uid},
        )
        dump_v1(payload)

    payload = account.call("GET", "/vip/growthpoint", query_cookie=True, soft=True, quiet=True)
    level = ((payload or {}).get("data") or {}).get("userLevel") if isinstance(payload, dict) else None
    print("\n=== growthpoint ===", flush=True)
    print(short(level, 800), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
