# -*- coding: utf-8 -*-
"""观星 / 黑洞 / 星星卡片识别器（AutoFarm 复用）。"""

from __future__ import annotations

import re

import cv2
import numpy as np

from ...game_json import parse_game_number
from ...statues import STAR_INDEX, STAR_NAMES
from ...vision import (
    BLACKHOLE_LOOKUP_MAX_ERROR, STARGAZING_BLACK_HOLE_FEED_BOX,
    STARGAZING_BLACK_HOLE_TEXT_BOXES, STARGAZING_ROTATION_BOXES,
    STARGAZING_WISH_BOX, STARGAZING_WISH_FLOOR_BOX,
    STARGAZING_WISH_FLOOR_CYAN_MIN, STARGAZING_WISH_RED_MIN, STAR_BUY_BOX_REL,
    STAR_BUY_GREEN_MIN, STAR_BUY_RED_MIN, STAR_CARD_VISIBLE_BAND,
    STAR_FOLLOW_DY, STAR_FOLLOW_X,
    STAR_HEADER_SCAN_BOX, STAR_HIDE_CHECK_BOX, STAR_HIDE_WHITE_MIN,
    STAR_HIDE_WHITE_OFF_MAX,
)
from .base import RecognizerBase

BLACKHOLE_MIN_MARGIN = 0.05
_STAR_KEYS = {re.sub(r"[^a-z]", "", s.lower()): s for s in STAR_NAMES}
_NUM_TOKEN_RE = re.compile(
    r"\d+(?:\.\d+)?(?:[eE][+-]?\d+|[a-zA-Z]+)?"
)


def _star_name_from_text(text: str) -> str | None:
    key = re.sub(r"[^a-z]", "", str(text or "").lower())
    if not key:
        return None
    if key in _STAR_KEYS:
        return _STAR_KEYS[key]
    if len(key) >= 3:
        hits = [name for k, name in _STAR_KEYS.items()
                if (len(k) >= 3 and (k.endswith(key) or key.endswith(k)))]
        if len(hits) == 1:
            return hits[0]
    return None


def resolve_blackhole_slots(slots: list[dict], vein_rows: list[dict],
                            star_rows: list[dict], *,
                            max_error: float = BLACKHOLE_LOOKUP_MAX_ERROR,
                            min_margin: float = BLACKHOLE_MIN_MARGIN):
    """把三槽当前持有量用 Currencies 列表做最近邻反查。

    slots 每项需含 kind/cur/need；vein_rows/star_rows 每项含 name/value。
    返回 (resolved_list, warning)。只有 cur 缺失等硬错误才返回 (None, error)；
    单槽歧义/超阈时该槽 name=None（保留 cur/need 供「已达标槽位无需名字」判断），
    并在 warning 中说明。调用方对缺口槽位要求 name 必须唯一。
    """
    if len(slots) != 3:
        return None, "黑洞槽位不是 3 个"
    resolved = []
    warnings = []
    for idx, slot in enumerate(slots):
        cur = slot.get("cur")
        if cur is None or cur < 0:
            return None, "槽位 %d 当前量缺失" % (idx + 1)
        need = float(slot.get("need") or 0.0)
        rows = vein_rows if idx == 0 else star_rows
        cand = []
        for item in rows or []:
            val = item.get("value")
            if val is None or val <= 0:
                continue
            err = abs(float(cur) - float(val)) / float(val)
            cand.append((err, str(item.get("name") or "")))
        cand = [c for c in cand if c[1]]
        cand.sort()
        best_name = None
        best_err = None
        if not cand:
            warnings.append("槽位 %d 候选列表为空" % (idx + 1))
        else:
            best_err, top_name = cand[0]
            if best_err > float(max_error):
                warnings.append("槽位 %d 数值反查超阈（最佳=%s 误差=%.1f%%）"
                                % (idx + 1, top_name, best_err * 100.0))
            elif len(cand) > 1 and cand[1][0] - best_err < float(min_margin):
                warnings.append(
                    "槽位 %d 数值反查不唯一（%s %.1f%% / %s %.1f%%）"
                    % (idx + 1, top_name, best_err * 100.0,
                       cand[1][1], cand[1][0] * 100.0))
            else:
                best_name = top_name
        resolved.append({
            "kind": "vein" if idx == 0 else "star",
            "name": best_name,
            "cur": float(cur),
            "need": need,
            "error": None if best_err is None else float(best_err),
            "slot": idx + 1,
            "candidates": [
                {"name": nm, "error": float(er)} for er, nm in cand[:2]
            ],
        })
    return resolved, "；".join(warnings)


class StargazingRecognizer(RecognizerBase):
    """StargazingRecognizer：Stars / Wish / 黑洞三槽数值识别。"""

    def _btn_ratios(self, frame, base_box):
        """基准框 x1,y1,x2,y2 的 (亮红占比, 亮绿占比)。"""
        if frame is None or frame.size == 0:
            return 0.0, 0.0
        x1, y1, x2, y2 = self._viewport.xyxy(base_box, frame.shape[:2])
        if x2 <= x1 or y2 <= y1:
            return 0.0, 0.0
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return 0.0, 0.0
        b = patch[:, :, 0].astype(np.int16)
        g = patch[:, :, 1].astype(np.int16)
        r = patch[:, :, 2].astype(np.int16)
        red = float(((r > 135) & (g < 70) & (b < 70)).mean())
        green = float(((g > 130) & (r < 90) & (b < 110)).mean())
        return red, green

    def stargazing_wish_visible(self, frame) -> bool:
        """Stars 页左上 Wish 入口：常态红 / 弹窗展开后橙，均视为可见。"""
        if frame is None or frame.size == 0:
            return False
        x1, y1, x2, y2 = self._viewport.xyxy(STARGAZING_WISH_BOX, frame.shape[:2])
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return False
        b = patch[:, :, 0].astype(np.int16)
        g = patch[:, :, 1].astype(np.int16)
        r = patch[:, :, 2].astype(np.int16)
        redish = (
            ((r > 135) & (g < 95) & (b < 90))
            | ((r > 170) & (g >= 60) & (g < 180) & (b < 100))
        )
        return float(redish.mean()) >= STARGAZING_WISH_RED_MIN

    def star_follow_state(self, frame, y_title: int) -> str:
        """星卡左侧跟随按钮：red 可点 / green 已跟随 / unknown。"""
        box = (130, int(y_title) + 280, 200, int(y_title) + 345)
        red, green = self._btn_ratios(frame, box)
        if green >= 0.10:
            return "green"
        if red >= 0.10:
            return "red"
        return "unknown"

    def wish_popup_open(self, frame) -> bool:
        """Wish 弹窗展开判定：Current Floor 青色文字在框内占比达阈值。

        不看 A~E 列按钮框的红/绿：弹窗关闭时 Stars 页 “All Star Multi” 的绿色
        Maxed 按钮落在 D/E 框内，会把关闭态误判为已展开且当前列=D。
        """
        if frame is None or frame.size == 0:
            return False
        x1, y1, x2, y2 = self._viewport.xyxy(STARGAZING_WISH_FLOOR_BOX, frame.shape[:2])
        if x2 <= x1 or y2 <= y1:
            return False
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return False
        b = patch[:, :, 0].astype(np.int16)
        g = patch[:, :, 1].astype(np.int16)
        r = patch[:, :, 2].astype(np.int16)
        cyan = (r < 90) & (g > 180) & (b > 180)
        return float(cyan.mean()) >= STARGAZING_WISH_FLOOR_CYAN_MIN

    def wish_active_column(self, frame) -> str | None:
        """返回 Wish 弹窗当前绿色激活列 A~E；无绿列（解锁态）返回 None。"""
        for col, box in STARGAZING_ROTATION_BOXES.items():
            _r, green = self._btn_ratios(frame, box)
            if green >= 0.20:
                return col
        return None

    def read_star_hide_checked(self, frame) -> bool | None:
        """左上菜单展开时判 Hide Maxed Stars 复选框；未展开/异常返回 None。"""
        if frame is None or frame.size == 0:
            return None
        x1, y1, x2, y2 = self._viewport.xyxy(STAR_HIDE_CHECK_BOX, frame.shape[:2])
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return None
        white = ((patch[:, :, 0] > 195) & (patch[:, :, 1] > 195)
                 & (patch[:, :, 2] > 195))
        ratio = float(white.mean())
        if ratio >= STAR_HIDE_WHITE_MIN:
            return True
        if ratio <= STAR_HIDE_WHITE_OFF_MAX:
            return False
        return None

    def _ocr_band_base_lines(self, frame, base_box):
        """OCR 基准框，返回还原到 1080×1920 基准坐标的 [(x0,y0,x1,y1,text)]。"""
        if frame is None or frame.size == 0:
            return []
        bx1, by1, _bx2, _by2 = base_box
        x1, y1, x2, y2 = self._viewport.xyxy(base_box, frame.shape[:2])
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return []
        sx, sy = self._viewport.frame_scale(frame.shape[:2])
        out = []
        for lx0, ly0, lx1, ly1, txt in self._rapid_ocr_lines(crop):
            out.append((bx1 + lx0 / max(1e-6, sx), by1 + ly0 / max(1e-6, sy),
                        bx1 + lx1 / max(1e-6, sx), by1 + ly1 / max(1e-6, sy),
                        str(txt or "").strip()))
        return out

    def read_visible_star_cards(self, frame) -> list[dict]:
        """识别 Stars 当前屏可见星卡（名称/标题 y/购买态/跟随位置）。"""
        lines = self._ocr_band_base_lines(frame, STAR_HEADER_SCAN_BOX)
        cards = []
        seen = set()
        for x0, y0, x1, y1, txt in lines:
            cx = (x0 + x1) / 2.0
            cy = (y0 + y1) / 2.0
            if not (380 <= cx <= 680):
                continue
            name = _star_name_from_text(txt)
            if name is None or name in seen:
                continue
            seen.add(name)
            y_name = int(round(cy))
            buy_y = y_name + 346
            buy_state = "offscreen"
            if 420 <= buy_y <= 1600:
                rel_x, rel_y, rel_w, rel_h = STAR_BUY_BOX_REL
                box = (rel_x, y_name + rel_y, rel_x + rel_w, y_name + rel_y + rel_h)
                red, green = self._btn_ratios(frame, box)
                if green >= STAR_BUY_GREEN_MIN:
                    buy_state = "green"
                elif red >= STAR_BUY_RED_MIN:
                    buy_state = "red"
                else:
                    buy_state = "dark"
            cards.append({
                "name": name,
                "index": STAR_INDEX[name],
                "y_title": y_name,
                "fully_visible": (STAR_CARD_VISIBLE_BAND[0] <= y_name
                                  <= STAR_CARD_VISIBLE_BAND[1]),
                "follow_pos": (STAR_FOLLOW_X, y_name + STAR_FOLLOW_DY),
                "follow_state": self.star_follow_state(frame, y_name),
                "buy_pos": (820, buy_y),
                "buy_state": buy_state,
            })
        cards.sort(key=lambda c: c["y_title"])
        return cards

    def _ocr_blackhole_pair(self, frame, base_box):
        """读单槽当前量/需求量，返回 (cur, need, raw)。"""
        if frame is None or frame.size == 0:
            return None, None, ""
        x1, y1, x2, y2 = self._viewport.xyxy(base_box, frame.shape[:2])
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return None, None, ""
        norm = cv2.normalize(crop, None, 0, 255, cv2.NORM_MINMAX)
        big = cv2.resize(norm, (0, 0), fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        lines = sorted(self._rapid_ocr_lines(big), key=lambda it: it[1])
        texts = [str(it[4] or "").strip() for it in lines if str(it[4] or "").strip()]
        raw = " | ".join(texts)
        vals = []
        for m in _NUM_TOKEN_RE.finditer(raw):
            tail = raw[m.end():].lstrip()
            if tail.startswith("%"):
                continue
            num = parse_game_number(m.group(0))
            if num is not None:
                vals.append(num)
        if len(vals) >= 2:
            return float(vals[0]), float(vals[1]), raw
        return None, None, raw

    def read_black_hole_requirements(self, frame) -> tuple[list[dict] | None, str]:
        """读黑洞 3 槽当前量/需求量（不依赖图标模板，名字由 Currencies 反查）。"""
        if frame is None or frame.size == 0:
            return None, "画面为空"
        out = []
        for idx, box in enumerate(STARGAZING_BLACK_HOLE_TEXT_BOXES):
            cur, need, raw = self._ocr_blackhole_pair(frame, box)
            if cur is None or need is None or need <= 0:
                return None, "槽位 %d 数值 OCR 失败（%r）" % (idx + 1, raw)
            out.append({
                "slot": idx + 1,
                "kind": "vein" if idx == 0 else "star",
                "cur": float(cur), "need": float(need), "raw": raw,
            })
        return out, ""

    def black_hole_feed_state(self, frame) -> str:
        """Feed 三态：ready（亮红/亮绿）/ dark（未集满暗灰）/ unknown。"""
        if frame is None or frame.size == 0:
            return "unknown"
        red, green = self._btn_ratios(frame, STARGAZING_BLACK_HOLE_FEED_BOX)
        if red >= 0.25 or green >= 0.25:
            return "ready"
        x1, y1, x2, y2 = self._viewport.xyxy(STARGAZING_BLACK_HOLE_FEED_BOX, frame.shape[:2])
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return "unknown"
        mean = patch.reshape(-1, 3).mean(axis=0)
        b, g, r = float(mean[0]), float(mean[1]), float(mean[2])
        # 未集满为暗灰；实测截图 221 均值约 B36/G23/R20，统一按暗色处理
        if max(b, g, r) < 130 or (abs(r - 90) <= 30 and abs(g - 93) <= 30
                                   and abs(b - 123) <= 35):
            return "dark"
        return "unknown"

    def black_hole_confirm_candidate(self, frame) -> dict | None:
        """在 Feed 二次确认弹窗里找明确确认按钮（OCR 候选；未实测前仅记录不盲点）。"""
        if frame is None or frame.size == 0:
            return None
        lines = self._rapid_ocr_lines(frame)
        keys = ("confirm", "yes", "continue", "ok", "feed")
        cands = []
        for x0, y0, x1, y1, txt in lines:
            low = str(txt or "").lower()
            if any(k == low.strip() or k in low for k in keys):
                cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
                if 300 <= cy <= 1650:
                    cands.append({"text": txt, "pos": (int(cx), int(cy))})
        return cands[0] if len(cands) == 1 else None