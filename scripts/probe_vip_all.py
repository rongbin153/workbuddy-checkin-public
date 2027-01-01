#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时探针：拉取黑胶会员中心全部日常任务，输出精简清单（只读，不改任何状态）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from checkin.common import env, split_accounts  # noqa: E402
from checkin.netease import NeteaseAccount, _AegisSession  # noqa: E402


def brief(value, n=110):
    if isinstance(value, str):
        value = value.replace("\n", " ")
        return value if len(value) <= n else value[:n] + "..."
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False)
        return text if len(text) <= n else text[:n] + "..."
    return value


def walk_tasks(node, path=""):
    found = []
    if isinstance(node, dict):
        if isinstance(node.get("basicMissionDTO"), dict):
            found.append((path, node))
        for key, value in node.items():
            found += walk_tasks(value, path + "/" + key)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            found += walk_tasks(value, "%s[%d]" % (path, i))
    return found


def main():
    accounts = [row for row in split_accounts(env("NETEASE_ACCOUNTS"), 2) if row[0]]
    if not accounts:
        print("no accounts configured")
        return 1
    cookie, playlist = accounts[0]
    acc = NeteaseAccount(env("NETEASE_API_BASE") or "http://127.0.0.1:3000", cookie, playlist, 1)
    acc.account_info()
    print("uid:", acc.uid)
    form = {"header": "{}", "deviceId": acc._device_id(), "os": "android", "verifyId": 1}
    body = {}
    try:
        body = acc.call("POST", "/vip/tasks/v1", soft=True, quiet=True, label="任务列表", json={"id": acc.uid}) or {}
    except Exception as exc:  # noqa: BLE001
        print("vip/tasks/v1 failed:", type(exc).__name__, str(exc)[:160])
    print("vip/tasks/v1 code=%s keys=%s" % (body.get("code"), list(body.keys())[:8]))
    data = body.get("data")
    if not data:
        try:
            body = _AegisSession(acc).call("/vipnewcenter/app/level/task/list", form) or {}
        except Exception as exc:  # noqa: BLE001
            print("xeapi level/task/list failed:", type(exc).__name__, str(exc)[:160])
            return 2
        print("fallback xeapi code=%s" % body.get("code"))
        data = body.get("data")
    print("top keys:", list(body.keys()))
    if isinstance(data, dict):
        for key, value in data.items():
            size = len(value) if isinstance(value, (list, dict, str)) else value
            print("data.%s: %s(%s)" % (key, type(value).__name__, size))
            if isinstance(value, list):
                for i, item in enumerate(value[:3]):
                    print("  [%d] %s" % (i, brief(item, 600)))
    elif isinstance(data, list):
        print("data: list(%d)" % len(data))
    else:
        print("data type:", type(data).__name__, brief(data, 400))
        return 0
    rows = data if isinstance(data, list) else walk_tasks(data)
    print("tasks:", len(rows))
    for i, item in enumerate(rows):
        if not isinstance(item, dict):
            continue
        basic = item.get("basicMissionDTO") or {}
        stages = item.get("stageProgressDTOS") or []
        stage = stages[0] if stages and isinstance(stages[0], dict) else {}
        try:
            schema = json.loads(basic.get("schemaContent") or "{}")
        except Exception:
            schema = {}
        keys = sorted(schema.keys())
        links = {k: schema.get(k) for k in keys if isinstance(schema.get(k), str) and ("http" in schema[k] or "://" in schema[k] or "url" in k.lower() or "jump" in k.lower())}
        print("=== #%d %s [%s]" % (i, basic.get("name"), basic.get("actionType")))
        print("  basic: timePeriod=%s missionId=%s code=%s tag=%s sort=%s" % (
            basic.get("timePeriod"), basic.get("missionId"), basic.get("missionCode"), basic.get("tag"), basic.get("sortValue")))
        print("  state: missionStatus=%s progressRate=%s/%s stageStatus=%s latest=%s period=%s~%s" % (
            item.get("missionStatus"), item.get("progressRate"), item.get("totalCompleteNum"), stage.get("stageStatus"),
            item.get("latestRecordTime"), basic.get("currentPeriodStartTime"), basic.get("currentPeriodEndTime")))
        print("  reward: worth=%s name=%s rewardId=%s rewardType=%s" % (
            stage.get("worth"), stage.get("rewardName"), stage.get("rewardId"), stage.get("rewardType")))
        print("  schema keys:", keys)
        print("  schema links:", brief(links, 500))
        title = {k: schema.get(k) for k in ("taskTitle", "subTitle", "buttonText", "buttonTitle", "description", "rule", "taskDesc") if schema.get(k)}
        print("  schema text:", brief(title, 300))
    return 0


if __name__ == "__main__":
    sys.exit(main())
