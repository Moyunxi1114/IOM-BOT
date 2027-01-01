# -*- coding: utf-8 -*-
"""卡牌图鉴纯逻辑：数据读写、统计、实机核对结果落盘与 Card 脚本拾取同步。

数据文件固定为「程序/项目根目录/data/card_compendium.json」（BASE_DIR/data，
不是打包静态资源 DATA_DIR），只由实机核对与 Card 脚本同步写入，界面只读。
本模块不依赖引擎/界面，可单独测试。
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import threading
import time
from datetime import datetime, timedelta

from .card_combine import (
    _all_targets, _load_catalog, extract_card_tier, match_detail_title,
    parse_card_progress, resolve_card_name, CATALOG_PATH,
)
from .card_text import parse_card_text
from .config import CARD_COMPENDIUM_PATH, LOGS_DIR

SCHEMA_VERSION = 1

STATUS_NOT_MAXED = "not_maxed"
STATUS_MAXED = "maxed"
STATUS_UNOWNED = "unowned"
STATUS_UNKNOWN = "unknown"

SOURCE_LIVE = "live_check"
SOURCE_PICKUP = "card_pickup"

NOTE_LOCKED_MISC = "未解锁 · 无卡位"
DEFAULT_UNOWNED_NOTE = ""

_FOUND_RE = re.compile(r"^You found a (.+?) Polychrome Shard! \((\d{1,2})/10\)")
_GOT_RE = re.compile(r"^Got: (.+?) Infernal Shard! \((\d{1,2})/10\)")
_CARD_RE = re.compile(r"^You found the (.+?) Card!")
_LOCK = threading.Lock()
_SIG_CACHE = {"path": None, "mtime": None, "sig": ""}


# ---------------------------------------------------------------- 时间 / 卡表签名

def now_iso(now=None):
    dt = now or datetime.now().astimezone()
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.isoformat(timespec="seconds")


def parse_iso(text):
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


def now_local(now=None):
    dt = now or datetime.now().astimezone()
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


def catalog_signature():
    """卡表内容签名；卡表有增删改时实机核对自动降级为全量。"""
    try:
        st = os.stat(CATALOG_PATH)
    except OSError:
        return ""
    if (_SIG_CACHE["path"] == CATALOG_PATH
            and _SIG_CACHE["mtime"] == st.st_mtime_ns):
        return _SIG_CACHE["sig"]
    try:
        with open(CATALOG_PATH, "rb") as fh:
            sig = hashlib.sha256(fh.read()).hexdigest()[:16]
    except OSError:
        sig = ""
    _SIG_CACHE.update(path=CATALOG_PATH, mtime=st.st_mtime_ns, sig=sig)
    return sig


# ---------------------------------------------------------------- 数据结构

def _new_card(category, name, *, dynamic, index, unlisted=False, now=""):
    return {
        "category": category,
        "name": name,
        "owned": False,
        "tier": None,
        "progress": None,
        "status": STATUS_UNKNOWN,
        "note": "",
        "source": "",
        "last_live_check_at": "",
        "last_pickup_at": "",
        "slot": (-1 if dynamic else int(index)),
        "dynamic": bool(dynamic),
        "unlisted": bool(unlisted),
    }


def new_state(now=None):
    """空骨架：419 张全部 unknown，initialized=False；全量核对或首次拾取时落盘。"""
    ts = now_iso(now)
    data = _load_catalog()
    cards = []
    for cat in data.get("categories") or []:
        cname = str(cat.get("name") or "")
        dynamic = bool(cat.get("dynamic"))
        for idx, name in enumerate(cat.get("cards") or []):
            cards.append(_new_card(cname, str(name), dynamic=dynamic,
                                   index=idx, unlisted=False, now=ts))
        for name in cat.get("unknown_order_cards") or []:
            cards.append(_new_card(cname, str(name), dynamic=True,
                                   index=-1, unlisted=True, now=ts))
    state = {
        "schema": SCHEMA_VERSION,
        "catalog_signature": catalog_signature(),
        "initialized": False,
        "created_at": ts,
        "updated_at": ts,
        "last_live_check": None,
        "last_pickup_sync": None,
        "summary": {},
        "categories": [],
        "cards": cards,
    }
    refresh_summary(state)
    return state


def card_key(category, name):
    return "%s|%s" % (category, name)


def find_card(state, category, name):
    key = card_key(category, name)
    for card in (state or {}).get("cards") or []:
        if card_key(card.get("category", ""), card.get("name", "")) == key:
            return card
    return None


def cards_by_key(state):
    return {card_key(c.get("category", ""), c.get("name", "")): c
            for c in (state or {}).get("cards") or []}


def compute_summary(state):
    cards = (state or {}).get("cards") or []
    out = {"total": len(cards), "owned": 0, "active": 0, "not_maxed": 0,
           "maxed": 0, "unowned": 0, "unknown": 0}
    for card in cards:
        status = card.get("status")
        if card.get("owned"):
            out["owned"] += 1
        if status == STATUS_MAXED:
            out["maxed"] += 1
        elif status == STATUS_UNOWNED:
            out["unowned"] += 1
        elif status == STATUS_NOT_MAXED:
            out["not_maxed"] += 1
            out["active"] += 1
        else:
            out["unknown"] += 1
            out["active"] += 1
    return out


def refresh_summary(state):
    """刷新 summary 与 categories 统计（写盘前统一调用）。"""
    summary = compute_summary(state)
    cats = {}
    order = []
    for card in state.get("cards") or []:
        cname = card.get("category") or ""
        if cname not in cats:
            cats[cname] = {"name": cname, "total": 0, "owned": 0, "active": 0,
                           "not_maxed": 0, "maxed": 0, "unowned": 0, "unknown": 0}
            order.append(cname)
        row = cats[cname]
        row["total"] += 1
        if card.get("owned"):
            row["owned"] += 1
        status = card.get("status")
        if status == STATUS_MAXED:
            row["maxed"] += 1
        elif status == STATUS_UNOWNED:
            row["unowned"] += 1
        elif status == STATUS_NOT_MAXED:
            row["not_maxed"] += 1
            row["active"] += 1
        else:
            row["unknown"] += 1
            row["active"] += 1
    state["summary"] = summary
    state["categories"] = [cats[n] for n in order]
    return summary


def display_status(card):
    """界面/日志用状态文案；不落盘（落盘 status 保持 4 种英文字段）。"""
    status = card.get("status")
    if status == STATUS_UNOWNED:
        return "未拥有"
    if status == STATUS_MAXED:
        return "满级"
    if status == STATUS_UNKNOWN:
        return "待核对"
    progress = card.get("progress")
    if isinstance(progress, int) and progress >= 10:
        return "可合成" if card.get("tier") == "Gilded" else "可升阶"
    return "未满级"


def match_filter(card, chip):
    """弹窗筛选匹配；chip 取 全部 / 未满级 / 满级 / 未拥有。"""
    if chip in ("全部", "", None):
        return True
    status = card.get("status")
    if chip == "未满级":
        return status in (STATUS_NOT_MAXED, STATUS_UNKNOWN)
    if chip == "满级":
        return status == STATUS_MAXED
    if chip == "未拥有":
        return status == STATUS_UNOWNED
    return True


def card_value_text(card):
    """用于变更留痕的简短描述。"""
    status = card.get("status")
    if status == STATUS_UNOWNED:
        return "未拥有"
    if status == STATUS_MAXED:
        return "%s 满级" % (card.get("tier") or "?")
    if status == STATUS_UNKNOWN:
        return "%s 待核对" % (card.get("tier") or "?")
    if status == STATUS_NOT_MAXED and card.get("progress") is None:
        return "%s 未满级" % (card.get("tier") or "Standard")
    return "%s %s/10" % (card.get("tier") or "?", card.get("progress"))


def card_values(card):
    """比较是否变化的关键字段（不含时间与来源）。"""
    return (bool(card.get("owned")), card.get("status"), card.get("tier"),
            card.get("progress"))


# ---------------------------------------------------------------- 读写

def _path(path):
    return path or CARD_COMPENDIUM_PATH


def load_compendium(path=None):
    """返回 (data, error)。文件不存在 -> (None, "")；损坏/schema 不符 -> (None, 原因)。"""
    fp = _path(path)
    if not os.path.isfile(fp):
        return None, ""
    try:
        with open(fp, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return None, "卡牌图鉴文件读取失败：%s" % exc
    if not isinstance(data, dict):
        return None, "卡牌图鉴文件根节点不是对象"
    if data.get("schema") != SCHEMA_VERSION:
        return None, "卡牌图鉴 schema 不匹配（文件 %r，程序 %r）" % (
            data.get("schema"), SCHEMA_VERSION)
    cards = data.get("cards")
    if not isinstance(cards, list) or not cards:
        return None, "卡牌图鉴文件 cards 缺失"
    for card in cards:
        if not isinstance(card, dict) or not card.get("name") or not card.get("category"):
            return None, "卡牌图鉴文件存在无效卡牌记录"
    return data, ""


def archive_bad_compendium(path=None, tag="corrupt"):
    """把损坏/旧 schema 文件复制到 logs 备查（不删原文件之外的内容）。"""
    fp = _path(path)
    if not os.path.isfile(fp):
        return ""
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
        dst = os.path.join(LOGS_DIR, "card_compendium_%s_%s.json" % (
            tag, time.strftime("%Y%m%d_%H%M%S")))
        shutil.copy2(fp, dst)
        return dst
    except OSError:
        return ""


def save_compendium(state, path=None):
    """原子写 JSON；调用方负责设置 updated_at。"""
    fp = _path(path)
    refresh_summary(state)
    folder = os.path.dirname(fp)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with _LOCK:
        tmp = "%s.%d.%d.tmp" % (fp, os.getpid(), threading.get_ident())
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, fp)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    return fp


def _load_for_update():
    """写前读取：损坏则备份到 logs 后重建；卡表变化则丢弃旧布局由全量核对重建。"""
    data, err = load_compendium()
    if err:
        archive_bad_compendium(tag="corrupt")
        return new_state()
    if data is None:
        return new_state()
    sig = catalog_signature()
    if data.get("catalog_signature") != sig:
        return new_state()
    return data


def _touch(state, now=None):
    state["updated_at"] = now_iso(now)
    refresh_summary(state)


# ---------------------------------------------------------------- Card 脚本拾取同步

def parse_pickup_event(text):
    """解析提示框文本为拾取事件；无映射/不是拾取句返回 None。"""
    raw = (text or "").strip()
    if raw.startswith("[card]"):
        raw = raw[len("[card]"):].strip()
    parsed = parse_card_text(raw)
    if not parsed:
        return None
    canon, kind = parsed
    if kind not in ("found", "got", "card"):
        return None
    tier = None
    progress = None
    if kind == "found":
        m = _FOUND_RE.match(canon)
        if not m:
            return None
        tier, body = "Gilded", m.group(1)
    elif kind == "got":
        m = _GOT_RE.match(canon)
        if not m:
            return None
        tier, body = "Polychrome", m.group(1)
    else:
        m = _CARD_RE.match(canon)
        if not m:
            return None
        body = m.group(1)
    if progress is None and kind in ("found", "got"):
        try:
            progress = int(m.group(2))
        except (TypeError, ValueError):
            return None
        if not 0 <= progress <= 10:
            return None
    target = resolve_card_name(body)
    if target is None:
        return None
    return {
        "event": kind,
        "category": target.category,
        "name": target.name,
        "tier": tier,
        "progress": progress,
        "text": canon,
    }


def _apply_pickup_event(card, event, ts):
    card["owned"] = True
    card["last_pickup_at"] = ts
    card["source"] = SOURCE_PICKUP
    card["note"] = ""
    kind = event["event"]
    if kind == "found":
        card["tier"] = "Gilded"
        card["progress"] = int(event["progress"])
        card["status"] = STATUS_NOT_MAXED
    elif kind == "got":
        card["tier"] = "Polychrome"
        card["progress"] = int(event["progress"])
        card["status"] = STATUS_NOT_MAXED
    else:
        # 新卡解锁：只确认已拥有，不猜品阶/进度；原有已确认详情保留
        if not card.get("owned") or card.get("status") in (STATUS_UNOWNED, STATUS_UNKNOWN):
            card["tier"] = card.get("tier") if card.get("status") == STATUS_NOT_MAXED else None
            card["progress"] = card.get("progress") if card.get("status") == STATUS_NOT_MAXED else None
            card["status"] = STATUS_UNKNOWN


def _write_pickup_sync(state, event, ts, card=None):
    state["last_pickup_sync"] = {
        "at": ts,
        "event": event["event"],
        "category": event["category"],
        "name": event["name"],
        "value": card_value_text(card) if card is not None else "",
        "text": event.get("text") or "",
    }


def record_pickup_text(text, now=None):
    """Card 脚本识别到提示框时调用：同步图鉴并落盘；无事件返回 None。"""
    event = parse_pickup_event(text)
    if event is None:
        return None
    ts = now_iso(now)
    state = _load_for_update()
    card = find_card(state, event["category"], event["name"])
    if card is None:
        return None
    _apply_pickup_event(card, event, ts)
    _write_pickup_sync(state, event, ts, card)
    _touch(state, now)
    save_compendium(state)
    return event


def record_combine_result(category, name, after_tier, detail=None, now=None):
    """自动合成校验通过后调用：按新卡实机详情更新品阶/进度/满级状态。"""
    ts = now_iso(now)
    state = _load_for_update()
    card = find_card(state, category, name)
    if card is None:
        return None
    card["owned"] = True
    card["tier"] = after_tier or card.get("tier")
    card["source"] = SOURCE_PICKUP
    card["last_pickup_at"] = ts
    card["note"] = ""
    progress = detail.get("progress") if isinstance(detail, dict) else None
    action = detail.get("action") if isinstance(detail, dict) else None
    if progress is None and isinstance(detail, dict):
        progress = parse_card_progress(detail.get("progress_text") or "")
    if after_tier == "Infernal":
        card["tier"] = "Infernal"
        card["status"] = STATUS_MAXED
        card["progress"] = None
    elif detail is not None and progress is None and action is None:
        card["status"] = STATUS_MAXED
        card["progress"] = None
    elif progress is not None:
        card["status"] = STATUS_NOT_MAXED
        card["progress"] = int(progress)
    else:
        card["status"] = STATUS_UNKNOWN
        card["progress"] = None
    event = {"event": "combine", "category": category, "name": name,
             "text": "%s → %s" % (card.get("tier") or "", after_tier or "")}
    _write_pickup_sync(state, event, ts, card)
    _touch(state, now)
    save_compendium(state)
    return event


# ---------------------------------------------------------------- 实机核对写入辅助

def apply_live_detail(card, detail, ts, *, note=""):
    """把一次实机详情写入卡记录；返回是否有字段变化。"""
    old_values = card_values(card)
    title = (detail or {}).get("title") or ""
    tier = ((detail or {}).get("tier") or extract_card_tier(title) or "").strip() or None
    progress = (detail or {}).get("progress")
    if progress is None:
        progress = parse_card_progress((detail or {}).get("progress_text") or "")
    action = (detail or {}).get("action")
    card["owned"] = True
    card["source"] = SOURCE_LIVE
    card["last_live_check_at"] = ts
    card["note"] = note or ""
    card["tier"] = tier
    action_text = str((detail or {}).get("action_text") or "").lower()
    if tier == "Standard" or "gild" in action_text:
        # 普通（未镀金）卡：只有 Gild 按钮、无进度条，属于未满级而非满级
        card["status"] = STATUS_NOT_MAXED
        card["progress"] = None
    elif tier == "Infernal":
        card["status"] = STATUS_MAXED
        card["progress"] = None
    elif (tier == "Polychrome" and progress is None and action is None):
        # 多彩封顶卡（当前版本没有 Infernal）：详情无进度条、无按钮
        card["status"] = STATUS_MAXED
        card["progress"] = None
    elif progress is not None:
        card["status"] = STATUS_NOT_MAXED
        card["progress"] = int(progress)
    else:
        # Gilded 或读数不完整：不猜满级，留待下次/人工核对
        card["status"] = STATUS_UNKNOWN
        card["progress"] = None
    return card_values(card) != old_values


def mark_live_unowned(card, ts, *, note=DEFAULT_UNOWNED_NOTE):
    old_values = card_values(card)
    card["owned"] = False
    card["tier"] = None
    card["progress"] = None
    card["status"] = STATUS_UNOWNED
    card["note"] = note or ""
    card["source"] = SOURCE_LIVE
    card["last_live_check_at"] = ts
    return card_values(card) != old_values


def mark_live_unknown(card, ts, *, note=""):
    old_values = card_values(card)
    card["status"] = STATUS_UNKNOWN
    card["source"] = SOURCE_LIVE
    card["last_live_check_at"] = ts
    card["note"] = note or ""
    return card_values(card) != old_values


def snapshot_values(state):
    """用于全量核对前后比较的 {key: card_values}。"""
    return {card_key(c.get("category", ""), c.get("name", "")): card_values(c)
            for c in (state or {}).get("cards") or []}


def diff_values(old_map, new_state):
    changes = []
    for card in new_state.get("cards") or []:
        key = card_key(card.get("category", ""), card.get("name", ""))
        old = old_map.get(key)
        new = card_values(card)
        if old is not None and old == new:
            continue
        changes.append({
            "category": card.get("category", ""),
            "name": card.get("name", ""),
            "old": _values_text(old) if old is not None else "（无记录）",
            "new": card_value_text(card),
        })
    return changes


def _values_text(values):
    owned, status, tier, progress = values
    if status == STATUS_UNOWNED:
        return "未拥有"
    if status == STATUS_MAXED:
        return "%s 满级" % (tier or "?")
    if status == STATUS_UNKNOWN:
        return "%s 待核对" % (tier or "?")
    if status == STATUS_NOT_MAXED:
        if progress is None:
            return "%s 未满级" % (tier or "Standard")
        return "%s %s/10" % (tier or "?", progress)
    return str(values)


# ---------------------------------------------------------------- 调度判定

def last_live_started(state):
    info = (state or {}).get("last_live_check") or {}
    return parse_iso(info.get("started_at"))


def check_due_mode(state, now=None):
    """自动调度应执行的模式：'full' / 'incremental' / ''（未到点）。

    首次（无文件/未完成全量/卡表变化）一律全量；之后每天 03:00 后判定一次，
    距上次实机核对（按 started_at 滚动 24h）不足 24h 跳过；03:00 前不触发夜间核对。
    """
    dt = now_local(now)
    if state is None or not state.get("initialized"):
        return "full"
    if state.get("catalog_signature") != catalog_signature():
        return "full"
    if dt.hour < 3:
        return ""
    last = last_live_started(state)
    if last is None:
        return "incremental"
    elapsed = dt - last.astimezone(dt.tzinfo)
    if elapsed >= timedelta(hours=24, minutes=-5):
        return "incremental"
    return ""


def recent_live_check_within(state, now=None, hours=24):
    last = last_live_started(state)
    if last is None:
        return False
    dt = now_local(now)
    return (dt - last.astimezone(dt.tzinfo)) < timedelta(hours=hours)


def make_check_record(*, mode, trigger, started_at, finished_at, result,
                      checked=0, skipped_maxed=0, changes=None,
                      duration_sec=0.0, error="", errors=0):
    return {
        "started_at": started_at,
        "finished_at": finished_at,
        "mode": mode,
        "trigger": trigger,
        "result": result,
        "checked": int(checked),
        "skipped_maxed": int(skipped_maxed),
        "changed": len(changes or []),
        "errors": int(errors),
        "duration_sec": round(float(duration_sec), 1),
        "changes": list(changes or []),
        "error": error or "",
    }


def target_for(card):
    """取卡表目标对象（固定槽位/动态），卡表里没有返回 None。"""
    for target in _all_targets():
        if target.category == card.get("category") and target.name == card.get("name"):
            return target
    return None


def match_misc_title(state, title):
    """在 Misc 全部候选（含 4 张未解锁）中按详情标题找最佳匹配。

    返回 (card, score)；没有 ≥0.88 的匹配返回 (None, 0.0)。
    """
    best_card, best_score = None, 0.0
    for card in (state or {}).get("cards") or []:
        if card.get("category") != "Misc":
            continue
        target = target_for(card)
        if target is None:
            continue
        matched, _tier, score = match_detail_title(title, target)
        if matched and score > best_score:
            best_card, best_score = card, score
    return best_card, best_score


def clone_cards(state):
    return copy.deepcopy((state or {}).get("cards") or [])
