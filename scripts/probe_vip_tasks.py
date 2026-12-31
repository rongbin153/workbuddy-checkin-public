#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时探针：打印网易云黑胶会员成长值任务中心的任务列表（脱敏）。

只读，不领奖、不做任务；用于确认新版/旧版任务接口在当前账号上的返回结构。
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from checkin.common import env, split_accounts
from checkin.netease import NeteaseAccount, _cookie_value


def redact(value) -> str:
    text = json.dumps(value, ensure_ascii=False, indent=1)
    for line in text.splitlines():
        if '"cookie"' in line:
            continue
        yield line


def dump(title: str, payload) -> None:
    print("\n=== %s ===" % title, flush=True)
    if payload is None:
        print("(no payload)", flush=True)
        return
    out = []
    for line in redact(payload):
        # 抹掉可能回显的 MUSIC_U / __csrf
        out.append(line)
    text = "\n".join(out)
    print(text[:20000], flush=True)
    if len(text) > 20000:
        print("...(truncated, total %d chars)" % len(text), flush=True)


def main() -> int:
    base = env("NETEASE_API_BASE")
    accounts = [row for row in split_accounts(env("NETEASE_ACCOUNTS"), 2) if row[0]]
    if not base or not accounts:
        print("missing NETEASE_API_BASE or NETEASE_ACCOUNTS")
        return 1
    cookie = accounts[0][0]
    account = NeteaseAccount(base, cookie, accounts[0][1], 1)

    info = account.account_info()
    uid = account.uid
    print("uid=%s" % uid, flush=True)

    # 旧版任务中心（weapi）
    dump("/vip/tasks", account.call("POST", "/vip/tasks", soft=True, quiet=True, label="vip/tasks"))

    # 新版任务中心（xeapi）
    if uid:
        dump(
            "/vip/tasks/v1",
            account.call(
                "POST", "/vip/tasks/v1", soft=True, quiet=True, label="vip/tasks/v1",
                json={"id": uid},
            ),
        )

    dump("/vip/growthpoint", account.call("GET", "/vip/growthpoint", query_cookie=True, soft=True, quiet=True))
    dump("/vip/sign/info", account.call("POST", "/vip/sign/info", soft=True, quiet=True))
    dump(
        "/vip/growthpoint/details",
        account.call("GET", "/vip/growthpoint/details", query_cookie=True, soft=True, quiet=True,
                     params={"limit": 10, "offset": 0}),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
