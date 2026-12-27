# -*- coding: utf-8 -*-
"""Relics 识别器：Summary 页 Divine 档 Your Average 读数、Open All 开箱结束判定。"""
from __future__ import annotations

import re

import cv2

from ...vision import (
    RELICS_AVG_BOX, RELICS_OPENALL_BOX, RELICS_OPENALL_DIM_MAX,
    RELICS_READ_OCR_SCALE,
)
from .base import RecognizerBase

_AVG_RE = re.compile(r"1\s*/\s*([0-9][0-9,\.]*)")


class RelicsRecognizer(RecognizerBase):
    def read_relics_average(self, frame):
        """读 Summary 页 Your Average 的 1/N，返回 (识别全文, 分母 N)；读不出时 N 为 None。"""
        if frame is None:
            return "", None
        x1, y1, x2, y2 = self._viewport.xyxy(RELICS_AVG_BOX, frame.shape[:2])
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return "", None
        scale = RELICS_READ_OCR_SCALE
        big = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        lines = self._rapid_ocr_lines(big)
        text = " ".join(str(part[-1]) for part in lines)
        match = _AVG_RE.search(text)
        if not match:
            return text, None
        raw = match.group(1).replace(",", "").rstrip(".")
        try:
            value = float(raw)
        except ValueError:
            return text, None
        return text, int(value) if value.is_integer() else value

    def relics_openall_done(self, frame):
        """Open All 按钮由红变暗（红占比低于阈值）即开箱结束。"""
        if frame is None:
            return False
        return self.red_ratio(frame, RELICS_OPENALL_BOX) < RELICS_OPENALL_DIM_MAX