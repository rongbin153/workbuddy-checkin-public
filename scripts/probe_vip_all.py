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
    attempts = [
        ("eapi", lambda: acc._task_eapi("/vipnewcenter/app/level/task", form, quiet=True, label="任务列表")),
        ("api", lambda: acc._task_request("POST", "/vipnewcenter/app/level/task", form=form, quiet=True, label="任务列表")),
        ("xeapi", lambda: _AegisSession(acc).call("/vipnewcenter/app/level/task/list", form)),
    ]
    for name, fn in attempts:
        try:
            body = fn() or {}
        except Exception as exc:  # noqa: BLE001
            print("attempt %s failed: %s %s" % (name, type(exc).__name__, str(exc)[:160]))
            continue
        print("attempt %s -> code=%s keys=%s" % (name, body.get("code"), list(body.keys())[:8]))
        if isinstance(body.get("data"), (dict, list)) and body.get("data"):
            break
    if not body:
        return 2
    print("top keys:", list(body.keys()))
    data = body.get("data")
    if isinstance(data, dict):
        for key, value in data.items():
            size = len(value) if isinstance(value, (list, dict, str)) else value
            print("data.%s: %s(%s)" % (key, type(value).__name__, size))
    elif isinstance(data, list):
        print("data: list(%d)" % len(data))
    else:
        print("data type:", type(data).__name__, brief(data, 300))
        return 0
    tasks = walk_tasks(data)
    print("tasks:", len(tasks))
    seen = set()
    for path, row in tasks:
        basic = row.get("basicMissionDTO") or {}
        action = str(basic.get("actionType") or "")
        if (action, path.rsplit("[", 1)[0]) in seen:
            continue
        seen.add((action, path.rsplit("[", 1)[0]))
        print("---")
        print("path:", path)
        scal = {k: brief(v, 80) for k, v in basic.items() if not isinstance(v, (dict, list))}
        print("  basic:", json.dumps(scal, ensure_ascii=False))
        state = {k: brief(v, 80) for k, v in row.items() if k != "basicMissionDTO" and not isinstance(v, (dict, list))}
        print("  state:", json.dumps(state, ensure_ascii=False))
        for k, v in basic.items():
            if isinstance(v, (dict, list)):
                print("  basic.%s:" % k, brief(v, 220))
        for k, v in row.items():
            if k != "basicMissionDTO" and isinstance(v, (dict, list)):
                print("  %s:" % k, brief(v, 220))
    return 0


if __name__ == "__main__":
    sys.exit(main())
