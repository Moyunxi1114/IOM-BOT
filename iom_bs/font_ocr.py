# -*- coding: utf-8 -*-
"""通用游戏字模识别：读 templates\\GameFonts 下导出的 4 套官方位图字体。

字库来源：Idle Obelisk Miner 2.2.64 解包 FONT 块，每套 96 字形（0x20~0x7E + U+25AF）。
实机 1080×1920 是基准 540×960 的 2 倍最近邻渲染：
  FontSize12（Share Tech Mono No Dot）×2：正文、数值、标题、提示、按钮
  FontSize10（Share Tech Mono No Dot）×2：底栏 / 页签小标签
  FontSize24（Share Tech Mono）、ScribbleJrDefaultFont（Droid Sans Mono）：样本中未见使用
所有字形等宽步进（advance），且墨迹不超出自己那一格，因此按等宽网格切格逐格比对模板。

输入统一为单行二值掩码（非 0 = 墨迹，2D ndarray）；区域由调用方裁剪与二值化，可带留白。
recognize() 不知道文本，按等宽网格找相位后逐格取最高 IoU 字形；
match_text() 已知候选文本（OCR 主用 + 字模校验/冲突判定），直接对齐渲染算整体 IoU。
"""

from __future__ import annotations

import json
import math
import os
from typing import NamedTuple

import cv2
import numpy as np

from .config import TEMPLATE_DIR

FONT_DIR = os.path.join(TEMPLATE_DIR, "GameFonts")
FONT_NAMES = ("FontSize10", "FontSize12", "FontSize24", "ScribbleJrDefaultFont")
DEFAULT_FONT = "FontSize12"
DEFAULT_SCALE = 2
_PRINTABLE = "".join(chr(c) for c in range(0x20, 0x7F))
_SHIFT_TOLERANCE = 4

_manifest_cache = None
_font_cache = {}
_template_cache = {}


class FontRead(NamedTuple):
    text: str
    score: float
    font: str
    scale: int


def _manifest():
    global _manifest_cache
    if _manifest_cache is None:
        path = os.path.join(FONT_DIR, "manifest.json")
        with open(path, "r", encoding="utf-8") as fh:
            _manifest_cache = json.load(fh)
    return _manifest_cache


def _font(font):
    if font in _font_cache:
        return _font_cache[font]
    info = _manifest()["fonts"][font]
    sheet = cv2.imread(os.path.join(FONT_DIR, info["sheet"]), cv2.IMREAD_GRAYSCALE)
    if sheet is None:
        raise FileNotFoundError("缺少字库图集：%s" % info["sheet"])
    glyphs = {}
    for ch, item in info["glyphs"].items():
        x, y, w, h = item["rect"]
        ink = sheet[y:y + h, x:x + w] > 127 if w > 0 and h > 0 else None
        glyphs[ch] = {"advance": item["advance"], "left": item["left"],
                      "top": item["top"], "ink": ink}
    _font_cache[font] = {"info": info, "glyphs": glyphs}
    return _font_cache[font]


def _as_mask(mask):
    arr = np.asarray(mask)
    if arr.ndim != 2:
        raise ValueError("mask 须为单通道二值图（2D）")
    return arr.astype(bool, copy=False)


def _trim(mask):
    ys, xs = np.where(mask)
    if xs.size == 0:
        return None
    return mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def _scale_ink(ink, k):
    if k == 1:
        return ink
    return np.kron(ink, np.ones((k, k), dtype=bool))


def _grid_templates(font, k, chars):
    """把 charset 的每个字形按 k 倍放到等宽格子里，返回 (T_flat float32, tpl_sum)。"""
    key = (font, k, chars)
    cached = _template_cache.get(key)
    if cached is not None:
        return cached
    data = _font(font)
    info, glyphs = data["info"], data["glyphs"]
    cell_h = info["cell_height"] * k
    cell_w = info["default_advance"] * k
    stack = np.zeros((len(chars), cell_h, cell_w), np.float32)
    for idx, ch in enumerate(chars):
        g = glyphs[ch]
        ink = _scale_ink(g["ink"], k)
        x, y = g["left"] * k, g["top"] * k
        stack[idx, y:y + ink.shape[0], x:x + ink.shape[1]] = ink
    flat = stack.reshape(len(chars), -1)
    result = (flat, flat.sum(axis=1))
    _template_cache[key] = result
    return result


def match_text(mask, text, font=DEFAULT_FONT, scale=DEFAULT_SCALE):
    """已知文本的拟合分（整体二值 IoU，0~1）：给 OCR 结果做校验/冲突判定。"""
    cropped = _trim(_as_mask(mask))
    if not text:
        return 1.0 if cropped is None else 0.0
    if cropped is None:
        return 0.0
    k = max(1, int(scale))
    data = _font(font)
    info, glyphs = data["info"], data["glyphs"]
    placed = []
    pen_x = 0
    for ch in text:
        g = glyphs.get(ch)
        if g is None:
            pen_x += info["default_advance"] * k
            continue
        if g["ink"] is not None:
            placed.append((pen_x + g["left"] * k, g["top"] * k, _scale_ink(g["ink"], k)))
        pen_x += g["advance"] * k
    if not placed:
        return 0.0
    x_min = min(x for x, _, _ in placed)
    y_min = min(y for _, y, _ in placed)
    x_max = max(x + ink.shape[1] for x, _, ink in placed)
    y_max = max(y + ink.shape[0] for _, y, ink in placed)
    obs_h, obs_w = cropped.shape
    pad = _SHIFT_TOLERANCE + 2
    height = max(obs_h, y_max - y_min) + pad * 2
    width = max(obs_w, x_max - x_min) + pad * 2
    obs = np.zeros((height, width), dtype=bool)
    obs[pad:pad + obs_h, pad:pad + obs_w] = cropped
    base_x, base_y = pad - x_min, pad - y_min
    best = 0.0
    for dx in range(-_SHIFT_TOLERANCE, _SHIFT_TOLERANCE + 1):
        for dy in range(-_SHIFT_TOLERANCE, _SHIFT_TOLERANCE + 1):
            canvas = np.zeros((height, width), dtype=bool)
            for gx, gy, ink in placed:
                x0 = base_x + dx + gx
                y0 = base_y + dy + gy
                x1, y1 = x0 + ink.shape[1], y0 + ink.shape[0]
                cx0, cy0 = max(0, x0), max(0, y0)
                cx1, cy1 = min(width, x1), min(height, y1)
                if cx1 > cx0 and cy1 > cy0:
                    canvas[cy0:cy1, cx0:cx1] |= ink[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0]
            union = int(np.count_nonzero(canvas | obs))
            if union:
                score = int(np.count_nonzero(canvas & obs)) / union
                if score > best:
                    best = score
    return float(best)


def _charset(font, charset):
    data = _font(font)
    glyphs = data["glyphs"]
    pitch = data["info"]["default_advance"]
    if charset is None:
        raw = _PRINTABLE
    else:
        raw = charset if isinstance(charset, str) else "".join(charset)
    chars = []
    for ch in raw:
        if ch == " " or ch in chars:
            continue
        g = glyphs.get(ch)
        if g is not None and g["ink"] is not None and g["advance"] == pitch:
            chars.append(ch)
    return chars


def recognize(mask, font=DEFAULT_FONT, scale=DEFAULT_SCALE, charset=None):
    """识别单行掩码里的文本；charset 可限定字符集（如 "0123456789"），默认全部可打印 ASCII。"""
    k = max(1, int(scale))
    cropped = _trim(_as_mask(mask))
    data = _font(font)
    info, glyphs = data["info"], data["glyphs"]
    if cropped is None:
        return FontRead("", 0.0, font, k)
    chars = _charset(font, charset)
    if not chars:
        return FontRead("", 0.0, font, k)
    templates, tpl_sum = _grid_templates(font, k, tuple(chars))
    pitch = info["default_advance"] * k
    cell_h = info["cell_height"] * k
    obs_h, obs_w = cropped.shape
    margin = max(cell_h, pitch) + 8
    canvas = np.zeros((obs_h + margin * 2, obs_w + margin * 2), dtype=bool)
    canvas[margin:margin + obs_h, margin:margin + obs_w] = cropped
    canvas_h, canvas_w = canvas.shape
    x_starts = sorted({margin - glyphs[ch]["left"] * k for ch in chars})
    y_starts = sorted({margin - glyphs[ch]["top"] * k for ch in chars})
    best = FontRead("", 0.0, font, k)
    with np.errstate(divide="ignore", invalid="ignore"):
        for y0 in y_starts:
            for x0 in x_starts:
                if x0 < 0:
                    continue
                count = int(math.ceil((margin + obs_w - x0) / pitch))
                if count < 1:
                    continue
                cells = np.zeros((count, cell_h, pitch), dtype=bool)
                for i in range(count):
                    gx = x0 + i * pitch
                    sx0, sx1 = max(0, gx), min(canvas_w, gx + pitch)
                    sy0, sy1 = max(0, y0), min(canvas_h, y0 + cell_h)
                    if sx1 > sx0 and sy1 > sy0:
                        cells[i, sy0 - y0:sy1 - y0, sx0 - gx:sx1 - gx] = \
                            canvas[sy0:sy1, sx0:sx1]
                obs_sum = cells.sum(axis=(1, 2)).astype(np.float32)
                inter = templates @ cells.reshape(count, -1).T.astype(np.float32)
                union = tpl_sum[:, None] + obs_sum[None, :] - inter
                safe_union = np.maximum(union, 1.0)
                best_idx = (inter / safe_union).argmax(axis=0)
                total_inter = 0.0
                total_union = 0.0
                pieces = []
                for i in range(count):
                    if obs_sum[i] <= 0:
                        pieces.append(" ")
                        continue
                    idx = int(best_idx[i])
                    total_inter += float(inter[idx, i])
                    total_union += float(union[idx, i])
                    pieces.append(chars[idx])
                if total_union <= 0:
                    continue
                score = total_inter / total_union
                if score > best.score:
                    best = FontRead("".join(pieces).rstrip(" "), float(score), font, k)
    return best


def recognize_best(mask, scale=DEFAULT_SCALE, charset=None, fonts=None):
    """不知道字体/缩放时，对候选字体逐个识别，取整体分最高者。"""
    best = None
    for font in (fonts or FONT_NAMES):
        result = recognize(mask, font=font, scale=scale, charset=charset)
        if best is None or result.score > best.score:
            best = result
    return best if best is not None else FontRead("", 0.0, "", max(1, int(scale)))


def identify_font(mask, text=None, scale=DEFAULT_SCALE, charset=None):
    """给已知文本或未知文本按字体打分，返回 [(font, score)] 从高到低。"""
    rows = []
    for font in FONT_NAMES:
        if text is not None:
            score = match_text(mask, text, font=font, scale=scale)
        else:
            score = recognize(mask, font=font, scale=scale, charset=charset).score
        rows.append((font, float(score)))
    rows.sort(key=lambda item: -item[1])
    return rows
