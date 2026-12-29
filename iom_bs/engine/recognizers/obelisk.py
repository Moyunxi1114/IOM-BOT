# -*- coding: utf-8 -*-
"""Obelisk 识别器：战斗页右上角 Exit 按钮判定、Fight Duration 读数。"""
from __future__ import annotations

import re

import cv2
import numpy as np

from ...vision import (
    OB_EXIT_BOX, OB_EXIT_RED, OB_FIGHT_DURATION_BOX, OB_RETURN_BOX,
    OB_RETURN_RED,
)
from .base import RecognizerBase


class ObeliskRecognizer(RecognizerBase):
    def fight_duration_seconds(self, frame):
        """读 Obelisk Stats 面板的 Fight Duration（M:SS）→ 秒数；读不到返回 None。"""
        if frame is None or getattr(frame, "size", 0) == 0:
            return None
        x1, y1, x2, y2 = self._viewport.xyxy(OB_FIGHT_DURATION_BOX, frame.shape[:2])
        crop = frame[max(0, y1):max(0, y2), max(0, x1):max(0, x2)]
        if crop.size == 0:
            return None
        big = cv2.resize(crop, (0, 0), fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        lines = self._rapid_ocr_lines(big)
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