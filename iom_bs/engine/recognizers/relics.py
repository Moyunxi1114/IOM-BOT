# -*- coding: utf-8 -*-
"""Relics 识别器：Summary 页 Divine 档 Your Average 读数、Open All 就绪/开箱启动/结束判定。"""
from __future__ import annotations

import re

import cv2
import numpy as np

from ...vision import (
    RELICS_AVG_BOX, RELICS_LIST_BOX, RELICS_LIST_CHANGE_MIN, RELICS_LIST_PIXEL_DIFF,
    RELICS_OPENALL_BOX, RELICS_OPENALL_DIM_MAX, RELICS_OPENALL_READY_MIN,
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
        lines = self._rapid_ocr_lines(big, resize=scale)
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

    def relics_openall_ready(self, frame):
        """Open All 按钮亮红（红占比不低于阈值）即重置完成、可点击开箱。"""
        if frame is None:
            return False
        return self.red_ratio(frame, RELICS_OPENALL_BOX) >= RELICS_OPENALL_READY_MIN

    def relics_openall_done(self, frame):
        """Open All 按钮由红变暗（红占比低于阈值）即开箱结束。"""
        if frame is None:
            return False
        return self.red_ratio(frame, RELICS_OPENALL_BOX) < RELICS_OPENALL_DIM_MAX

    def relics_list_changed(self, before, after):
        """Open All 点击前后遗物词条数值区是否出现内容变化（确认开箱已启动）。"""
        if before is None or after is None or before.shape[:2] != after.shape[:2]:
            return False
        x1, y1, x2, y2 = self._viewport.xyxy(RELICS_LIST_BOX, after.shape[:2])
        a = before[y1:y2, x1:x2].astype(np.int16)
        b = after[y1:y2, x1:x2].astype(np.int16)
        if a.size == 0 or a.shape != b.shape:
            return False
        diff = np.abs(a - b).mean(axis=2) > RELICS_LIST_PIXEL_DIFF
        return float(diff.mean()) >= RELICS_LIST_CHANGE_MIN