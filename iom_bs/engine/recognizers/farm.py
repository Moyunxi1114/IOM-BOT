# -*- coding: utf-8 -*-
"""AutoFarm 识别器：钻石、Suits、雕像条件、Currencies 逐行数量。"""

from __future__ import annotations

import re

import cv2
import numpy as np

from ...game_json import DRONE_SUIT_NAMES, parse_game_number
from ...statues import STAR_NAMES
from ...vision import (
    AUTO_BOMB_BUTTON_BOX, AUTO_BOMB_GREEN_MIN, AUTO_BOMB_RED_MIN,
    DRONE_SUIT_EQUIPPED_WHITE_MIN,
    FLOOR_GREEN_MIN, FLOOR_WORLD_BOX,
    MINECART_ROW_H, MINECART_ROW_Y0,
    MINECART_STAR_ROW_START, MINECART_STAR_VAL_X,
    MINECART_VEIN_ROW_START, MINECART_VEIN_VAL_X,
    STATS_EXPORT_BOX, STATS_EXPORT_COLOR_MIN, STATUE_COND_BOX,
    STATUE_COND_BOXES, TOP_GEMS_BOX,
)
from .base import RecognizerBase

CURRENCIES_VEIN_NAMES = (
    "Stone Vein", "Magma Vein", "Virtual Vein", "Space Vein", "Cloud Vein",
    "Atomic Vein", "Deepsea Vein", "Beach Vein", "Valley Vein", "Jungle Vein",
    "Volcano Vein", "Jurassic Vein", "Roman Vein", "Industrial Vein",
    "Warfront Vein", "Neon Vein", "Wonderland Vein", "Pirate Vein",
    "Arabian Vein", "Enchanted Vein",
)
CURRENCIES_STAR_NAMES = tuple(STAR_NAMES)
STATUE_COND_KINDS = ("bar", "bar", "bar", "star", "vein", "gems")

# 支持 Standard 后缀、Scientific/Engineering（e/E±N）以及 No 完整数字
_NUM_TOKEN_RE = re.compile(
    r"\d+(?:\.\d+)?(?:[eE][+-]?\d+|[a-zA-Z]+)?"
)


def _norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


class FarmRecognizer(RecognizerBase):
    """FarmRecognizer：不与具体业务策略耦合的截图识别能力。"""

    def _ratios(self, frame, base_box):
        """返回基准框内 (亮绿, 亮红, 暗红) 像素占比；base_box 为 x1,y1,x2,y2。"""
        if frame is None or frame.size == 0:
            return 0.0, 0.0, 0.0
        x1, y1, x2, y2 = self._viewport.xyxy(base_box, frame.shape[:2])
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return 0.0, 0.0, 0.0
        b = patch[:, :, 0].astype(np.int16)
        g = patch[:, :, 1].astype(np.int16)
        r = patch[:, :, 2].astype(np.int16)
        green = float(((g > 130) & (r < 90) & (b < 110)).mean())
        red = float(((r > 135) & (g < 70) & (b < 70)).mean())
        dark = float(((r > 55) & (r < 115) & (g < 45) & (b < 45)).mean())
        return green, red, dark

    def read_auto_bomb_state(self, frame) -> str:
        """Bomb 面板左上角 Stop/Auto 按钮：running(绿底 Stop) / stopped(红底 Auto) / unknown。"""
        green, red, _dark = self._ratios(frame, AUTO_BOMB_BUTTON_BOX)
        if green >= AUTO_BOMB_GREEN_MIN:
            return "running"
        if red >= AUTO_BOMB_RED_MIN:
            return "stopped"
        return "unknown"

    def _ocr_crop(self, frame, base_box, scale=3):
        """裁基准框并放大做 RapidOCR；base_box 为 x1,y1,x2,y2。"""
        if frame is None or frame.size == 0:
            return "", []
        x1, y1, x2, y2 = self._viewport.xyxy(base_box, frame.shape[:2])
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return "", []
        big = cv2.resize(crop, (0, 0), fx=scale, fy=scale,
                         interpolation=cv2.INTER_CUBIC)
        lines = self._rapid_ocr_lines(big)
        text = " ".join(str(it[4] or "").strip() for it in lines if it[4]).strip()
        return text, lines

    def stats_export_state(self, frame) -> str:
        """Stats 底部 Export 按钮：red / orange / none。"""
        if frame is None or frame.size == 0:
            return "none"
        x1, y1, x2, y2 = self._viewport.xyxy(STATS_EXPORT_BOX, frame.shape[:2])
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return "none"
        b = patch[:, :, 0].astype(np.int16)
        g = patch[:, :, 1].astype(np.int16)
        r = patch[:, :, 2].astype(np.int16)
        orange = float(((r > 190) & (g > 85) & (g < 155) & (b < 70)).mean())
        red = float(((r > 130) & (g < 70) & (b < 70)).mean())
        if orange >= STATS_EXPORT_COLOR_MIN:
            return "orange"
        if red >= STATS_EXPORT_COLOR_MIN:
            return "red"
        return "none"

    def floor_popup_world(self, frame) -> int | None:
        for world, box in FLOOR_WORLD_BOX.items():
            green, _r, _d = self._ratios(frame, box)
            if green >= FLOOR_GREEN_MIN:
                return world
        return None

    def read_top_gems(self, frame) -> tuple[float | None, str]:
        """读顶栏钻石；返回 (数值或 None, OCR 原始串)。"""
        text, _lines = self._ocr_crop(frame, TOP_GEMS_BOX, scale=3)
        m = _NUM_TOKEN_RE.search(text)
        val = parse_game_number(m.group(0)) if m else None
        if val is None:
            val = parse_game_number(text)
        return val, text

    def read_drone_suits_equipped(self, frame) -> list[str]:
        """按 Suits 页 11 格顶部 2px 白条识别已装备套装（min RGB>215 占比 ≥0.8）。"""
        if frame is None or frame.size == 0:
            return []
        equipped = []
        for idx, name in enumerate(DRONE_SUIT_NAMES):
            left = 46 + 200 * (idx % 5)
            top = 478 + 128 * (idx // 5)
            base = (left + 20, top, left + 20 + 152, top + 2)
            x1, y1, x2, y2 = self._viewport.xyxy(base, frame.shape[:2])
            patch = frame[y1:y2, x1:x2]
            if patch.size == 0:
                continue
            white = ((patch[:, :, 0] > 215) & (patch[:, :, 1] > 215)
                     & (patch[:, :, 2] > 215))
            if float(white.mean()) >= DRONE_SUIT_EQUIPPED_WHITE_MIN:
                equipped.append(name)
        return equipped

    # ---- 雕像条件区（整块 OCR，按坐标归属 6 格）

    @staticmethod
    def _extract_pair(text: str):
        """从单元格文字提取 (当前, 需求)；过滤百分号数字。"""
        vals = []
        for m in _NUM_TOKEN_RE.finditer(str(text or "")):
            tail = str(text)[m.end():].lstrip()
            if tail.startswith("%"):
                continue
            num = parse_game_number(m.group(0))
            if num is not None:
                vals.append(num)
        if len(vals) >= 2:
            return float(vals[0]), float(vals[1])
        return None, None

    def read_statue_conditions(self, frame) -> tuple[list[dict] | None, str]:
        """整块 OCR 雕像条件区 6 格，固定顺序 Bar1/Bar2/Bar3/Star/Vein/Gems。

        返回 ([{"kind":..., "cur":.., "need":.., "raw":..}, ...], 错误说明)。
        """
        if frame is None or frame.size == 0:
            return None, "画面为空"
        bx1, by1, bx2, by2 = STATUE_COND_BOX
        x1, y1, x2, y2 = self._viewport.xyxy(STATUE_COND_BOX, frame.shape[:2])
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return None, "条件区裁剪为空"
        big = cv2.resize(crop, (0, 0), fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        lines = self._rapid_ocr_lines(big)
        if not lines:
            return None, "条件区 OCR 无文本"
        sx = max(1e-6, (x2 - x1) / float(bx2 - bx1))
        sy = max(1e-6, (y2 - y1) / float(by2 - by1))
        cells = {i: [] for i in range(6)}
        # 按六个基准格中心就近归属，避免固定 x 边界切到跨格文本
        centers = []
        for cbox in STATUE_COND_BOXES:
            cx = cbox[0] + cbox[2] / 2.0
            cy = cbox[1] + cbox[3] / 2.0
            centers.append((cx, cy))
        for lx0, ly0, lx1, ly1, txt in lines:
            bx = bx1 + ((lx0 + lx1) / 2.0 / 3.0) / sx
            by = by1 + ((ly0 + ly1) / 2.0 / 3.0) / sy
            slot = min(range(6), key=lambda i: (centers[i][0] - bx) ** 2
                       + (centers[i][1] - by) ** 2)
            cells[slot].append(str(txt or "").strip())
        out = []
        for i, kind in enumerate(STATUE_COND_KINDS):
            raw = " ".join(x for x in cells[i] if x)
            cur, need = self._extract_pair(raw)
            if cur is None or need is None or need <= 0:
                return None, "第 %d 格 OCR 失败（%r）" % (i + 1, raw)
            out.append({"kind": kind, "cur": cur, "need": need, "raw": raw})
        return out, ""

    def currencies_panel_open(self, frame) -> bool:
        """底部 X 红填充占比判定 Currencies 弹窗已打开。"""
        _g, red, _d = self._ratios(frame, (500, 1596, 580, 1670))
        return red >= 0.35

    def currencies_tab_selected(self, frame, tab_idx: int) -> bool:
        """6 页签选中态：选中暗红 (82,12,16)，未选亮红 (165,28,41)。"""
        if frame is None or frame.size == 0:
            return False
        x = 316 + 100 * int(tab_idx)
        x1, y1, x2, y2 = self._viewport.xyxy((x, 168, x + 80, 232), frame.shape[:2])
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return False
        b = patch[:, :, 0].astype(np.int16)
        g = patch[:, :, 1].astype(np.int16)
        r = patch[:, :, 2].astype(np.int16)
        dark = float(((r > 50) & (r < 115) & (g < 40) & (b < 50)).mean())
        bright = float(((r > 140) & (g < 60) & (b < 80)).mean())
        return dark > bright and dark >= 0.20

    # ---- Currencies 页签 1 / 6

    def _currencies_value(self, frame, x_range, row_idx: int) -> tuple[float | None, str]:
        """单行识别数字条（关闭检测的 rec），比对整行做 det+rec 稳定。"""
        y = MINECART_ROW_Y0 + row_idx * MINECART_ROW_H
        x1, y1, x2, y2 = self._viewport.xyxy(
            (x_range[0], y + 3, x_range[1], y + 35), frame.shape[:2])
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return None, ""
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        # 实机 236_Currencies_StarsTab：3x 会把 25.3b 的 b 误读成 6，2x 全部正确；
        # 优先 2x，解析失败再回退 3x。
        raw = ""
        for scale in (2, 3):
            big = cv2.resize(gray, (0, 0), fx=scale, fy=scale,
                             interpolation=cv2.INTER_CUBIC)
            raw = str(self._rapid_ocr_rec(
                cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)) or "")
            raw = raw.replace(" ", "")
            clean = raw.replace(",", "")
            m = _NUM_TOKEN_RE.search(clean)
            val = parse_game_number(m.group(0)) if m else parse_game_number(clean)
            if val is not None:
                return val, raw
        return None, raw

    def read_currencies_rows(self, frame, tab: int) -> list[dict]:
        """读取 Currencies 页签 0（Veins）或 5（Stars）的数量列表。

        返回 [{"name", "value", "raw", "row"}]；名称按固定行号映射不 OCR。
        """
        if frame is None or frame.size == 0:
            return []
        if int(tab) == 0:
            names = CURRENCIES_VEIN_NAMES
            start = MINECART_VEIN_ROW_START
            x_range = MINECART_VEIN_VAL_X
        elif int(tab) == 5:
            names = CURRENCIES_STAR_NAMES
            start = MINECART_STAR_ROW_START
            x_range = MINECART_STAR_VAL_X
        else:
            return []
        out = []
        for j, name in enumerate(names):
            row = start + j
            val, raw = self._currencies_value(frame, x_range, row)
            out.append({"name": name, "value": val, "raw": raw, "row": row})
        return out