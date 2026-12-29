# -*- coding: utf-8 -*-
"""诊断留痕（AI 排障）：统一现场三件套、动作/日志环形缓存、近 7 天诊断包导出。

设计口径：只有「对不上脚本预期」的失败才留痕；正常完成/冷却/业务跳过不写。
- 现场三件套写在 logs\\card-shots\\YYYY-MM-DD\\：<HHMMSS>_<seq>_<slug>.jpg
  + 同名 .json（现场上下文）+ 有 marks 时同名 _draw.jpg（框+编号，编号对应 JSON）；
- 动作环形缓存由 device.py 记录（最近 40 条），日志最近 60 行取 LogBus 独立缓存；
- export_bundle() 把近 7 天的日志/现场打成 logs\\diag\\iom-diag-<时间戳>.zip（20MB 上限），
  打包规则参考 ok-script ok/util/log_export.py：日志优先新到旧、图片原样不压缩、
  超大文本只留尾部、先写 .part 再替换、manifest 记 included/truncated/skipped。
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import zipfile
import zlib
from collections import deque

from . import APP_VERSION
from .config import CARD_SHOT_DIR, FREEZE_DUMP_DIR, LOGS_DIR

ACTION_MAX = 40
LOG_RECENT_MAX = 60
DIAG_KEEP_DAYS = 7
DIAG_MAX_BYTES = 20 * 1024 * 1024
DIAG_WINDOW_SECONDS = DIAG_KEEP_DAYS * 86400
MANIFEST_NAME = "export_info.txt"
MANIFEST_RESERVE = 16 * 1024
MAX_LOG_READ_BYTES = 20 * 1024 * 1024
COMPRESS_LEVEL = 6
STORED_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
_TEXT_SUFFIXES = {".txt", ".json", ".log"}
_RUN_LOG_RE = re.compile(r"^run-\d{8}\.log$")
_DIAG_ZIP_RE = re.compile(r"^iom-diag-\d{8}-\d{6}\.zip$")
_BASE_W, _BASE_H = 1080.0, 1920.0

_lock = threading.Lock()
_actions: deque = deque(maxlen=ACTION_MAX)
_logbus = None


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


def build_scene(label, *, frame=None, image="", detail=None, ctx=None, marks=None):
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
        scene = build_scene(label, image="", detail=detail, ctx=ctx, marks=marks)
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


# ---------------------------------------------------------------- 诊断包导出


def _cleanup_diag_zips(out_dir: str, now_ts: float) -> None:
    cutoff = now_ts - DIAG_KEEP_DAYS * 86400
    try:
        names = os.listdir(out_dir)
    except OSError:
        return
    for name in names:
        if not (_DIAG_ZIP_RE.match(name) or name.endswith(".zip.part")):
            continue
        path = os.path.join(out_dir, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass


def _collect_recent(cutoff: float):
    """按白名单收集近窗口内的文件，返回 (text_files, image_files, skipped_old)。"""
    text_files, image_files = [], []
    seen = set()
    skipped_old = 0

    def add(path: str, is_image: bool):
        nonlocal skipped_old
        try:
            if not os.path.isfile(path):
                return
            real = os.path.realpath(path)
            if real in seen:
                return
            seen.add(real)
            mtime = os.path.getmtime(path)
        except OSError:
            return
        if mtime < cutoff:
            skipped_old += 1
            return
        rel = os.path.relpath(path, LOGS_DIR).replace(os.sep, "/")
        item = (mtime, path, rel)
        (image_files if is_image else text_files).append(item)

    # logs 根：只收 run-YYYYMMDD.log 与 crash.log
    try:
        for name in os.listdir(LOGS_DIR):
            if _RUN_LOG_RE.match(name) or name == "crash.log":
                add(os.path.join(LOGS_DIR, name), False)
    except OSError:
        pass
    # freeze-dump：txt/json 归文本，jpg/png 归图片
    try:
        for name in os.listdir(FREEZE_DUMP_DIR):
            ext = os.path.splitext(name)[1].lower()
            if ext in _TEXT_SUFFIXES:
                add(os.path.join(FREEZE_DUMP_DIR, name), False)
            elif ext in STORED_SUFFIXES:
                add(os.path.join(FREEZE_DUMP_DIR, name), True)
    except OSError:
        pass
    # card-shots：递归（日期目录），json 归文本，jpg/_draw.jpg 归图片
    for dirpath, _dirnames, filenames in os.walk(CARD_SHOT_DIR):
        for name in filenames:
            ext = os.path.splitext(name)[1].lower()
            if ext == ".json":
                add(os.path.join(dirpath, name), False)
            elif ext in STORED_SUFFIXES:
                add(os.path.join(dirpath, name), True)
    text_files.sort(key=lambda item: item[0], reverse=True)
    image_files.sort(key=lambda item: item[0], reverse=True)
    return text_files, image_files, skipped_old


def _entry_overhead(arcname: str) -> int:
    return 30 + 46 + 2 * len(arcname.encode("utf-8")) + 64


def _deflated_size(data: bytes) -> int:
    comp = zlib.compressobj(COMPRESS_LEVEL, zlib.DEFLATED, -15)
    return len(comp.compress(data)) + len(comp.flush())


def _read_tail(path: str, limit: int):
    with open(path, "rb") as fp:
        fp.seek(0, os.SEEK_END)
        size = fp.tell()
        start = max(0, size - limit)
        fp.seek(start)
        data = fp.read(size - start)
    if start > 0:
        nl = data.find(b"\n")
        data = data[nl + 1:] if nl >= 0 else data
    return data, start > 0


def _fit_text(data: bytes, budget: int):
    cut = False
    for _attempt in range(8):
        compressed = _deflated_size(data)
        if compressed <= budget:
            return data, cut
        keep = int(len(data) * budget / compressed * 0.9)
        if keep <= 0:
            return None, cut
        data = data[-keep:]
        nl = data.find(b"\n")
        if 0 <= nl < len(data) - 1:
            data = data[nl + 1:]
        cut = True
    return None, cut


def export_bundle(now=None, max_bytes: int = DIAG_MAX_BYTES,
                  window_seconds: float = DIAG_WINDOW_SECONDS) -> dict:
    """打包近 7 天日志/现场到 logs\\diag\\iom-diag-<stamp>.zip（20MB 上限）。"""
    now_ts = time.time() if now is None else float(now)
    out_dir = os.path.join(LOGS_DIR, "diag")
    os.makedirs(out_dir, exist_ok=True)
    _cleanup_diag_zips(out_dir, now_ts)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now_ts))
    zip_path = os.path.join(out_dir, "iom-diag-%s.zip" % stamp)
    tmp_path = zip_path + ".part"
    cutoff = now_ts - float(window_seconds)
    text_files, image_files, skipped_old = _collect_recent(cutoff)
    budget = int(max_bytes) - MANIFEST_RESERVE - 22
    used = 0
    included, truncated, skipped_too_large = [], [], []

    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED,
                             compresslevel=COMPRESS_LEVEL) as archive:
            for _mtime, path, arcname in text_files:
                remaining = budget - used - _entry_overhead(arcname)
                if remaining <= 0:
                    skipped_too_large.append(arcname)
                    continue
                try:
                    data, cut = _read_tail(path, MAX_LOG_READ_BYTES)
                except OSError:
                    continue
                data, fit_cut = _fit_text(data, remaining)
                if data is None:
                    skipped_too_large.append(arcname)
                    continue
                info = zipfile.ZipInfo.from_file(path, arcname)
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, data, compresslevel=COMPRESS_LEVEL)
                used += info.compress_size + _entry_overhead(arcname)
                included.append(arcname)
                if cut or fit_cut:
                    truncated.append(arcname)
            for _mtime, path, arcname in image_files:
                try:
                    size = os.path.getsize(path)
                except OSError:
                    continue
                stored = os.path.splitext(path)[1].lower() in STORED_SUFFIXES
                if used + size + _entry_overhead(arcname) > budget:
                    skipped_too_large.append(arcname)
                    continue
                try:
                    archive.write(path, arcname,
                                  compress_type=(zipfile.ZIP_STORED if stored
                                                 else zipfile.ZIP_DEFLATED))
                except OSError:
                    continue
                used += archive.getinfo(arcname).compress_size + _entry_overhead(arcname)
                included.append(arcname)
            manifest = [
                "IOM-BOT diagnostic bundle",
                "app_version: %s" % APP_VERSION,
                "exported: %s" % time.strftime("%Y-%m-%d %H:%M:%S",
                                                time.localtime(now_ts)),
                "window: files modified in the last %g hours"
                % (float(window_seconds) / 3600.0),
                "size limit: %d bytes" % int(max_bytes),
                "included: %d" % len(included),
                "older files left out: %d" % skipped_old,
                "left out for size: %d" % len(skipped_too_large),
            ]
            if skipped_too_large:
                manifest.append("skipped: " + ", ".join(skipped_too_large[:40]))
            if truncated:
                manifest.append("cut to newest lines: " + ", ".join(truncated))
            manifest_data = ("\n".join(manifest) + "\n").encode("utf-8")
            if len(manifest_data) > MANIFEST_RESERVE - 512:
                manifest_data = manifest_data[:MANIFEST_RESERVE - 512]
            archive.writestr(MANIFEST_NAME, manifest_data)
        os.replace(tmp_path, zip_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    rel = os.path.relpath(zip_path, os.path.dirname(LOGS_DIR)).replace(os.sep, "\\")
    return {
        "path": rel,
        "abs_path": zip_path,
        "included": len(included),
        "truncated": truncated,
        "skipped_too_large": skipped_too_large,
        "skipped_old": skipped_old,
        "size": os.path.getsize(zip_path),
    }