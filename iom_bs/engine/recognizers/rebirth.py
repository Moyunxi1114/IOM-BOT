# -*- coding: utf-8 -*-
"""重生 小工具识别器：World Quest 文字、楼层 Auto 开态、Buy All / Prestige 页面就绪。"""
from __future__ import annotations

import re

import cv2

from ...vision import (
    REBIRTH_AUTO_BOX, REBIRTH_AUTO_GREEN_MIN, REBIRTH_BUY_ALL_BOX,
    REBIRTH_BUY_ALL_RED_MIN, REBIRTH_PRESTIGE_BOX, REBIRTH_PRESTIGE_RED_MIN,
    REBIRTH_WQ_BOX, REBIRTH_WQ_OCR_SCALE,
)
from .base import RecognizerBase


class RebirthRecognizer(RecognizerBase):
    def rebirth_auto_enabled(self, frame):
        """主界面右侧 Auto 按钮是否亮绿（自动下一层已开启）。"""
        if frame is None:
            return False
        x1, y1, x2, y2 = self._viewport.xyxy(REBIRTH_AUTO_BOX, frame.shape[:2])
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return False
        b = patch[:, :, 0].astype(int)
        g = patch[:, :, 1].astype(int)
        r = patch[:, :, 2].astype(int)
        green = (g > 140) & (r < 90) & (b < 120)
        return float(green.mean()) >= REBIRTH_AUTO_GREEN_MIN

    def rebirth_buy_all_ready(self, frame):
        """Upgrades 页右下角 Buy All 处于红底待点（页面已就绪）。"""
        if frame is None:
            return False
        return self.red_ratio(frame, REBIRTH_BUY_ALL_BOX) >= REBIRTH_BUY_ALL_RED_MIN

    def rebirth_prestige_ready(self, frame):
        """Prestige 页红色 Prestige 按钮可见（页面已就绪）。"""
        if frame is None:
            return False
        return self.red_ratio(frame, REBIRTH_PRESTIGE_BOX) >= REBIRTH_PRESTIGE_RED_MIN

    def rebirth_world_quest_visible(self, frame):
        """主界面顶部 Modifiers 面板里是否出现 World Quest（当前在世界4）。"""
        if frame is None:
            return False
        x1, y1, x2, y2 = self._viewport.xyxy(REBIRTH_WQ_BOX, frame.shape[:2])
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return False
        scale = REBIRTH_WQ_OCR_SCALE
        big = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        text = " ".join(str(part[-1]) for part in self._rapid_ocr_lines(big))
        letters = re.sub(r"[^a-z]", "", text.lower())
        return "worldquest" in letters
