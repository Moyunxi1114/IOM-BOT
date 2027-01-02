# -*- coding: utf-8 -*-
"""诊断留痕（AI 排障）：模块级内存黑匣子 + 异常现场落盘。

设计口径：只有「对不上脚本预期」的失败才留痕；正常完成/冷却/业务跳过不写。
- 模块开始时 begin_trace()，运行中用 trace_event()/trace_frame() 记阶段、页面校验和关键帧；
  正常结束 end_trace() 直接丢弃，不写盘；
- 异常/失败时 save_shot(force=True) 自动把当前 trace 和关键帧并入现场：
  logs\\card-shots\\YYYY-MM-DD\\<HHMMSS>_<seq>_<slug>.jpg
  + 同名 .json（detail/state/trace + 兼容 actions/recent_logs）
  + 有 marks 时同名 _draw.jpg + 关键帧 <stem>_tNN.jpg + 异常前环形画面 <stem>_rNN.jpg；
  截不到图时只写 JSON（write_bare_scene）。
- 动作环形缓存由 device.py 记录（最近 40 条），日志最近 60 行取 LogBus 独立缓存。
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from collections import deque

from . import APP_VERSION
from .config import LOGS_DIR

ACTION_MAX = 40
LOG_RECENT_MAX = 60
TRACE_EVENT_MAX = 500
TRACE_FRAME_MAX = 8
TRACE_JPEG_QUALITY = 78
TRACE_RING_MAX = 20
TRACE_RING_INTERVAL = 0.25
TRACE_RING_WIDTH = 540
TRACE_RING_QUALITY = 60
_TRACE_ABORT_TTL = 10.0
_RUN_LOG_RE = re.compile(r"^run-\d{8}\.log$")
_BASE_W, _BASE_H = 1080.0, 1920.0

_lock = threading.Lock()
_actions: deque = deque(maxlen=ACTION_MAX)
_logbus = None
_traces: list = []
_last_aborted = None
_last_aborted_at = 0.0


# ---------------------------------------------------------------- 环形缓存 / 上下文


def bind_logbus(bus) -> None:
    """由 __main__ 在创建 LogBus 后绑定，供它提供最近 60 行日志。"""
    global _logbus
    _logbus = bus


def _clock_ms() -> str:
    t = time.time()
    return time.strftime("%H:%M:%S", time.localtime(t)) + ".%03d" % int((t % 1) * 1000)


def record_action(act, *args, **kwargs) -> None:
    """device.py 的输入动作入口调用：记最近 40 条（时间、动作、参数、结果）。"""
    try:
        rec = {"t": _clock_ms(), "act": str(act)}
        if args:
            rec["args"] = [jsonable(a) for a in args]
        for key, value in kwargs.items():
            if value is not None:
                rec[key] = jsonable(value)
        with _lock:
            _actions.append(rec)
            if _traces:
                tr = _traces[-1]["tr"]
                tr["events_total"] += 1
                ev = {"t": rec["t"], "type": "action", "act": rec["act"]}
                for key, value in rec.items():
                    if key not in ("t", "act"):
                        ev[key] = value
                tr["events"].append(ev)
    except Exception:
        pass


def recent_actions(n: int = ACTION_MAX) -> list:
    try:
        with _lock:
            return list(_actions)[-max(1, int(n)):]
    except Exception:
        return []


def _read_log_tail() -> list:
    """未绑定 LogBus 时（离线/测试）直接从最新 run 日志尾部取最近行。"""
    try:
        names = [n for n in os.listdir(LOGS_DIR) if _RUN_LOG_RE.match(n)]
        if not names:
            return []
        path = os.path.join(LOGS_DIR, sorted(names)[-1])
        with open(path, "rb") as fp:
            fp.seek(0, os.SEEK_END)
            size = fp.tell()
            start = max(0, size - 64 * 1024)
            fp.seek(start)
            data = fp.read(size - start)
        lines = data.decode("utf-8", "replace").splitlines()
        if start > 0 and lines:
            lines = lines[1:]
        return lines[-LOG_RECENT_MAX:]
    except Exception:
        return []


def recent_logs(n: int = LOG_RECENT_MAX) -> list:
    bus = _logbus
    if bus is not None and hasattr(bus, "recent_lines"):
        try:
            return list(bus.recent_lines(n))
        except Exception:
            pass
    return _read_log_tail()[-max(1, int(n)):]


# ---------------------------------------------------------------- 模块级内存 trace

def _trace_active_locked():
    if _traces:
        return _traces[-1]["tr"]
    if (_last_aborted is not None
            and time.time() - _last_aborted_at <= _TRACE_ABORT_TTL):
        return _last_aborted
    return None


def begin_trace(module, **meta) -> object:
    """开始一个模块的黑匣子：只在内存里记录，正常结束丢弃。"""
    global _last_aborted, _last_aborted_at
    token = object()
    tr = {
        "_token": token,
        "module": str(module or "module"),
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
        "ended": "",
        "aborted": False,
        "meta": jsonable(meta) if meta else {},
        "events": deque(maxlen=TRACE_EVENT_MAX),
        "events_total": 0,
        "frames": deque(maxlen=TRACE_FRAME_MAX),
        "frame_seq": 0,
        "ring": deque(maxlen=TRACE_RING_MAX),
        "ring_last": 0.0,
    }
    with _lock:
        _last_aborted = None
        _last_aborted_at = 0.0
        _traces.append({"_token": token, "tr": tr})
    fields = {"module": tr["module"]}
    fields.update(jsonable(meta) if meta else {})
    trace_event("module_start", **fields)
    return token


def end_trace(token=None, aborted=False) -> None:
    """结束模块 trace：正常结束直接丢弃；aborted=True 暂留最近一份供异常现场使用。"""
    global _last_aborted, _last_aborted_at
    with _lock:
        idx = None
        if token is None:
            idx = len(_traces) - 1
        else:
            for i in range(len(_traces) - 1, -1, -1):
                if _traces[i].get("_token") is token:
                    idx = i
                    break
        if idx is None or idx < 0 or idx >= len(_traces):
            return
        item = _traces.pop(idx)
        if aborted:
            tr = item["tr"]
            tr["aborted"] = True
            tr["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
            _last_aborted = tr
            _last_aborted_at = time.time()


def clear_traces() -> None:
    """清空活动 trace 和暂留的异常 trace（停止/收尾兜底）。"""
    global _last_aborted, _last_aborted_at
    with _lock:
        _traces.clear()
        _last_aborted = None
        _last_aborted_at = 0.0


def trace_event(kind, **fields) -> None:
    """给当前模块 trace 追加一条语义事件（阶段、页面校验、读数等）。"""
    try:
        with _lock:
            if not _traces:
                return
            tr = _traces[-1]["tr"]
            tr["events_total"] += 1
            rec = {"t": _clock_ms(), "type": str(kind)}
            for key, value in fields.items():
                if value is not None:
                    rec[str(key)] = jsonable(value)
            tr["events"].append(rec)
    except Exception:
        pass


def trace_frame(frame, note="") -> str:
    """把关键画面压成 JPEG 暂存内存环形队列，返回帧编号（如 t01；失败返回空串）。"""
    if frame is None or getattr(frame, "size", 0) == 0:
        return ""
    try:
        import cv2
        ok, buf = cv2.imencode(".jpg", frame,
                               [cv2.IMWRITE_JPEG_QUALITY, TRACE_JPEG_QUALITY])
        if not ok:
            return ""
        data = buf.tobytes()
    except Exception:
        return ""
    try:
        with _lock:
            if not _traces:
                return ""
            tr = _traces[-1]["tr"]
            tr["frame_seq"] += 1
            fid = "t%02d" % tr["frame_seq"]
            tr["frames"].append({
                "id": fid,
                "t": _clock_ms(),
                "note": str(note or ""),
                "data": data,
            })
            return fid
    except Exception:
        return ""


def trace_ring(frame) -> None:
    """把当前轮询画面缩略成 JPEG 放入内存环形缓冲，供异常现场回放前后过程。"""
    if frame is None or getattr(frame, "size", 0) == 0:
        return
    try:
        with _lock:
            if not _traces:
                return
            tr = _traces[-1]["tr"]
            now = time.monotonic()
            if now - tr["ring_last"] < TRACE_RING_INTERVAL:
                return
            tr["ring_last"] = now
    except Exception:
        return
    try:
        import cv2
        h, w = frame.shape[:2]
        if w > TRACE_RING_WIDTH:
            nh = max(1, int(round(h * TRACE_RING_WIDTH / float(w))))
            small = cv2.resize(frame, (TRACE_RING_WIDTH, nh),
                               interpolation=cv2.INTER_AREA)
        else:
            small = frame
        ok, buf = cv2.imencode(".jpg", small,
                               [cv2.IMWRITE_JPEG_QUALITY, TRACE_RING_QUALITY])
        if not ok:
            return
        data = buf.tobytes()
    except Exception:
        return
    try:
        with _lock:
            if not _traces:
                return
            _traces[-1]["tr"]["ring"].append({
                "t": _clock_ms(),
                "data": data,
            })
    except Exception:
        pass


def trace_snapshot(write_dir=None, stem="", day="") -> dict | None:
    """复制当前 trace（或刚异常结束的 trace）供现场 JSON 使用。

    传入 write_dir/stem/day 时把内存里的关键帧写成 `<stem>_tNN.jpg`、
    环形画面写成 `<stem>_rNN.jpg`，帧信息里带相对路径 `日期/文件名`；无 trace 返回 None。
    """
    with _lock:
        tr = _trace_active_locked()
        if tr is None:
            return None
        events = [dict(ev) for ev in tr["events"]]
        total = int(tr["events_total"])
        raw_frames = [dict(fr) for fr in tr["frames"]]
        raw_ring = [dict(fr) for fr in tr["ring"]]
        out = {
            "module": tr["module"],
            "started": tr["started"],
            "ended": tr["ended"],
            "aborted": bool(tr["aborted"]),
            "meta": tr["meta"],
            "events_total": total,
            "events_dropped": max(0, total - len(events)),
            "events": events,
            "frames": [],
            "ring_frames": [],
        }
    for fr in raw_frames:
        entry = {"id": fr["id"], "t": fr["t"], "note": fr["note"]}
        data = fr.get("data")
        if write_dir and stem and data:
            try:
                fn = "%s_%s.jpg" % (stem, fr["id"])
                os.makedirs(write_dir, exist_ok=True)
                with open(os.path.join(write_dir, fn), "wb") as fp:
                    fp.write(data)
                entry["file"] = ("%s/%s" % (day, fn)) if day else fn
            except Exception:
                pass
        out["frames"].append(entry)
    for idx, fr in enumerate(raw_ring, 1):
        rid = "r%02d" % idx
        entry = {"id": rid, "t": fr["t"]}
        data = fr.get("data")
        if write_dir and stem and data:
            try:
                fn = "%s_%s.jpg" % (stem, rid)
                os.makedirs(write_dir, exist_ok=True)
                with open(os.path.join(write_dir, fn), "wb") as fp:
                    fp.write(data)
                entry["file"] = ("%s/%s" % (day, fn)) if day else fn
            except Exception:
                pass
        out["ring_frames"].append(entry)
    return out


def jsonable(value):
    """把 numpy 标量/元组/异常对象等转成可 JSON 序列化的值。"""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    try:
        if hasattr(value, "item") and not isinstance(value, (bytes, bytearray)):
            return jsonable(value.item())
    except Exception:
        pass
    return str(value)


def build_scene(label, *, frame=None, image="", detail=None, ctx=None, marks=None,
                trace=None):
    """组装一份现场 JSON（不含落盘）。"""
    fh = {}
    try:
        if frame is not None and getattr(frame, "shape", None):
            fh = {"w": int(frame.shape[1]), "h": int(frame.shape[0])}
    except Exception:
        fh = {}
    return {
        "v": 1,
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "app_version": APP_VERSION,
        "label": str(label or ""),
        "image": str(image or ""),
        "frame": fh,
        "detail": jsonable(detail) if detail else {},
        "state": jsonable(ctx) if ctx else {},
        "marks": jsonable(marks) if marks else [],
        "trace": jsonable(trace) if trace else {},
        "actions": recent_actions(),
        "recent_logs": recent_logs(),
    }


def dump_json(path: str, obj) -> None:
    """写 UTF-8 JSON（临时文件 + 替换，失败不抛给调用方之外的流程）。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(jsonable(obj), fp, ensure_ascii=False, indent=2)
        fp.write("\n")
    os.replace(tmp, path)


def shot_suffix(shot) -> str:
    """日志行末尾统一后缀：` ｜ 截图：日期/x.jpg ｜ 现场：日期/x.json`（无图时只有现场）。"""
    if not shot:
        return ""
    s = str(shot)
    if s.lower().endswith(".json"):
        return " ｜ 现场：%s" % s
    base = s[:-4] if s.lower().endswith(".jpg") else s
    return " ｜ 截图：%s.jpg ｜ 现场：%s.json" % (base, base)


def write_bare_scene(out_dir: str, label: str, detail=None, ctx=None, marks=None):
    """截不到图时只写一份 JSON 现场（返回 `日期/文件名.json`）；失败返回 None。"""
    try:
        day = time.strftime("%Y-%m-%d")
        day_dir = os.path.join(out_dir, day)
        os.makedirs(day_dir, exist_ok=True)
        slug = re.sub(r"[^A-Za-z0-9]+", "_", label or "scene").strip("_")[:40] or "scene"
        seq = 0
        while True:
            stem = "%s_%03d_%s" % (time.strftime("%H%M%S"), seq, slug)
            if not os.path.exists(os.path.join(day_dir, stem + ".json")):
                break
            seq += 1
        scene = build_scene(
            label, image="", detail=detail, ctx=ctx, marks=marks,
            trace=trace_snapshot(write_dir=day_dir, stem=stem, day=day))
        dump_json(os.path.join(day_dir, stem + ".json"), scene)
        return "%s/%s.json" % (day, stem)
    except Exception:
        return None


# ---------------------------------------------------------------- 标注图


def draw_marks(frame, marks):
    """在截图副本上画标记框/点 + #编号（编号对应 JSON marks 顺序）；失败返回 None。"""
    if frame is None or not marks:
        return None
    try:
        import cv2
        out = frame.copy()
        h, w = out.shape[:2]
        if not h or not w:
            return None
        sx, sy = w / _BASE_W, h / _BASE_H
        thick = max(2, int(round(min(w, h) / 540.0)))
        scale = max(0.5, min(w, h) / 1800.0)
        for idx, mark in enumerate(marks, 1):
            if not isinstance(mark, dict):
                continue
            rect = mark.get("rect")
            if isinstance(rect, (list, tuple)) and len(rect) == 4:
                x, y, rw, rh = [float(v) for v in rect]
                x1 = int(round(x * sx))
                y1 = int(round(y * sy))
                x2 = int(round((x + rw) * sx))
                y2 = int(round((y + rh) * sy))
                cv2.rectangle(out, (x1, y1), (x2, y2), (0, 255, 0), thick)
                cv2.putText(out, "#%d" % idx, (x1 + 4, max(20, y1 - 6)),
                            cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 255, 0),
                            max(1, thick - 1), cv2.LINE_AA)
            pt = mark.get("pt")
            if isinstance(pt, (list, tuple)) and len(pt) == 2:
                cx = int(round(float(pt[0]) * sx))
                cy = int(round(float(pt[1]) * sy))
                cv2.circle(out, (cx, cy), 5 * thick, (0, 255, 255), max(1, thick))
                cv2.putText(out, "#%d" % idx, (cx + 8, max(20, cy - 8)),
                            cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 255, 255),
                            max(1, thick - 1), cv2.LINE_AA)
        return out
    except Exception:
        return None
