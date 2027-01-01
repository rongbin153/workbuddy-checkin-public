#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抖音聊天火花自动续火 —— 本地 Playwright（Edge）驱动。

只在 https://www.douyin.com/chat 网页版私信里操作：
  读取会话列表的火花标识（亮 / 灰 / 已断）→ 对「灰火」会话打开聊天窗，
  判断【今天我已发】【今天对方已发】【最后一条是谁发的】→ 决定是否补发一条消息。

火花规则（2026 年现行，见 README）：
  - 双方连续互发消息满 3 天点亮火花；之后每天双方各至少发 1 条，次日火花 +1 天；
  - 当天（00:00~23:59）双方还没完成互动时，火花图标是灰色（待续：待发 / 待对方回复）；
  - 过了 24:00 还没完成 → 火花熄灭（已断）。断了当天再发也救不回来，只能重新连续互发：
    首次断火后连续互发 3 天可重燃并恢复原天数（部分天数档位有 1~7 天恢复窗口），
    超过约 6~7 天没互动火花标识彻底消失。

检测/决策（decide 纯函数，可 --selftest 自检）：
  火花状态  今日我发  今日对方发  最后一条    动作        结果
  lit(亮)   -         -          -          none        done          火花已续上
  dim(灰)   True      False      -          none        waiting_peer  我已发，等对方，不重复发
  dim(灰)   False     True       -          send        sent          对方已发我没发 → 自动补发
  dim(灰)   False     False      -          send        sent_risk     双方都没发 → 我先发（对方不回仍有风险）
  dim(灰)   None      None       self       none        waiting_peer  时间没取到但最后一条是我 → 不重复发
  dim(灰)   None      None       其他       send        sent          时间没取到，最后一条是对方/无 → 发送
  broken    -         -          -          none        broken        已断：记录断火（不算我的错），不发
  broken    -         -          -          relight_send relight_sent 可选：断火后发一条启动重燃（默认关）
  none      -         -          -          none        no_spark      没有火花，不处理

命令：
  python douyin_spark.py --login            弹出 Edge 扫码登录（只需一次）
  python douyin_spark.py --inspect          已登录：抓取会话/消息原始结构到 inspect/ 便于校准
  python douyin_spark.py --dry-run          检测 + 决策，不发送
  python douyin_spark.py                    正式执行（默认在 23:30~23:59 发送窗口内才发）
  python douyin_spark.py --force            忽略发送时间窗（手动补发）
  python douyin_spark.py --status           查看上次结果
  python douyin_spark.py --selftest         跑内置决策/时间解析自检（不启动浏览器）

依赖：playwright（复用系统 Microsoft Edge，channel=msedge）
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import random
import re
import sys
import time
from pathlib import Path

BASE = Path(os.getenv("DOUYIN_SPARK_HOME") or Path(__file__).resolve().parent).resolve()
CONFIG_FILE = BASE / "config.json"
STATE_FILE = BASE / "state.json"
LAST_RESULT = BASE / "last_result.json"
RUNTIME_DIR = BASE / "runtime"
INSPECT_DIR = BASE / "inspect"
LOG_FILE = BASE / "checkin.log"

# 云端（GitHub Actions, UTC）通过 TZ=Asia/Shanghai 让本地时间 = 北京时间
if os.getenv("TZ") and hasattr(time, "tzset"):
    try:
        time.tzset()
    except Exception:
        pass

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

DEFAULT_CONFIG = {
    "profile_dir": "profile",
    "browser_channel": "msedge",
    "headless": False,
    "chat_url": "https://www.douyin.com/chat",
    "login_url": "https://www.douyin.com/chat",
    "locale": "zh-CN",
    "viewport": {"width": 1280, "height": 860},
    "send_window": ["23:30", "23:59"],
    "max_sends": 20,
    "send_interval_sec": [6, 14],
    "max_scrolls": 25,
    "relight": False,
    "pinned_force": False,
    "verify_lit": False,
    "exclude": [],
    "include_only": [],
    "friends": {},
    "message_templates": [
        "模块检测到未续火花，已自动发送本消息续火花，祝您生活愉快！",
    ],
    "relight_templates": [
        "模块检测到未续火花，已自动发送本消息续火花，祝您生活愉快！",
    ],
}

# 会话列表 / 输入框 / 发送按钮 / 消息气泡选择器（2026-10 网页版 /chat 改版后的公开实测锚点）
COMPOSER_SELECTORS = [
    "div[data-e2e='msg-input'] div[contenteditable='true']",
    "[data-e2e='msg-input'] [contenteditable='true']",
    "[class*='chatInput'] [contenteditable='true']",
    "[class*='messageInput'] [contenteditable='true']",
    "[class*='inputArea'] [contenteditable='true']",
    "div[contenteditable='true']",
]
SEND_BTN_SELECTORS = [
    "svg[class*='publishBtn']",
    "[class*='e2e-send-msg-btn']",
    "[class*='publishBtn']",
    "button:has-text('发送')",
    "[class*='sendBtn']",
]

# ---------------------------------------------------------------------------
# JS 库：注入页面后挂在 window.__dy 上（collect / rowRect / scroll / messages / composerState）
# ---------------------------------------------------------------------------
JS_LIB = r"""
() => {
  const clsOf = (el) => (el && typeof el.className === 'string') ? el.className : '';
  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  const firstLine = (s) => {
    const lines = String(s || '').split('\n').map((x) => x.trim()).filter(Boolean);
    return lines.length ? lines[0] : '';
  };

  const nameFromFiber = (row) => {
    let fk = null;
    for (const k of Object.keys(row)) {
      if (k.startsWith('__reactFiber$') || k.startsWith('__reactInternalInstance$')) { fk = k; break; }
    }
    if (!fk) return '';
    let f = row[fk];
    for (let i = 0; i < 14 && f; i++) {
      const p = f.memoizedProps || {};
      for (const key of ['nickname', 'nickName', 'remark', 'title', 'name', 'conversationName', 'displayName']) {
        const v = p[key];
        if (typeof v === 'string') {
          const t = v.trim();
          if (t && t.length <= 30 && !/^[0-9\s]+$/.test(t) && !t.includes('火花') && !/^(头像|avatar|图片)$/i.test(t)) return t;
        }
      }
      f = f.return;
    }
    return '';
  };

  const nameOf = (row) => {
    const tw = row.querySelector('[class*="conversationConversationItemtitleWrapper"], [class*="titleWrapper"]');
    if (tw) {
      for (const ch of tw.children) {
        const c = clsOf(ch);
        if (/title/i.test(c) && !/wrapper/i.test(c)) {
          const t = firstLine(ch.innerText);
          if (t) return t;
        }
      }
    }
    for (const sel of ['[class*="conversationConversationItemtitle"]', '[class*="ConversationItemtitle"]',
                       '[class*="conversationItemTitle"]', '[class*="conversationItem__title"]',
                       '[class*="nickname"]', '[class*="Nickname"]', '[class*="userName"]',
                       '[data-e2e*="conversation"] [class*="title"]']) {
      const el = row.querySelector(sel);
      if (el) {
        const t = firstLine(el.innerText);
        if (t) return t;
      }
    }
    const av = row.querySelector('img[alt]');
    if (av) {
      const a = clean(av.getAttribute('alt'));
      if (a && a.length <= 30 && !/^(头像|avatar|图片)$/i.test(a)) return a;
    }
    return nameFromFiber(row) || '';
  };

  const pickRows = () => {
    const groups = [
      '[class*="conversationConversationItemwrapper"]',
      '[data-e2e="conversation-item"]',
      '[class*="ConversationItem"]',
      '[class*="conversationItem"]',
    ];
    for (const sel of groups) {
      const arr = [...document.querySelectorAll(sel)].filter((el) => el.querySelector('img') || el.querySelector('[class*="title"], [class*="Title"]'));
      if (arr.length) return arr.filter((el) => !arr.some((o) => o !== el && o.contains(el)));
    }
    return [];
  };

  const collect = () => {
    const out = [];
    const seen = new Set();
    const rows = pickRows();
    for (const row of rows) {
      const name = nameOf(row);
      if (!name || seen.has(name)) continue;
      seen.add(name);
      const cls = clsOf(row);
      const rowText = clean(row.innerText).slice(0, 300);
      let streakEl = row.querySelector('[class*="commonStreakstreakContainer"], [class*="StreakstreakContainer"], [class*="streakContainer"], [class*="StreakContainer"]');
      let iconEl = row.querySelector('[class*="commonStreakicon"], [class*="Streakicon"], [class*="streakIcon"], [class*="StreakIcon"]');
      if (!iconEl) {
        const imgs = [...row.querySelectorAll('img')];
        iconEl = imgs.find((im) => {
          const s = String(im.getAttribute('src') || im.src || '').toLowerCase();
          return /flame|fire|streak|spark/.test(s);
        }) || null;
      }
      const iconSrc = iconEl ? String(iconEl.getAttribute('src') || iconEl.src || '').toLowerCase() : '';
      let sparkText = streakEl ? clean(streakEl.innerText).slice(0, 80) : '';
      if (!/(重燃|恢复|\d\s*\/\s*\d)/.test(sparkText)) {
        // 火花容器没抓到重燃进度时，在行内找带「重燃中 x/y」的小元素（只取短文本，避免拼到聊天预览）
        for (const el of row.querySelectorAll('span, div, p')) {
          if (el.children.length > 0) continue;
          const t = clean(el.innerText);
          if (t && t.length <= 30 && /(重燃|恢复火花|\d\s*\/\s*\d)/.test(t)) { sparkText = (sparkText ? sparkText + ' ' : '') + t.slice(0, 40); break; }
        }
      }
      let days = 0;
      const numEl = row.querySelector('[class*="commonStreaknormalText"], [class*="StreaknormalText"], [class*="streakNormalText"]');
      if (numEl) days = parseInt(clean(numEl.innerText), 10) || 0;
      if (!days) {
        const m = rowText.match(/(\d{1,4})\s*天/);
        if (m) days = parseInt(m[1], 10) || 0;
      }
      const hasStreak = !!(streakEl || iconEl);
      const isPinned = /isStickOnTop|stick|pinned/i.test(cls);
      out.push({name, hasStreak, iconSrc, sparkText, days, isPinned, cls: cls.slice(0, 160), rowText});
    }
    return out;
  };

  const rowRect = (name) => {
    const rows = pickRows();
    for (const row of rows) {
      if (nameOf(row) !== name) continue;
      let r = row.getBoundingClientRect();
      if (r.top < 8 || r.bottom > window.innerHeight - 8) {
        try { row.scrollIntoView({block: 'center'}); } catch (e) {}
        r = row.getBoundingClientRect();
      }
      if (r.width < 20 || r.height < 10) return null;
      return {x: r.left + Math.min(r.width * 0.55, r.width - 12), y: r.top + r.height / 2,
              top: r.top, bottom: r.bottom, left: r.left, right: r.right, w: r.width, h: r.height};
    }
    return null;
  };

  const listEl = () => {
    const groups = ['[class*="conversationList"]', '[class*="ConversationList"]', '[class*="chatList"]',
                    '[class*="ChatList"]', '[class*="sessionList"]', '[class*="conversationListWrapper"]'];
    for (const sel of groups) {
      for (const c of document.querySelectorAll(sel)) {
        if (c.scrollHeight > c.clientHeight + 40) return c;
      }
    }
    const rows = pickRows();
    if (rows.length) {
      let p = rows[0].parentElement;
      for (let i = 0; i < 8 && p; i++) {
        const st = window.getComputedStyle(p);
        if ((st.overflowY === 'auto' || st.overflowY === 'scroll') && p.scrollHeight > p.clientHeight + 20) return p;
        p = p.parentElement;
      }
    }
    for (const c of document.querySelectorAll('div')) {
      const st = window.getComputedStyle(c);
      if ((st.overflowY === 'auto' || st.overflowY === 'scroll') && c.scrollHeight > c.clientHeight + 100) return c;
    }
    return null;
  };
  const scrollTop = () => { const el = listEl(); if (el) el.scrollTop = 0; return !!el; };
  const scroll = () => {
    const el = listEl();
    if (!el) return false;
    const before = el.scrollTop;
    if (before + el.clientHeight >= el.scrollHeight - 6) return false;
    el.scrollTop = Math.min(before + Math.round(el.clientHeight * 0.9), el.scrollHeight);
    return el.scrollTop > before;
  };

  const findComposer = () => {
    const direct = document.querySelector('div[data-e2e="msg-input"] [contenteditable="true"], [data-e2e="msg-input"] [contenteditable="true"], [class*="chatInput"] [contenteditable="true"], [class*="messageInput"] [contenteditable="true"]');
    if (direct && direct.getBoundingClientRect().width > 50) return direct;
    const all = [...document.querySelectorAll('[contenteditable="true"]')];
    for (const el of all) {
      const r = el.getBoundingClientRect();
      if (r.width > 100 && r.height > 10 && r.bottom > window.innerHeight * 0.5 && r.left > window.innerWidth * 0.22) return el;
    }
    return null;
  };

  const composerState = () => {
    const c = findComposer();
    if (!c) return {found: false, empty: false, text: ''};
    const t = (c.innerText || '').replace(/\u200b/g, '').trim();
    const r = c.getBoundingClientRect();
    return {found: true, empty: t.length === 0, text: t.slice(0, 80), left: r.left, top: r.top, bottom: r.bottom, right: r.right};
  };

  const messages = () => {
    const composer = findComposer();
    if (!composer) return {ok: false, reason: 'no-composer', rows: [], labels: []};
    let panel = null;
    let p = composer;
    for (let i = 0; i < 14 && p; i++) {
      const r = p.getBoundingClientRect();
      if (r.width >= 320 && r.height >= 320) panel = p;
      p = p.parentElement;
    }
    if (!panel) panel = document.body;
    const pr = panel.getBoundingClientRect();
    const midX = pr.left + pr.width / 2;

    let rows = [...panel.querySelectorAll('div[data-message-server-id]')].filter((el) => el.getBoundingClientRect().height > 4);
    let rowKind = 'server-id';
    if (!rows.length) {
      const boxes = [...panel.querySelectorAll('[class*="messageMessageBox"], [class*="MessageItem"], [class*="messageItem"], [class*="MessageBox"]')].filter((el) => el.getBoundingClientRect().height > 4 && el !== panel);
      rows = boxes.filter((b) => !boxes.some((o) => o !== b && o.contains(b)));
      rowKind = 'class-box';
    }
    const items = [];
    for (const row of rows) {
      const rr = row.getBoundingClientRect();
      if (rr.width < 2 || rr.height < 2) continue;
      let content = row.querySelector('[data-e2e="msg-item-content"], [class*="msg-item-content"], [class*="MessageItemContent"], [class*="messageContent"], img');
      if (!content) content = row;
      const cr = content.getBoundingClientRect();
      const cx = cr.width > 2 ? cr.left + cr.width / 2 : rr.left + rr.width / 2;
      const cls = clsOf(row) + ' ' + clsOf(content);
      let side = '';
      if (/(^|[\s_-])(self|mine|right|isMe|isSelf|fromMe|own)([\s_-]|$)/i.test(cls)) side = 'self';
      else if (/(^|[\s_-])(other|left|peer|fromOther)([\s_-]|$)/i.test(cls)) side = 'peer';
      else side = cx > midX ? 'self' : 'peer';
      let text = '';
      if (content.tagName === 'IMG') text = clean(content.getAttribute('alt') || content.getAttribute('title') || '') || '[图片/表情]';
      else text = clean(content.innerText).slice(0, 120);
      const attrs = {};
      for (const a of row.getAttributeNames()) {
        if (/time|create|send|msg|id/i.test(a)) attrs[a] = String(row.getAttribute(a) || '').slice(0, 60);
      }
      items.push({side, text, top: rr.top, bottom: rr.bottom, left: rr.left, right: rr.right, cls: cls.slice(0, 140), attrs});
    }
    items.sort((a, b) => a.top - b.top);

    const labels = [];
    const seenLab = new Set();
    const labelRe = /^(刚刚|今天\s*\d{1,2}:\d{2}|昨天\s*\d{1,2}:\d{2}|前天\s*\d{1,2}:\d{2}|\d{1,2}:\d{2}|(星期|周)[一二三四五六日天](\s*\d{1,2}:\d{2})?|\d{1,2}月\d{1,2}日(\s*\d{1,2}:\d{2})?|\d{4}年\d{1,2}月\d{1,2}日(\s*\d{1,2}:\d{2})?)$/;
    for (const el of panel.querySelectorAll('div, span, p, time')) {
      if (el.children.length > 1) continue;
      const t = clean(el.innerText);
      if (!t || t.length > 22 || !labelRe.test(t)) continue;
      if (el.closest('[data-message-server-id]')) continue;
      if (el.contains(composer)) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 1 || r.height < 1) continue;
      const key = t + '@' + Math.round(r.top);
      if (seenLab.has(key)) continue;
      seenLab.add(key);
      labels.push({text: t, top: r.top, bottom: r.bottom});
    }
    labels.sort((a, b) => a.top - b.top);

    // 重燃进度线索：聊天窗顶部火花条 / 系统提示（如「重燃中 2/3」）
    const relightHints = [];
    const seenHint = new Set();
    for (const el of panel.querySelectorAll('span, div, p')) {
      if (el.children.length > 1) continue;
      const t = clean(el.innerText);
      if (!t || t.length > 40) continue;
      if (!/重燃|恢复火花|重新点亮/.test(t) && !/\d\s*[\/／]\s*\d/.test(t)) continue;
      if (el.contains(composer)) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 1 || r.height < 1) continue;
      const key = t + '@' + Math.round(r.top);
      if (seenHint.has(key)) continue;
      seenHint.add(key);
      relightHints.push(t);
      if (relightHints.length >= 16) break;
    }
    return {ok: true, panel: {left: pr.left, right: pr.right, top: pr.top, bottom: pr.bottom, width: pr.width, height: pr.height},
            rowKind, rows: items, labels, relightHints};
  };

  const debugRows = () => {
    const rows = pickRows();
    return rows.slice(0, 4).map((row) => ({
      name: nameOf(row),
      cls: clsOf(row).slice(0, 200),
      html: row.outerHTML.slice(0, 1500),
      text: clean(row.innerText).slice(0, 200),
    }));
  };

  window.__dy = {collect, rowRect, scroll, scrollTop, messages, composerState, debugRows};
  return true;
}
"""


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_local() -> datetime.datetime:
    return datetime.datetime.now()


def today_str() -> str:
    return now_local().strftime("%Y-%m-%d")


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    user = _load_json(CONFIG_FILE, {})
    if isinstance(user, dict):
        for k, v in user.items():
            cfg[k] = v
    # 环境变量覆盖（便于调试/临时切换）
    if os.getenv("DOUYIN_SPARK_HEADLESS"):
        cfg["headless"] = os.getenv("DOUYIN_SPARK_HEADLESS", "").lower() in ("1", "true", "yes")
    if os.getenv("DOUYIN_SPARK_DRY_RUN"):
        cfg["dry_run_env"] = True
    return cfg


# ---------------------------------------------------------------------------
# 纯逻辑：火花分类 / 时间标签 / 消息分析 / 决策（可离线自检）
# ---------------------------------------------------------------------------
_BROKEN_PHRASES = ("已熄灭", "火花熄灭", "已断", "断火", "重燃", "已灭", "已消失", "去恢复",
                   "broken", "extinct", "inactive", "expired", "rekindle", "relight")
_DIM_PHRASES = ("待点亮", "待续", "未点亮", "待点燃", "未完成", "即将熄灭", "将要熄灭")


def _image_basename(icon_src: str) -> str:
    s = (icon_src or "").split("?")[0].split("#")[0]
    return s.rsplit("/", 1)[-1] if "/" in s else s


def classify_spark(row: dict, hist: dict | None = None, today: datetime.date | None = None) -> tuple[str, int]:
    """返回 (spark, days)；spark ∈ lit | dim | broken | none。

    - 有火花容器/图标：默认 lit（亮）；图标或文案含灰/待点亮 → dim；含熄灭/重燃等 → broken；
    - 完全没有火花标识：若近 3 天记录里还有火花（且天数 > 0）→ 推断 broken；否则 none。
    """
    row_text = row.get("rowText") or ""
    sp_text = row.get("sparkText") or ""
    icon = (row.get("iconSrc") or "").lower()
    icon_base = _image_basename(icon)
    has = bool(row.get("hasStreak"))
    days = int(row.get("days") or 0)
    blob = " ".join([row_text, sp_text, icon_base]).lower()
    # 「即将熄灭」是提醒文案，不代表已经断了
    probe = blob.replace("即将熄灭", "").replace("将要熄灭", "")
    if any(k in probe for k in _BROKEN_PHRASES):
        return "broken", days
    if has:
        if ("gray" in icon_base) or ("grey" in icon_base) or any(k in sp_text for k in _DIM_PHRASES):
            return "dim", days
        return "lit", days
    # 没有任何火花标记：看历史是否刚还有火花（说明是刚断的）
    if hist and hist.get("last_date") and today is not None:
        try:
            last_d = datetime.date.fromisoformat(str(hist["last_date"]))
            delta = (today - last_d).days
            last_days = int(hist.get("last_days") or 0)
            last_spark = hist.get("last_spark") or ""
            if 1 <= delta <= 3 and last_days > 0 and last_spark in ("lit", "dim", "broken"):
                return "broken", last_days
        except Exception:
            pass
    return "none", 0


_RELIGHT_KW_RE = re.compile(r"(?:重燃(?:中)?|恢复(?:火花)?|重新点亮)\s*[：:·\-]?\s*(\d{1,2})\s*[/／]\s*(\d{1,2})")
_RELIGHT_FRAC_RE = re.compile(r"(?<![\d/])(\d{1,2})\s*[/／]\s*(\d{1,2})(?![\d/])")
_RELIGHT_CTX_KW = ("重燃", "恢复", "重新点亮", "互发")


def parse_relight_progress(text: str):
    """从页面文字解析重燃进度「重燃中 2/3」→ (已互发天数 x, 所需天数 y) 或 None。

    只认两种写法：
      1) 带「重燃/恢复/重新点亮」前缀 + x/y（如 重燃中 2/3、重燃中：1/3）；
      2) 裸 x/y 但所在上下文 14 字内出现「重燃/恢复/重新点亮/互发」。
    普通聊天里的 "2/3" 没有上下文词，不会被误判。y 限制 1~10，x ≤ y。
    """
    s = str(text or "")
    for m in _RELIGHT_KW_RE.finditer(s):
        x, y = int(m.group(1)), int(m.group(2))
        if 1 <= y <= 10 and 0 <= x <= y:
            return x, y
    for m in _RELIGHT_FRAC_RE.finditer(s):
        ctx = s[max(0, m.start() - 14): m.end() + 10]
        if not any(k in ctx for k in _RELIGHT_CTX_KW):
            continue
        x, y = int(m.group(1)), int(m.group(2))
        if 1 <= y <= 10 and 0 <= x <= y:
            return x, y
    return None


def parse_relight_hints(hints) -> "tuple[int, int] | None":
    """从聊天窗口抓到的文本线索列表里找重燃进度。"""
    if isinstance(hints, (list, tuple)):
        for h in hints:
            got = parse_relight_progress(h)
            if got:
                return got
        return None
    return parse_relight_progress(str(hints or ""))


def parse_label_kind(text: str, today: datetime.date) -> str:
    """把聊天气泡上方的时间标签分类为 today / past / unknown。"""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if not t:
        return "unknown"
    if t.startswith("今天") or t == "刚刚":
        return "today"
    if t.startswith("昨天") or t.startswith("前天"):
        return "past"
    if re.match(r"^\d{1,2}:\d{2}$", t):
        # 抖音当天消息通常只显示 HH:mm
        return "today"
    m = re.match(r"^(\d{4})年(\d{1,2})月(\d{1,2})日", t)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return "today" if (y, mo, d) == (today.year, today.month, today.day) else "past"
    m = re.match(r"^(\d{1,2})月(\d{1,2})日", t)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        return "today" if (mo, d) == (today.month, today.day) else "past"
    m = re.match(r"^(?:星期|周)([一二三四五六日天])", t)
    if m:
        mapping = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
        wd = mapping.get(m.group(1))
        return "today" if wd == today.weekday() else "past"
    return "unknown"


def analyze_messages(snap: dict, today: datetime.date) -> dict:
    """根据 messages() 抓到的快照判断：今天我发了吗、对方发了吗、最后一条是谁的。"""
    rows = sorted(list(snap.get("rows") or []), key=lambda r: float(r.get("top") or 0))
    labels = sorted(list(snap.get("labels") or []), key=lambda l: float(l.get("top") or 0))
    has_labels = bool(labels)
    for r in rows:
        lab = None
        for l in labels:
            if float(l.get("top") or 0) <= float(r.get("top") or 0) + 6:
                lab = l
            else:
                break
        if lab is None and labels:
            below = [l for l in labels if float(l.get("top") or 0) > float(r.get("top") or 0)]
            lab = below[0] if below else None
        r["_label"] = lab.get("text", "") if lab else ""
        r["_kind"] = parse_label_kind(r["_label"], today) if lab else "unknown"
    me_today = any(r.get("side") == "self" and r.get("_kind") == "today" for r in rows) if has_labels else None
    peer_today = any(r.get("side") == "peer" and r.get("_kind") == "today" for r in rows) if has_labels else None
    last = rows[-1] if rows else None
    return {
        "me_today": me_today,
        "peer_today": peer_today,
        "last_side": last.get("side") if last else None,
        "last_text": (last.get("text") or "") if last else "",
        "last_kind": (last.get("_kind") or "") if last else "",
        "has_labels": has_labels,
        "n_rows": len(rows),
        "n_today": sum(1 for r in rows if r.get("_kind") == "today"),
        "rows_tail": [
            {"side": r.get("side"), "text": r.get("text"), "label": r.get("_label", ""), "kind": r.get("_kind", "")}
            for r in rows[-10:]
        ],
    }


def decide(spark: str, me_today, peer_today, last_side, relight: bool = False) -> tuple[str, str, str]:
    """核心决策表。返回 (action, result, reason)。

    action ∈ none | send | relight_send
    result ∈ done | waiting_peer | sent | sent_risk | broken | relight_sent | no_spark
    """
    if spark == "none":
        return "none", "no_spark", "无火花标识，不处理"
    if spark == "broken":
        if relight and me_today is not True:
            return "relight_send", "relight_sent", "火花已断；发送重燃消息（连续互发 3 天可恢复）"
        if me_today is True:
            return "none", "broken", "火花已断；今日我已发过（单独发无法当天续回）"
        return "none", "broken", "火花已断（昨天双方未完成互动），今天发也无法当天恢复"
    if spark == "lit":
        return "none", "done", "火花亮起：今日双方已互动，已续上"
    # spark == "dim"（灰火：今天还没完成双向互动）
    if me_today is True and peer_today is True:
        return "none", "done", "双方今日均已发（图标未刷新）"
    if me_today is True:
        if peer_today is True:
            return "none", "done", "双方今日均已发"
        return "none", "waiting_peer", "我已发、对方今日未发 → 等对方回复，不重复发"
    if peer_today is True:
        return "send", "sent", "对方已发、我今日未发 → 自动补发"
    if me_today is False and peer_today is False:
        return "send", "sent_risk", "双方今日都未发 → 我先发一条（对方仍未发则仍有断火风险）"
    if me_today is None and last_side == "self":
        return "none", "waiting_peer", "未取到消息时间，但最后一条是我发的 → 不重复发"
    if me_today is None and last_side == "peer":
        return "send", "sent", "未取到消息时间，最后一条是对方发来的 → 自动发送"
    return "send", "sent", "未取到消息时间且无消息记录 → 自动发送"


def render_template(tpl: str, name: str, days: int) -> str:
    now = now_local()
    out = str(tpl or "")
    out = out.replace("{name}", name or "")
    out = out.replace("{days}", str(days or ""))
    out = out.replace("{date}", now.strftime("%m-%d"))
    out = out.replace("{time}", now.strftime("%H:%M"))
    return out.strip()


def in_window(now: datetime.datetime, window) -> bool:
    try:
        start_s, end_s = str(window[0]), str(window[1])
        sh, sm = [int(x) for x in start_s.split(":")[:2]]
        eh, em = [int(x) for x in end_s.split(":")[:2]]
        cur = now.hour * 60 + now.minute
        a, b = sh * 60 + sm, eh * 60 + em
        if a <= b:
            return a <= cur <= b
        return cur >= a or cur <= b
    except Exception:
        return True


# ---------------------------------------------------------------------------
# 浏览器驱动
# ---------------------------------------------------------------------------
class NeedLogin(Exception):
    pass


class Bot:
    def __init__(self, cfg: dict, log=print):
        self.cfg = cfg
        self.log = log
        self.pw = None
        self.ctx = None
        self.page = None
        self.today = now_local().date()

    # ---- 生命周期 ----
    def start(self, headless: bool | None = None) -> None:
        from playwright.sync_api import sync_playwright

        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        self.pw = sync_playwright().start()
        self.browser = None
        self.storage_mode = False
        args = [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=msEdgeSidebarV2",
        ]

        # 云端模式：从 storage_state.json 恢复登录态（GitHub Actions 无持久化 profile）
        storage = (os.getenv("DOUYIN_STORAGE_STATE") or self.cfg.get("storage_state") or "").strip()
        if storage and Path(storage).is_file():
            hl = bool(self.cfg.get("headless", False)) if headless is None else bool(headless)
            if sys.platform.startswith("linux") and not os.getenv("DISPLAY"):
                hl = True
            self.browser = self.pw.chromium.launch(headless=hl, args=args)
            ua = self.cfg.get("user_agent") or (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
            self.ctx = self.browser.new_context(
                storage_state=str(storage),
                locale=self.cfg.get("locale", "zh-CN"),
                viewport=self.cfg.get("viewport") or {"width": 1280, "height": 860},
                user_agent=ua,
            )
            self.ctx.set_default_timeout(15000)
            self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
            self.storage_mode = True
            self.log("[cloud] 使用 storage_state 登录态：%s（headless=%s）" % (storage, hl))
            self._restore_cookies()
            return

        profile = self.cfg.get("profile_dir") or "profile"
        profile_dir = Path(profile)
        if not profile_dir.is_absolute():
            profile_dir = BASE / profile_dir
        profile_dir.mkdir(parents=True, exist_ok=True)

        launch_kwargs = dict(
            user_data_dir=str(profile_dir),
            headless=self.cfg.get("headless", False) if headless is None else headless,
            locale=self.cfg.get("locale", "zh-CN"),
            viewport=self.cfg.get("viewport") or {"width": 1280, "height": 860},
            args=args,
        )
        channel = (self.cfg.get("browser_channel") or "").strip()
        if channel:
            launch_kwargs["channel"] = channel
        self.ctx = self.pw.chromium.launch_persistent_context(**launch_kwargs)
        self.ctx.set_default_timeout(15000)
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        # 备份 Cookie 兜底（sessionid 可能是会话级 Cookie，关闭浏览器后持久化目录里可能丢失）
        self._restore_cookies()

    def close(self) -> None:
        try:
            if self.ctx:
                self._save_cookies()
        except Exception:
            pass
        try:
            if self.ctx:
                self.ctx.close()
        except Exception:
            pass
        try:
            if getattr(self, "browser", None):
                self.browser.close()
        except Exception:
            pass
        try:
            if self.pw:
                self.pw.stop()
        except Exception:
            pass
        self.ctx = self.page = self.pw = None
        self.browser = None

    def _cookie_file(self) -> Path:
        return RUNTIME_DIR / "cookies.json"

    def _save_cookies(self) -> None:
        cookies = [c for c in self.ctx.cookies() if "douyin" in (c.get("domain") or "")]
        if cookies:
            _save_json(self._cookie_file(), cookies)

    def _restore_cookies(self) -> None:
        cookies = _load_json(self._cookie_file(), [])
        if not isinstance(cookies, list) or not cookies:
            return
        try:
            have = {(c.get("name"), c.get("domain")) for c in self.ctx.cookies()}
            add = []
            for c in cookies:
                if (c.get("name"), c.get("domain")) in have:
                    continue
                item = {k: c.get(k) for k in ("name", "value", "domain", "path", "httpOnly", "secure", "sameSite", "expires") if k in c}
                if item.get("sameSite") not in (None, "Strict", "Lax", "None"):
                    item.pop("sameSite", None)
                if item.get("expires") in ("", None) or (isinstance(item.get("expires"), (int, float)) and item["expires"] <= 0):
                    item.pop("expires", None)
                add.append(item)
            if add:
                self.ctx.add_cookies(add)
        except Exception as exc:
            self.log("[warn] 恢复 Cookie 备份失败：%s" % exc)

    # ---- 登录 ----
    def login_check(self) -> tuple[bool, str]:
        page = self.page
        try:
            cookies = self.ctx.cookies("https://www.douyin.com")
        except Exception:
            cookies = self.ctx.cookies()
        names = {c.get("name") for c in cookies if c.get("value")}
        has_session = bool(names & {"sessionid", "sessionid_ss", "sid_guard", "uid_tt"})
        body = ""
        try:
            body = page.inner_text("body")[:1500]
        except Exception:
            pass
        modal = ("扫码登录" in body and "验证码登录" in body) or "登录后免费畅享" in body
        if modal:
            return False, "页面显示登录弹层（需扫码登录）"
        if not has_session:
            return False, "缺少登录 Cookie（sessionid）"
        return True, "已登录"

    def login_interactive(self, timeout_sec: int = 300) -> int:
        """打开登录页，等待用户扫码；登录成功后保存 Cookie 并退出。"""
        self.start(headless=False)
        try:
            self.page.goto(self.cfg.get("login_url") or self.cfg.get("chat_url"), wait_until="commit", timeout=60000)
            self.log("已打开抖音登录页，请用抖音 App 扫码登录（窗口关闭或 %d 秒后超时）…" % timeout_sec)
            deadline = time.time() + timeout_sec
            while time.time() < deadline:
                time.sleep(2)
                try:
                    ok, why = self.login_check()
                except Exception:
                    ok, why = False, "页面加载中"
                if ok:
                    time.sleep(2)
                    self._save_cookies()
                    try:
                        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
                        sp = RUNTIME_DIR / "storage_state.json"
                        self.ctx.storage_state(path=str(sp))
                        self.log("登录态已导出：%s" % sp)
                    except Exception as exc:
                        self.log("[warn] 导出 storage_state 失败：%s" % exc)
                    self.log("登录成功：%s（Cookie 已保存到 profile 与 runtime/cookies.json）" % why)
                    return 0
            self.log("登录超时：%d 秒内未检测到登录成功" % timeout_sec)
            return 3
        finally:
            self.close()

    # ---- 聊天页 ----
    def wait_chat_ready(self, timeout_sec: int = 50) -> tuple[bool, str]:
        page = self.page
        try:
            page.goto(self.cfg.get("chat_url") or "https://www.douyin.com/chat", wait_until="commit", timeout=60000)
        except Exception as exc:
            return False, "打开聊天页失败：%s" % str(exc)[:120]
        deadline = time.time() + timeout_sec
        logged_out_since = None
        while time.time() < deadline:
            page.wait_for_timeout(2000)
            try:
                body = page.inner_text("body")[:1500]
            except Exception:
                body = ""
            if ("扫码登录" in body and "验证码登录" in body) or "登录后免费畅享" in body:
                logged_out_since = logged_out_since or time.time()
                if time.time() - logged_out_since >= 6:
                    return False, "未登录（页面为扫码登录弹层）"
                continue
            try:
                self.inject_lib()
                n = int(page.evaluate("() => (window.__dy ? window.__dy.collect().length : 0)") or 0)
            except Exception:
                n = 0
            if n > 0:
                return True, "会话列表已就绪（%d 行）" % n
        return False, "等待会话列表超时（%d 秒）" % timeout_sec

    def inject_lib(self) -> None:
        self.page.evaluate(JS_LIB)

    # ---- 扫描会话列表 ----
    def scan_conversations(self, log=None) -> list[dict]:
        log = log or self.log
        page = self.page
        self.inject_lib()
        page.evaluate("() => window.__dy.scrollTop()")
        page.wait_for_timeout(600)
        all_rows: dict[str, dict] = {}
        max_scrolls = int(self.cfg.get("max_scrolls") or 25)
        for i in range(max_scrolls + 1):
            try:
                items = page.evaluate("() => window.__dy.collect()") or []
            except Exception:
                items = []
            for it in items:
                name = it.get("name")
                if name and name not in all_rows:
                    all_rows[name] = it
            if i >= max_scrolls:
                break
            try:
                more = page.evaluate("() => window.__dy.scroll()")
            except Exception:
                more = False
            if not more:
                break
            page.wait_for_timeout(550)
        rows = list(all_rows.values())
        log("[scan] 共扫到 %d 个会话，其中有火花标识 %d 个" % (
            len(rows), sum(1 for r in rows if r.get("hasStreak"))))
        return rows

    # ---- 打开会话 ----
    def find_row_rect(self, name: str, max_scrolls: int | None = None):
        page = self.page
        rect = page.evaluate("(n) => window.__dy.rowRect(n)", name)
        if rect:
            return rect
        page.evaluate("() => window.__dy.scrollTop()")
        page.wait_for_timeout(500)
        limit = int(max_scrolls if max_scrolls is not None else (self.cfg.get("max_scrolls") or 25))
        for _ in range(limit + 1):
            rect = page.evaluate("(n) => window.__dy.rowRect(n)", name)
            if rect:
                return rect
            try:
                more = page.evaluate("() => window.__dy.scroll()")
            except Exception:
                more = False
            if not more:
                break
            page.wait_for_timeout(400)
        return None

    def open_conversation(self, name: str) -> bool:
        page = self.page
        rect = self.find_row_rect(name)
        if not rect:
            return False
        page.mouse.click(rect["x"], rect["y"])
        for _ in range(12):
            page.wait_for_timeout(350)
            try:
                st = page.evaluate("() => window.__dy.composerState()")
            except Exception:
                st = {}
            if st.get("found"):
                page.wait_for_timeout(500)
                return True
        return False

    # ---- 读取当前会话消息 ----
    def snapshot_messages(self, wait_sec: float = 6.0) -> dict:
        page = self.page
        deadline = time.time() + wait_sec
        snap = {"ok": False, "rows": [], "labels": []}
        while time.time() < deadline:
            try:
                snap = page.evaluate("() => window.__dy.messages()") or snap
            except Exception:
                snap = {"ok": False, "rows": [], "labels": []}
            if snap.get("ok") and snap.get("rows"):
                break
            page.wait_for_timeout(500)
        return snap

    # ---- 发送消息 ----
    def _composer_state(self) -> dict:
        try:
            return self.page.evaluate("() => window.__dy.composerState()") or {}
        except Exception:
            return {}

    def _first_visible(self, selectors):
        for sel in selectors:
            loc = self.page.locator(sel).first
            try:
                if loc.count() > 0 and loc.is_visible():
                    return loc, sel
            except Exception:
                continue
        return None, None

    def send_message(self, text: str) -> tuple[bool, str]:
        page = self.page
        comp, used = self._first_visible(COMPOSER_SELECTORS)
        if comp is None:
            return False, "未找到消息输入框"
        try:
            comp.click(timeout=3000)
            page.wait_for_timeout(200)
            page.keyboard.insert_text(text)
        except Exception as exc:
            return False, "输入框写入失败：%s" % str(exc)[:80]
        page.wait_for_timeout(350)
        st = self._composer_state()
        if not st.get("found"):
            return False, "输入框消失"
        if st.get("empty"):
            return False, "文字没有写进输入框"
        # 优先点发送按钮，其次 Enter
        clicked = False
        btn, bsel = self._first_visible(SEND_BTN_SELECTORS)
        if btn is not None:
            try:
                btn.click(timeout=2500)
                clicked = True
            except Exception:
                clicked = False
        if not clicked:
            try:
                page.keyboard.press("Enter")
            except Exception:
                pass
        # 确认：输入框被清空 = 已发出（客户端层面）
        for _ in range(12):
            page.wait_for_timeout(350)
            st2 = self._composer_state()
            if st2.get("found") and st2.get("empty"):
                return True, "已发送（输入框已清空%s）" % ("，按钮=" + bsel if bsel else "，Enter")
        # 再兜底按一次 Enter
        try:
            page.keyboard.press("Enter")
        except Exception:
            pass
        for _ in range(8):
            page.wait_for_timeout(350)
            st2 = self._composer_state()
            if st2.get("found") and st2.get("empty"):
                return True, "已发送（补按 Enter 后输入框清空）"
        return False, "发送未确认：输入框仍有内容"


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def _pick_template(cfg: dict, name: str, days: int, relight: bool = False) -> str:
    friend_cfg = (cfg.get("friends") or {}).get(name) or {}
    key = "relight_templates" if relight else "message_templates"
    tpls = friend_cfg.get(key) or friend_cfg.get("messages") or cfg.get(key) or ["模块检测到未续火花，已自动发送本消息续火花，祝您生活愉快！"]
    if isinstance(tpls, str):
        tpls = [tpls]
    tpl = random.choice(list(tpls))
    return render_template(tpl, name, days)


def _result_from_rows(rows: list[dict], today: datetime.date, state: dict, cfg: dict,
                      dry_run: bool, force: bool, only: list[str], log=print) -> tuple[list[dict], dict]:
    """纯逻辑部分：根据扫描到的会话行 + 历史账本，产出每个候选的检测结论与动作（不操作浏览器）。"""
    history = state.get("friends") or {}
    friends_cfg = cfg.get("friends") or {}
    exclude = set(cfg.get("exclude") or [])
    include = set(cfg.get("include_only") or [])
    out = []
    for row in rows:
        name = row.get("name") or ""
        if not name:
            continue
        if include and name not in include:
            continue
        if name in exclude:
            continue
        if only and name not in only:
            continue
        hist = history.get(name)
        spark, days = classify_spark(row, hist, today)
        pinned_force = bool(cfg.get("pinned_force")) and bool(row.get("isPinned"))
        if pinned_force and spark == "none":
            spark, days = "dim", days
        # 只有断火（broken）才会进入「重燃中 x/y」；亮/灰火花的 x/y 文案不是重燃进度，忽略
        rp = parse_relight_progress(" ".join([str(row.get("sparkText") or ""), str(row.get("rowText") or "")])) if spark == "broken" else None
        item = {
            "name": name, "spark": spark, "days": days,
            "relight_done": rp[0] if rp else 0, "relight_need": rp[1] if rp else 0,
            "is_pinned": bool(row.get("isPinned")),
            "needs_open": spark in ("dim", "broken") or (spark == "lit" and cfg.get("verify_lit")) or bool(friends_cfg.get(name, {}).get("force_check")),
            "me_today": None, "peer_today": None, "last_side": None, "last_text": "",
            "action": "none", "result": "no_spark", "reason": "", "sent_text": "",
            "detail": "", "ok": True,
        }
        out.append(item)
    return out, {"history": history}


def apply_decision(item: dict, ana: dict | None, cfg: dict, relight: bool = False) -> None:
    """把消息分析结果喂给 decide()，写入 item。"""
    spark = item["spark"]
    if ana is not None:
        item["me_today"] = ana.get("me_today")
        item["peer_today"] = ana.get("peer_today")
        item["last_side"] = ana.get("last_side")
        item["last_text"] = ana.get("last_text") or ""
    if spark == "lit":
        action, result, reason = decide("lit", True, True, "self", relight)
    else:
        action, result, reason = decide(spark, item.get("me_today"), item.get("peer_today"), item.get("last_side"), relight)
    item["action"] = action
    item["result"] = result
    item["reason"] = reason
    item["detail"] = reason


def summarize(items: list[dict], status: str, error: str = "") -> dict:
    tracked = [i for i in items if i["spark"] in ("lit", "dim", "broken")]
    done = [i for i in tracked if i["result"] == "done"]
    waiting = [i for i in tracked if i["result"] == "waiting_peer"]
    sent = [i for i in tracked if i["result"] in ("sent", "sent_risk", "relight_sent")]
    broken = [i for i in tracked if i["result"] == "broken"]
    failed = [i for i in tracked if i["result"] in ("send_failed", "open_failed")]
    skipped = [i for i in tracked if i["result"] in ("skipped_window", "skipped_max")]
    # 只有「我该发 / 我已发却没发出去」才算失败；对方没发导致断火、但我发了 → 成功
    unsent = [
        i for i in tracked
        if i.get("me_today") is False
        and i["result"] not in ("sent", "sent_risk", "relight_sent")
        and i.get("action") not in ("sent",)
    ]
    if status != "ok":
        state = "fail"
    elif failed or skipped or unsent:
        state = "fail"
    else:
        state = "ok"
    kept = len(done) + len(waiting) + len(sent)
    relight_n = sum(1 for i in tracked if i["result"] == "broken" and i.get("relight_need"))
    broken_day = len(broken) - relight_n
    summary = "已续 %d · 重燃中 %d · 当天断火 %d" % (kept, relight_n, broken_day)
    if sent:
        summary += " · 我新发 %d" % len(sent)
    if waiting:
        summary += " · 等对方 %d" % len(waiting)
    if failed or skipped:
        summary += " · 发送失败 %d" % (len(failed) + len(skipped))
    if not tracked and state == "ok":
        summary = "今日没有需要续的火花（已扫描 %d 个会话）" % sum(1 for i in items if i.get("scanned", True))
    return {
        "state": state,
        "summary": summary,
        "counts": {
            "tracked": len(tracked), "kept": kept, "done": len(done), "waiting": len(waiting),
            "sent": len(sent), "broken": len(broken), "failed": len(failed), "skipped": len(skipped),
            "scanned": sum(1 for i in items if i.get("scanned", True)),
        },
        "error": error,
    }


def _update_state(state: dict, today: str, items: list[dict], sent_names: list[str]) -> None:
    fr = state.setdefault("friends", {})
    for it in items:
        name = it["name"]
        if it["spark"] == "none" and it["result"] == "no_spark":
            continue
        entry = fr.get(name) or {}
        entry["last_date"] = today
        entry["last_spark"] = it["spark"] if it["result"] not in ("broken",) else "broken"
        entry["last_days"] = int(it.get("days") or 0)
        entry["last_result"] = it.get("result")
        entry["last_action"] = it.get("action")
        entry["last_me"] = it.get("me_today")
        entry["last_peer"] = it.get("peer_today")
        entry["updated_at"] = now_local().strftime("%Y-%m-%d %H:%M:%S")
        fr[name] = entry
    sent_map = state.setdefault("sent", {})
    lst = sent_map.setdefault(today, [])
    for n in sent_names:
        if n not in lst:
            lst.append(n)
    # 清理 14 天前的发送记录
    try:
        cutoff = (now_local().date() - datetime.timedelta(days=14)).isoformat()
        for d in list(sent_map.keys()):
            if d < cutoff:
                sent_map.pop(d, None)
    except Exception:
        pass
    # 清理 14 天没再出现的旧名字（改备注/删除好友/彻底不续的旧记录），避免账本越长越大
    try:
        cutoff_d = (now_local().date() - datetime.timedelta(days=14)).isoformat()
        for n in list(fr.keys()):
            if str((fr.get(n) or {}).get("last_date") or "") < cutoff_d:
                fr.pop(n, None)
    except Exception:
        pass


def run_browser_job(cfg: dict, args, log=print) -> dict:
    """完整浏览器流程：登录检查 → 扫描 → 逐个检测 → 决策 → 发送 → 输出结果 dict。"""
    today = now_local().date()
    today_s = today.isoformat()
    state = _load_json(STATE_FILE, {"version": 1, "friends": {}, "sent": {}})
    if not isinstance(state, dict):
        state = {"version": 1, "friends": {}, "sent": {}}
    state.setdefault("friends", {})
    state.setdefault("sent", {})
    sent_today = list(state.get("sent", {}).get(today_s) or [])

    dry_run = bool(args.dry_run)
    force = bool(args.force)
    only = [x.strip() for x in (args.only or "").split(",") if x.strip()]
    relight = bool(cfg.get("relight")) and not getattr(args, "no_relight", False)

    bot = Bot(cfg, log=log)
    result = {
        "date": today_s, "at": now_local().strftime("%H:%M"),
        "status": "error", "ok": False, "error": "",
        "dry_run": dry_run, "friends": [], "sent": [],
    }
    try:
        bot.start(headless=cfg.get("headless", False))
        ok, why = bot.login_check()
        if not ok and args.login:
            return result
        ready, rwhy = bot.wait_chat_ready(timeout_sec=55)
        if not ready:
            low = rwhy.lower()
            if "未登录" in rwhy or "扫码" in rwhy:
                result["status"] = "need_login"
                result["error"] = rwhy
                log("[login] %s" % rwhy)
            else:
                result["status"] = "error"
                result["error"] = rwhy
                log("[chat] 页面未就绪：%s" % rwhy)
            return result

        # 保存一次 Cookie 备份
        try:
            bot._save_cookies()
        except Exception:
            pass

        rows = bot.scan_conversations(log=log)
        items, _ = _result_from_rows(rows, today, state, cfg, dry_run, force, only, log=log)

        # inspect: 抓原始结构
        if args.inspect:
            INSPECT_DIR.mkdir(parents=True, exist_ok=True)
            dump = {
                "at": now_local().strftime("%Y-%m-%d %H:%M:%S"),
                "url": bot.page.url,
                "rows": rows,
                "debug_rows": bot.page.evaluate("() => window.__dy.debugRows()"),
                "list_html": "",
                "messages": [],
            }
            try:
                dump["list_html"] = bot.page.evaluate("() => { const r = window.__dy.debugRows(); const el = document.querySelector('[class*=\"conversationConversationItemwrapper\"]'); return (el && el.parentElement) ? el.parentElement.outerHTML.slice(0, 8000) : ''; }")
            except Exception:
                pass
            _save_json(INSPECT_DIR / "conversations.json", dump)
            try:
                bot.page.screenshot(path=str(INSPECT_DIR / "conversations.png"))
            except Exception:
                pass
            probe_names = [i["name"] for i in items if i["spark"] in ("dim", "broken", "lit")][: int(args.inspect_friends)]
            for nm in probe_names:
                opened = bot.open_conversation(nm)
                rec = {"name": nm, "opened": opened}
                if opened:
                    snap = bot.snapshot_messages(wait_sec=6)
                    rec["snapshot"] = snap
                    rec["analysis"] = analyze_messages(snap, today)
                    try:
                        bot.page.screenshot(path=str(INSPECT_DIR / ("chat_%s.png" % re.sub(r"[^\w\u4e00-\u9fff-]", "_", nm))))
                        rec["debug_html"] = bot.page.evaluate("() => { const rows = [...document.querySelectorAll('div[data-message-server-id]')]; return rows.slice(-3).map(r => r.outerHTML.slice(0, 1200)); }")
                        rec["attrs"] = bot.page.evaluate("() => { const rows = [...document.querySelectorAll('div[data-message-server-id]')]; return rows.slice(0, 5).map(r => ({attrs: r.getAttributeNames(), html: r.outerHTML.slice(0, 400)})); }")
                    except Exception:
                        pass
                dump["messages"].append(rec)
            _save_json(INSPECT_DIR / "conversations.json", dump)
            log("[inspect] 已写入 %s" % (INSPECT_DIR / "conversations.json"))

        sends_done = 0
        max_sends = int(cfg.get("max_sends") or 20)
        interval = cfg.get("send_interval_sec") or [6, 14]
        scan_count = len(rows)

        for it in items:
            name = it["name"]
            it["scanned"] = True
            if it["spark"] == "none":
                continue
            # 1) 需要时打开会话读消息（lit 默认不打开）
            ana = None
            if it["needs_open"]:
                opened = bot.open_conversation(name)
                if not opened:
                    it["result"] = "open_failed"
                    it["detail"] = "找不到或打不开该会话（可能被置顶/列表虚拟化/改名）"
                    it["ok"] = False
                    continue
                snap = bot.snapshot_messages(wait_sec=6)
                ana = analyze_messages(snap, today)
                it["snap_ok"] = bool(snap.get("ok"))
                it["has_labels"] = ana.get("has_labels")
                if it["spark"] == "broken" and not it.get("relight_need"):
                    rp = parse_relight_hints(snap.get("relightHints") or [])
                    if rp:
                        it["relight_done"], it["relight_need"] = rp[0], rp[1]
            # 2) 决策
            apply_decision(it, ana, cfg, relight=relight)
            if ana is not None:
                extra = []
                if ana.get("last_side"):
                    extra.append("最后一条：%s" % ("我" if ana["last_side"] == "self" else "对方"))
                if ana.get("me_today") is not None:
                    extra.append("我今日%s已发" % ("" if ana["me_today"] else "未"))
                if ana.get("peer_today") is not None:
                    extra.append("对方今日%s已发" % ("" if ana["peer_today"] else "未"))
                if extra:
                    it["detail"] = it["reason"] + "（" + "，".join(extra) + "）"
                else:
                    it["detail"] = it["reason"] + "（未解析到今日消息时间）"
            if it["spark"] == "broken" and it.get("relight_need"):
                prog = "重燃中 %d/%d" % (int(it.get("relight_done") or 0), int(it.get("relight_need") or 0))
                if prog not in (it.get("detail") or ""):
                    it["detail"] = ((it.get("detail") or "") + " · " + prog).strip(" ·")

            # 3) 发送
            if it["action"] in ("send", "relight_send"):
                if dry_run:
                    it["result"] = "dry_" + ("send" if it["action"] == "send" else "relight_send")
                    it["detail"] += " · [演练] 未实际发送"
                    continue
                if name in sent_today:
                    it["result"] = "waiting_peer"
                    it["action"] = "none"
                    it["detail"] = "今日已自动发送过，不重复发"
                    continue
                # 发送前实时判断时间窗（云端任务可能提前开始扫描，扫描完已在窗口内）
                window_ok = in_window(now_local(), cfg.get("send_window") or ["23:30", "23:59"]) or force
                if not window_ok:
                    it["result"] = "skipped_window"
                    it["detail"] += " · 不在发送时间窗 %s~%s，未发送" % tuple(cfg.get("send_window") or ["23:30", "23:59"])
                    continue
                if sends_done >= max_sends:
                    it["result"] = "skipped_max"
                    it["detail"] += " · 达到单次发送上限 %d，未发送" % max_sends
                    continue
                text = _pick_template(cfg, name, int(it.get("days") or 0), relight=(it["action"] == "relight_send"))
                ok_send, detail = bot.send_message(text)
                if ok_send:
                    sends_done += 1
                    sent_today.append(name)
                    it["sent_text"] = text
                    it["action"] = "sent"
                    it["detail"] += " → 已发送「%s」" % text
                    it["ok"] = True
                    log("[send] %s ← 「%s」 %s" % (name, text, detail))
                    lo, hi = int(interval[0]), int(interval[1])
                    if sends_done < max_sends:
                        time.sleep(random.uniform(max(1, lo), max(lo, hi)))
                else:
                    it["result"] = "send_failed"
                    it["action"] = "failed"
                    it["detail"] += " → 发送失败：%s" % detail
                    it["ok"] = False
                    log("[send-fail] %s：%s" % (name, detail))
            elif it["action"] == "none":
                log("[keep] %s（%s）：%s" % (name, it["result"], it["detail"]))

        # 汇总
        all_items = items
        for it in all_items:
            if it["spark"] == "none":
                it["detail"] = "无火花标识，不处理"
        sumy = summarize(all_items, "ok", "")
        if not any(i["spark"] != "none" for i in all_items):
            sumy["counts"]["scanned"] = scan_count
            sumy["summary"] = "今日没有需要续的火花（已扫描 %d 个会话）" % scan_count
        if dry_run:
            sumy["summary"] = "[演练] " + sumy["summary"]
        result.update(sumy)
        result["status"] = "ok"
        result["ok"] = sumy["state"] == "ok"
        result["friends"] = all_items
        result["sent"] = sent_today
        result["scanned"] = scan_count
        _update_state(state, today_s, all_items, sent_today)
        return result
    except NeedLogin as exc:
        result["status"] = "need_login"
        result["error"] = str(exc)
        return result
    except Exception as exc:
        import traceback
        traceback.print_exc()
        result["status"] = "error"
        result["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        return result
    finally:
        try:
            bot.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------
def selftest() -> int:
    today = datetime.date(2027, 1, 2)  # 周六
    fails = []

    def chk(cond, msg):
        if not cond:
            fails.append(msg)
        print(("  PASS " if cond else "  FAIL ") + msg)

    print("[1] 时间标签解析")
    chk(parse_label_kind("今天 23:10", today) == "today", "今天 23:10 → today")
    chk(parse_label_kind("23:10", today) == "today", "裸 23:10 → today")
    chk(parse_label_kind("刚刚", today) == "today", "刚刚 → today")
    chk(parse_label_kind("昨天 23:10", today) == "past", "昨天 23:10 → past")
    chk(parse_label_kind("1月1日 22:00", today) == "past", "1月1日 → past")
    chk(parse_label_kind("1月2日 00:10", today) == "today", "1月2日 → today")
    chk(parse_label_kind("周六 12:00", today) == "today", "周六（当天）→ today")
    chk(parse_label_kind("周五 12:00", today) == "past", "周五 → past")

    print("[2] 火花分类")
    lit = {"hasStreak": True, "iconSrc": "https://x/streak-active.png", "sparkText": "128", "days": 128, "rowText": "张三 128天"}
    gray = {"hasStreak": True, "iconSrc": "https://x/streak-gray.png", "sparkText": "128", "days": 128, "rowText": "张三 128天"}
    soon = {"hasStreak": True, "iconSrc": "https://x/streak-gray.png", "sparkText": "即将熄灭", "days": 128, "rowText": "火花即将熄灭，快互动"}
    dead = {"hasStreak": True, "iconSrc": "https://x/streak-broken.png", "sparkText": "已熄灭", "days": 128, "rowText": "火花已熄灭"}
    plain = {"hasStreak": False, "iconSrc": "", "sparkText": "", "days": 0, "rowText": "张三 你好"}
    chk(classify_spark(lit, None, today)[0] == "lit", "亮 → lit")
    chk(classify_spark(gray, None, today)[0] == "dim", "灰 → dim")
    chk(classify_spark(soon, None, today)[0] == "dim", "即将熄灭 → dim（不是 broken）")
    chk(classify_spark(dead, None, today)[0] == "broken", "已熄灭 → broken")
    chk(classify_spark(plain, None, today)[0] == "none", "无标识且无历史 → none")
    hist = {"last_date": "2027-01-01", "last_days": 128, "last_spark": "lit"}
    chk(classify_spark(plain, hist, today)[0] == "broken", "昨天还有火花、今天标识消失 → 推断 broken")
    chk(classify_spark(plain, {"last_date": "2026-12-20", "last_days": 128, "last_spark": "lit"}, today)[0] == "none", "很久以前的历史不推断 broken")

    print("[2b] 重燃进度解析（重燃中 x/y）")
    chk(parse_relight_progress("冯昊哲 重燃中 2/3") == (2, 3), "重燃中 2/3 → (2,3)")
    chk(parse_relight_progress("重燃中：1/3") == (1, 3), "重燃中：1/3 → (1,3)")
    chk(parse_relight_progress("火花已断 重燃 0/3") == (0, 3), "重燃 0/3 → (0,3)")
    chk(parse_relight_progress("互发消息 2/3 天可恢复火花") == (2, 3), "上下文含「互发/恢复」的 x/y → (2,3)")
    chk(parse_relight_progress("今天吃了 2/3 个苹果") is None, "普通聊天 2/3 不误判")
    chk(parse_relight_progress("重燃中 5/3") is None, "x>y 非法不解析")
    chk(parse_relight_hints(["晚上好", "重燃中 2/3", "哈哈哈"]) == (2, 3), "hints 列表里找到进度")
    chk(classify_spark({"hasStreak": True, "iconSrc": "", "sparkText": "重燃中 2/3", "days": 0,
                        "rowText": "冯昊哲 重燃中 2/3"}, None, today)[0] == "broken", "重燃中仍按断火状态 broken 处理")

    print("[3] 消息分析")
    snap = {
        "ok": True,
        "rows": [
            {"side": "self", "text": "晚安", "top": 100},
            {"side": "peer", "text": "早", "top": 160},
            {"side": "peer", "text": "续火花", "top": 220},
        ],
        "labels": [
            {"text": "昨天 23:40", "top": 70},
            {"text": "今天 08:01", "top": 130},
        ],
    }
    a = analyze_messages(snap, today)
    chk(a["me_today"] is False, "我今日未发")
    chk(a["peer_today"] is True, "对方今日已发")
    chk(a["last_side"] == "peer", "最后一条是对方")
    snap2 = {
        "ok": True,
        "rows": [
            {"side": "peer", "text": "早", "top": 100},
            {"side": "self", "text": "续个火花", "top": 160},
        ],
        "labels": [{"text": "昨天 23:40", "top": 70}, {"text": "23:20", "top": 130}],
    }
    a2 = analyze_messages(snap2, today)
    chk(a2["me_today"] is True and a2["peer_today"] is False, "我已发 / 对方未发")
    a3 = analyze_messages({"ok": True, "rows": [{"side": "self", "text": "x", "top": 10}], "labels": []}, today)
    chk(a3["me_today"] is None and a3["peer_today"] is None and a3["last_side"] == "self", "无时间标签 → None + last_side=self")

    print("[4] 决策表")
    cases = [
        (("lit", True, True, "self"), ("none", "done")),
        (("dim", True, False, "self"), ("none", "waiting_peer")),
        (("dim", False, True, "peer"), ("send", "sent")),
        (("dim", False, False, "peer"), ("send", "sent_risk")),
        (("dim", None, None, "self"), ("none", "waiting_peer")),
        (("dim", None, None, "peer"), ("send", "sent")),
        (("broken", True, False, "self"), ("none", "broken")),
        (("broken", False, True, "peer"), ("none", "broken")),
        (("none", False, False, None), ("none", "no_spark")),
    ]
    for args_, want in cases:
        got = decide(*args_)
        chk((got[0], got[1]) == want, "decide%s → %s（实际 %s / %s）" % (args_, want, got[0], got[1]))
    got = decide("broken", False, False, "peer", relight=True)
    chk((got[0], got[1]) == ("relight_send", "relight_sent"), "broken + relight → relight_send")

    print("[5] 发送时间窗（默认 23:30~23:59）")
    dw = DEFAULT_CONFIG["send_window"]
    chk(in_window(datetime.datetime(2027, 1, 2, 23, 30), dw) is True, "23:30 在窗口内")
    chk(in_window(datetime.datetime(2027, 1, 2, 23, 29), dw) is False, "23:29 不在窗口内")
    chk(in_window(datetime.datetime(2027, 1, 2, 22, 0), dw) is False, "22:00 不在窗口内")
    chk(in_window(datetime.datetime(2027, 1, 2, 23, 59), dw) is True, "23:59 在窗口内")
    chk(in_window(datetime.datetime(2027, 1, 3, 0, 5), ["23:25", "00:30"]) is True, "跨午夜窗口 00:05 在内")

    print("[6] 汇总")
    items = [
        {"spark": "lit", "result": "done"},
        {"spark": "dim", "result": "waiting_peer"},
        {"spark": "dim", "result": "sent"},
        {"spark": "broken", "result": "broken"},
    ]
    s = summarize(items, "ok")
    chk(s["state"] == "ok" and s["counts"]["kept"] == 3 and s["counts"]["broken"] == 1 and s["counts"]["sent"] == 1, "含断火但对方没发 → 仍算成功(ok)，计数正确")
    s2 = summarize([{"spark": "dim", "result": "send_failed"}], "ok")
    chk(s2["state"] == "fail" and s2["counts"]["failed"] == 1, "发送失败 → fail，计数正确")
    s3 = summarize([{"spark": "lit", "result": "done"}], "ok")
    chk(s3["state"] == "ok", "全部正常 → ok")
    s4 = summarize([{"spark": "broken", "result": "broken", "me_today": True}], "ok")
    chk(s4["state"] == "ok", "已断火但今天我发了 → 成功")
    s5 = summarize([{"spark": "broken", "result": "broken", "me_today": False}], "ok")
    chk(s5["state"] == "fail", "已断火且今天我没发 → 失败")
    s6 = summarize([{"spark": "dim", "result": "sent_risk", "me_today": False, "action": "sent"}], "ok")
    chk(s6["state"] == "ok", "自动补发成功 → 成功")

    print("")
    print("自检结果：%s（%d 项失败）" % ("全部通过 ✅" if not fails else "存在失败 ❌", len(fails)))
    for f in fails:
        print("  - " + f)
    return 0 if not fails else 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def print_status() -> int:
    data = _load_json(LAST_RESULT, None)
    if not data:
        print("暂无上次运行结果（last_result.json 不存在）")
        return 1
    print("时间：%s %s" % (data.get("date"), data.get("at")))
    print("状态：%s ｜ %s" % (data.get("status"), data.get("summary") or data.get("error") or ""))
    for it in data.get("friends") or []:
        if it.get("spark") in (None, "none"):
            continue
        print("  - %s：火花 %s 天 / %s / 我今日=%s 对方今日=%s / 动作=%s → %s ｜ %s" % (
            it.get("name"), it.get("days"), it.get("spark"), it.get("me_today"), it.get("peer_today"),
            it.get("action"), it.get("result"), it.get("detail")))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="抖音聊天火花自动续火（网页版私信，Playwright + Edge）")
    ap.add_argument("--login", action="store_true", help="打开浏览器扫码登录")
    ap.add_argument("--inspect", action="store_true", help="抓取会话/消息原始结构，便于校准选择器")
    ap.add_argument("--inspect-friends", type=int, default=2, help="inspect 模式打开的会话数量")
    ap.add_argument("--dry-run", action="store_true", help="只检测与决策，不发送")
    ap.add_argument("--force", action="store_true", help="忽略发送时间窗（手动补发）")
    ap.add_argument("--only", default="", help="只处理这些昵称（逗号分隔）")
    ap.add_argument("--no-relight", action="store_true", help="禁用断火重燃发送")
    ap.add_argument("--status", action="store_true", help="查看上次结果")
    ap.add_argument("--selftest", action="store_true", help="离线自检")
    ap.add_argument("--config", default="", help="指定配置文件路径")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if args.status:
        return print_status()

    global CONFIG_FILE
    if args.config:
        CONFIG_FILE = Path(args.config)
    cfg = load_config()

    if args.login:
        bot = Bot(cfg)
        rc = bot.login_interactive(timeout_sec=int(os.getenv("DOUYIN_LOGIN_TIMEOUT", "300")))
        return rc

    # 单实例锁
    lock_file = RUNTIME_DIR / "run.lock"
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if lock_file.exists() and time.time() - lock_file.stat().st_mtime > 1800:
            lock_file.unlink()
        fd = os.open(str(lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    except FileExistsError:
        print("已有另一个抖音续火花任务在运行（runtime/run.lock），退出")
        return 5
    except Exception:
        pass

    try:
        t0 = time.time()
        print("=" * 64)
        print("[%s] 抖音火花任务开始（dry_run=%s force=%s）" % (
            now_local().strftime("%Y-%m-%d %H:%M:%S"), args.dry_run, args.force))
        res = run_browser_job(cfg, args, log=print)
        res["elapsed_s"] = round(time.time() - t0, 1)
        if not args.inspect and not args.dry_run:
            _save_json(LAST_RESULT, res)
        elif args.inspect or args.dry_run:
            _save_json(LAST_RESULT, res)
        print("[%s] 完成：status=%s state=%s ｜ %s%s（%.1f 秒）" % (
            now_local().strftime("%Y-%m-%d %H:%M:%S"), res.get("status"), res.get("state"),
            res.get("summary") or "", (" ｜ " + res.get("error")) if res.get("error") else "",
            res.get("elapsed_s") or 0))
        if res.get("status") == "need_login":
            return 3
        if res.get("status") != "ok":
            return 4
        if res.get("state") == "fail":
            return 2
        if res.get("state") == "warn" and res.get("counts", {}).get("failed"):
            return 2
        return 0
    finally:
        try:
            lock_file.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
