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
    tasks = data if isinstance(data, list) else walk_tasks(data)
    print("tasks:", len(tasks))
    by_action = {}
    for item in tasks:
        if not isinstance(item, dict):
            continue
        basic = item.get("basicMissionDTO") or item
        action = str(basic.get("actionType") or "?")
        by_action.setdefault(action, []).append((item, basic))
    print("actions:", sorted(by_action.keys()))
    chosen = []
    for action, rows in by_action.items():
        chosen.append((action, rows[0]))
    # 另外把未去重前的首个任务全字段输出一遍，确认 schema
    for action, (item, basic) in chosen:
        print("===", action)
        state = {k: brief(v, 120) for k, v in item.items() if k != "basicMissionDTO" and not isinstance(v, (dict, list))}
        print("  state:", json.dumps(state, ensure_ascii=False))
        scal = {k: brief(v, 120) for k, v in basic.items() if not isinstance(v, (dict, list))}
        print("  basic:", json.dumps(scal, ensure_ascii=False))
        for k, v in item.items():
            if k != "basicMissionDTO" and isinstance(v, (dict, list)):
                print("  %s:" % k, brief(v, 300))
        for k, v in basic.items():
            if isinstance(v, (dict, list)):
                print("  basic.%s:" % k, brief(v, 300))
    return 0


if __name__ == "__main__":
    sys.exit(main())
