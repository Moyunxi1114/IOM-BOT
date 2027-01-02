# -*- coding: utf-8 -*-
"""Arcanist 识别器：Satchel / 当前 Essence / 战斗状态读取。"""

from __future__ import annotations

import re

import cv2

from ...vision import (
    ARCANIST_AWAY_POPUP_BOX, ARCANIST_MENU_BTN_BOX,
    ARCANIST_PAGE_ORANGE_MIN, ARCANIST_PAGE_RED_MIN,
    ARCANIST_SATCHEL_BTN_BOX, ARCANIST_SATCHEL_OPEN_MAX_RED,
    ESSENCE_NAMES, ESSENCE_SATCHEL_CELLS,
    crop_region, template_at_scale,
)
from .base import (
    RecognizerBase, ESSENCE_BATTLE_REGION, ESSENCE_BATTLE_SCALES,
    ESSENCE_COUNT_SUFFIX, ESSENCE_ICON_MARGIN, ESSENCE_ICON_MIN_SCORE,
    ESSENCE_ICON_REGION, ESSENCE_NUMBER_Y, ESSENCE_OCR_SCALES, ESSENCE_PAD,
)


class ArcanistRecognizer(RecognizerBase):
    def _orange_ratio(self, frame, box):
        """框里橙底按钮（Satchel 未选中/选中）的像素占比。"""
        x1, y1, x2, y2 = self._viewport.xyxy(box, frame.shape[:2])
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return 0.0
        b = patch[:, :, 0].astype(int)
        g = patch[:, :, 1].astype(int)
        r = patch[:, :, 2].astype(int)
        orange = (r > 110) & (r > g + 25) & (g < 145) & (b < 115)
        return float(orange.mean())

    def arcanist_page_info(self, frame):
        """Arcanist 页面校验指标：顶部红按钮 + Satchel 按钮颜色。"""
        if frame is None or not getattr(frame, "size", 0):
            return {"is_page": False, "satchel_open": False,
                    "menu_red": 0.0, "satchel_orange": 0.0, "satchel_red": 0.0}
        try:
            menu_red = float(self.red_ratio(frame, ARCANIST_MENU_BTN_BOX))
            sat_orange = float(self._orange_ratio(frame, ARCANIST_SATCHEL_BTN_BOX))
            sat_red = float(self.red_ratio(frame, ARCANIST_SATCHEL_BTN_BOX))
        except Exception:
            return {"is_page": False, "satchel_open": False,
                    "menu_red": 0.0, "satchel_orange": 0.0, "satchel_red": 0.0}
        is_page = (menu_red >= ARCANIST_PAGE_RED_MIN
                   and sat_orange >= ARCANIST_PAGE_ORANGE_MIN)
        return {
            "is_page": bool(is_page),
            "satchel_open": bool(is_page and sat_red < ARCANIST_SATCHEL_OPEN_MAX_RED),
            "menu_red": round(menu_red, 3),
            "satchel_orange": round(sat_orange, 3),
            "satchel_red": round(sat_red, 3),
        }

    def arcanist_page_visible(self, frame):
        """当前帧是否为 Arcanist 主页面（含任意子页），避免误点落在菜单/主界面。"""
        return bool(self.arcanist_page_info(frame).get("is_page"))

    def arcanist_satchel_open(self, frame):
        """当前帧是否已打开 Satchel 资源弹层（Arcanist 页且 Satchel 按钮处于选中态）。"""
        return bool(self.arcanist_page_info(frame).get("satchel_open"))

    @staticmethod
    def _parse_essence_count(text):
        """把 `1049` / `15.5k` 这类计数转成可比较的数值；解析失败返回 None。"""
        raw = "".join(str(text or "").lower().split())
        m = re.search(r"(\d+(?:[.,]\d+)?)([a-z]*)", raw)
        if not m:
            return None
        number = float(m.group(1).replace(",", "."))
        suffix = m.group(2)
        if not suffix:
            return number
        scale = ESSENCE_COUNT_SUFFIX.get(suffix)
        return None if scale is None else number * scale

    def read_essence_satchel(self, frame):
        """读取 Satchel 第一排 5 格 Essence 数量。

        返回 [(格位, 原始读数, 数值或 None)]；剪影/空位不返回，
        本格有白字但三档倍率都解析失败的保留 None 交给调用方中止调整。
        """
        if frame is None:
            return []
        sx, sy = self._viewport.frame_scale(frame.shape[:2])
        out = []
        for idx, (bx, by, bw, bh) in enumerate(ESSENCE_SATCHEL_CELLS):
            box = [int(round(bx * sx)), int(round(by * sy)),
                   max(1, int(round(bw * sx))), max(1, int(round(bh * sy)))]
            cell, _, _ = crop_region(frame, box)
            if cell is None:
                continue
            y0 = max(0, min(cell.shape[0] - 1, int(round(ESSENCE_NUMBER_Y[0] * sy))))
            y1 = max(y0 + 1, min(cell.shape[0], int(round(ESSENCE_NUMBER_Y[1] * sy))))
            strip = cell[y0:y1, :]
            if strip.size == 0:
                continue
            white = ((strip[:, :, 0] > 200) & (strip[:, :, 1] > 200)
                     & (strip[:, :, 2] > 200))
            if not white.any():
                continue
            padded = cv2.copyMakeBorder(
                strip, ESSENCE_PAD, ESSENCE_PAD, ESSENCE_PAD, ESSENCE_PAD,
                cv2.BORDER_CONSTANT, value=(0, 0, 0))
            gray = cv2.cvtColor(padded, cv2.COLOR_BGR2GRAY)
            votes = {}
            raw_last = ""
            for scale in ESSENCE_OCR_SCALES:
                big = cv2.resize(gray, None, fx=scale, fy=scale,
                                 interpolation=cv2.INTER_CUBIC)
                raw = self._rapid_ocr_rec(big, resize=scale)
                if raw and not raw_last:
                    raw_last = raw
                value = self._parse_essence_count(raw)
                if value is None:
                    continue
                if value not in votes:
                    votes[value] = [0, raw]
                votes[value][0] += 1
            if not votes:
                out.append((idx, raw_last, None))
                continue
            best = max(votes, key=lambda v: votes[v][0])
            out.append((idx, votes[best][1], best))
        return out

    def _match_essence_icon(self, frame):
        """Essence 子页左上角当前种类图标匹配。

        返回 (格位或 None, 最高分种类名, 最高分, 第二名分)；最高分 ≥
        ESSENCE_ICON_MIN_SCORE 且领先第二名 ≥ ESSENCE_ICON_MARGIN 才算命中。
        """
        if frame is None or not self._essence_icons:
            return None, "", 0.0, 0.0
        sx, sy = self._viewport.frame_scale(frame.shape[:2])
        box = [int(round(ESSENCE_ICON_REGION[0] * sx)),
               int(round(ESSENCE_ICON_REGION[1] * sy)),
               max(1, int(round(ESSENCE_ICON_REGION[2] * sx))),
               max(1, int(round(ESSENCE_ICON_REGION[3] * sy)))]
        crop, _, _ = crop_region(frame, box)
        if crop is None:
            return None, "", 0.0, 0.0
        scores = []
        for idx, key in enumerate(ESSENCE_NAMES):
            tpl = self._essence_icons.get(key)
            if tpl is None:
                continue
            img = template_at_scale(tpl, sx)
            th, tw = img.shape[:2]
            if th > crop.shape[0] or tw > crop.shape[1]:
                continue
            result = cv2.matchTemplate(crop, img, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, _ = cv2.minMaxLoc(result)
            scores.append((float(max_val), idx, key))
        if not scores:
            return None, "", 0.0, 0.0
        scores.sort(reverse=True)
        top_score, top_idx, top_key = scores[0]
        second = scores[1][0] if len(scores) > 1 else 0.0
        if (top_score >= ESSENCE_ICON_MIN_SCORE
                and top_score - second >= ESSENCE_ICON_MARGIN):
            return top_idx, top_key, top_score, second
        return None, top_key, top_score, second

    def read_essence_current(self, frame):
        """读 Essence 子页当前采集种类，返回 (格位或 None, 说明文字)。

        按左上角当前种类图标判定；认不出返回 None，说明文字里带图标最高分与第二名分。
        """
        icon_idx, top_key, top_score, second = self._match_essence_icon(frame)
        if icon_idx is not None:
            return icon_idx, "%s（%.2f）" % (top_key, top_score)
        detail = "图标最高 %s %.2f，第二名 %.2f" % (top_key or "无", top_score, second)
        return None, detail

    def arcanist_away_popup_visible(self, frame):
        """识别 Arcanist 页 `While you were away` 挂机收益弹窗（看 Tap to dismiss 文本）。"""
        if frame is None:
            return False
        sx, sy = self._viewport.frame_scale(frame.shape[:2])
        box = [int(round(ARCANIST_AWAY_POPUP_BOX[0] * sx)),
               int(round(ARCANIST_AWAY_POPUP_BOX[1] * sy)),
               max(1, int(round(ARCANIST_AWAY_POPUP_BOX[2] * sx))),
               max(1, int(round(ARCANIST_AWAY_POPUP_BOX[3] * sy)))]
        crop, _, _ = crop_region(frame, box)
        if crop is None:
            return False
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        big = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        raw = self._rapid_ocr_rec(big, resize=2)
        return "dismiss" in " ".join(raw.lower().split())

    def read_essence_battle(self, frame):
        """识别 Essence 子页战斗状态，返回 (状态, 剩余血量比例或 None, OCR 原文)。

        状态："respawn"=战斗结束等刷新；"battle"=战斗中（比例可解析）；
        None=认不出。区域同时覆盖血条框与 Respawn 框，按 OCR 文字区分。
        """
        if frame is None:
            return None, None, ""
        sx, sy = self._viewport.frame_scale(frame.shape[:2])
        box = [int(round(ESSENCE_BATTLE_REGION[0] * sx)),
               int(round(ESSENCE_BATTLE_REGION[1] * sy)),
               max(1, int(round(ESSENCE_BATTLE_REGION[2] * sx))),
               max(1, int(round(ESSENCE_BATTLE_REGION[3] * sy)))]
        crop, _, _ = crop_region(frame, box)
        if crop is None:
            return None, None, ""
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        last = ""
        for scale in ESSENCE_BATTLE_SCALES:
            big = cv2.resize(gray, None, fx=scale, fy=scale,
                             interpolation=cv2.INTER_CUBIC)
            raw = self._rapid_ocr_rec(big, resize=scale)
            if raw:
                last = raw
            if "respawn" in raw.lower():
                return "respawn", None, raw
            m = re.search(r"(\d+)\s*/\s*(\d+)", raw)
            if m and int(m.group(2)) > 0:
                return "battle", int(m.group(1)) / int(m.group(2)), raw
        return None, None, last
