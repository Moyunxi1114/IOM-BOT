# -*- coding: utf-8 -*-
"""Obelisk 识别器：战斗页 Exit 判定、Fight Duration 读数、战斗结束战果读数。"""
from __future__ import annotations

import re

import cv2
import numpy as np

from ...game_json import parse_game_number
from ...vision import (
    OB_DAMAGE_BOX, OB_EXIT_BOX, OB_EXIT_RED, OB_FIGHT_DURATION_BOX,
    OB_HEALTH_BOX, OB_LOW_DAMAGE_RED, OB_LOW_DAMAGE_WARN_BOX,
    OB_PICKAXE_VALUE_BOX, OB_RETURN_BOX, OB_RETURN_RED, OB_TIME_LEFT_BOX,
)
from .base import RecognizerBase

# 战斗页数字 token（与 farm.py 同一口径：Standard 后缀 / 科学计数 / 纯数字）
_NUM_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+|[a-zA-Z]+)?")
_PERCENT_RE = re.compile(r"(\d{1,3})\s*%")


class ObeliskRecognizer(RecognizerBase):
    def _ocr_box_lines(self, frame, box, scale=1):
        """裁基准框做 RapidOCR，返回 [(x0, y0, x1, y1, text)]；scale 为放大倍率。"""
        if frame is None or getattr(frame, "size", 0) == 0:
            return []
        x1, y1, x2, y2 = self._viewport.xyxy(box, frame.shape[:2])
        crop = frame[max(0, y1):max(0, y2), max(0, x1):max(0, x2)]
        if crop.size == 0:
            return []
        if scale != 1:
            crop = cv2.resize(crop, (0, 0), fx=scale, fy=scale,
                              interpolation=cv2.INTER_CUBIC)
        return self._rapid_ocr_lines(crop, resize=scale)

    def obelisk_time_left_zero(self, frame):
        """长按结束后战斗页 Time Left 是否归零（OCR 读出 0:00 才算）。"""
        lines = self._ocr_box_lines(frame, OB_TIME_LEFT_BOX)
        text = re.sub(r"\s+", "", " ".join(str(it[4] or "") for it in lines if it[4]))
        return re.search(r"(?<!\d)0:00(?!\d)", text) is not None

    def obelisk_damage_dealt(self, frame):
        """读战斗结束页左上 Damage Dealt 数值；返回 (数值或 None, OCR 原始串)。"""
        lines = self._ocr_box_lines(frame, OB_DAMAGE_BOX)
        raw = " ".join(str(it[4] or "").strip() for it in lines if it[4]).strip()
        for it in lines:
            m = _NUM_TOKEN_RE.search(str(it[4] or ""))
            if m is None:
                continue
            val = parse_game_number(m.group(0))
            if val is not None:
                return val, m.group(0)
        return None, raw

    def obelisk_health(self, frame):
        """读战斗页 Obelisk Health 血条；返回 (剩余血量或 None, 百分比或 None, 读数文本/原始串)。"""
        lines = self._ocr_box_lines(frame, OB_HEALTH_BOX)
        raw = " ".join(str(it[4] or "").strip() for it in lines if it[4]).strip()
        value, value_text, percent = None, "", None
        for it in lines:
            text = str(it[4] or "").strip()
            if not text:
                continue
            mp = _PERCENT_RE.search(text)
            if mp is not None:
                p = int(mp.group(1))
                if 0 <= p <= 100:
                    percent = p
                continue
            m = _NUM_TOKEN_RE.search(text)
            if m is None:
                continue
            val = parse_game_number(m.group(0))
            if val is not None:
                value, value_text = val, m.group(0)
        return value, percent, value_text or raw

    def fight_duration_seconds(self, frame):
        """读 Obelisk Stats 面板的 Fight Duration（M:SS）→ 秒数；读不到返回 None。"""
        if frame is None or getattr(frame, "size", 0) == 0:
            return None
        x1, y1, x2, y2 = self._viewport.xyxy(OB_FIGHT_DURATION_BOX, frame.shape[:2])
        crop = frame[max(0, y1):max(0, y2), max(0, x1):max(0, x2)]
        if crop.size == 0:
            return None
        big = cv2.resize(crop, (0, 0), fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        lines = self._rapid_ocr_lines(big, resize=3)
        text = "".join(str(it[4] or "") for it in lines if it[4])
        m = re.search(r"(\d{1,2}):([0-5]\d)", re.sub(r"\s+", "", text))
        if m is None:
            return None
        dur = int(m.group(1)) * 60 + int(m.group(2))
        if dur < 1 or dur > 600:
            return None
        return dur

    def is_ob_exit(self, frame):
        """判断右上角那个是不是 Obelisk 战斗页的 Exit：红底 + 居中白叉。

        只看红色会和商店里的红色购买按钮撞脸，所以必须看见白叉才算。
        """
        if frame is None:
            return False
        if self.red_ratio(frame, OB_EXIT_BOX) < OB_EXIT_RED:
            return False
        x1, y1, x2, y2 = self._viewport.xyxy(OB_EXIT_BOX, frame.shape[:2])
        sub = frame[max(0, y1):max(0, y2), max(0, x1):max(0, x2)]
        if sub.size == 0:
            return False
        h, w = sub.shape[:2]
        core = sub[int(h * 0.30):int(h * 0.70), int(w * 0.30):int(w * 0.70)]
        if core.size == 0:
            return False
        bb = core[:, :, 0].astype(np.int16)
        gg = core[:, :, 1].astype(np.int16)
        rr = core[:, :, 2].astype(np.int16)
        white = (rr > 190) & (gg > 190) & (bb > 190)
        return float(white.mean()) >= 0.06

    def obelisk_damage_below_armor(self, frame):
        """Fight 页是否出现「Pickaxe Damage 低于 Armor」警告。

        两个提示同时命中才算：右上角 Pickaxe Damage 数值变红、Attack 按钮右侧
        红字警告框；正常页两处红像素占比实测均为 0，阈值取 2%。
        """
        if frame is None or getattr(frame, "size", 0) == 0:
            return False
        for box in (OB_PICKAXE_VALUE_BOX, OB_LOW_DAMAGE_WARN_BOX):
            x1, y1, x2, y2 = self._viewport.xyxy(box, frame.shape[:2])
            patch = frame[max(0, y1):max(0, y2), max(0, x1):max(0, x2)]
            if patch.size == 0:
                return False
            b = patch[:, :, 0].astype(np.int16)
            g = patch[:, :, 1].astype(np.int16)
            r = patch[:, :, 2].astype(np.int16)
            red = (r >= 150) & (g <= 100) & (b <= 100)
            if float(red.mean()) < OB_LOW_DAMAGE_RED:
                return False
        return True

    def is_ob_settle(self, frame):
        """判断是不是 Obelisk 奖励/结算页：中间大红按钮写着 Return To Mines。

        Fight 页同位置也有一块红按钮（Attack Obelisk），只看红色会误点成攻击，
        所以必须 OCR 认出 Return To Mines 才算。
        """
        if frame is None:
            return False
        if self.red_ratio(frame, OB_RETURN_BOX) < OB_RETURN_RED:
            return False
        x1, y1, x2, y2 = self._viewport.xyxy(OB_RETURN_BOX, frame.shape[:2])
        sub = frame[max(0, y1):max(0, y2), max(0, x1):max(0, x2)]
        if sub.size == 0:
            return False
        lines = self._rapid_ocr_lines(sub)
        text = " ".join(str(it[4] or "") for it in lines if it[4]).lower()
        return "return" in text and "mines" in text