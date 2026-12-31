# -*- coding: utf-8 -*-
"""重生 小工具识别器：World Quest 文字、楼层 Auto 开态、Buy All / Prestige 页面就绪、Contracts 可买行。"""
from __future__ import annotations

import re

import cv2
import numpy as np

from ...vision import (
    REBIRTH_AUTO_BOX, REBIRTH_AUTO_GREEN_MIN, REBIRTH_BUY_ALL_BOX,
    REBIRTH_BUY_ALL_ORANGE_MIN, REBIRTH_BUY_ALL_RED_MIN,
    REBIRTH_CONTRACT_BUY_DARK_MIN, REBIRTH_CONTRACT_BUY_GREEN_MIN,
    REBIRTH_CONTRACT_BUY_RED_MIN, REBIRTH_CONTRACT_BUTTON_BOX_REL,
    REBIRTH_CONTRACT_LEVEL_BOX_REL, REBIRTH_CONTRACT_LIST_BOX,
    REBIRTH_CONTRACT_MULT_BOX, REBIRTH_CONTRACT_MULT_GREEN_MIN,
    REBIRTH_CONTRACT_ROW_MARGIN, REBIRTH_CONTRACT_ROW_MAX_H,
    REBIRTH_CONTRACT_ROW_MIN_H, REBIRTH_CONTRACT_SIG_CHANGE_MIN,
    REBIRTH_CONTRACT_SIG_PIXEL_DIFF,
    REBIRTH_PRESTIGE_BOX, REBIRTH_PRESTIGE_RED_MIN,
    REBIRTH_SETTLE_CHANGE_MIN, REBIRTH_SETTLE_PIXEL_DIFF,
    REBIRTH_SETTLE_TEXT_BOX, REBIRTH_WQ_BOX, REBIRTH_WQ_OCR_SCALE,
)
from .base import RecognizerBase


class RebirthRecognizer(RecognizerBase):
    def _color_ratio(self, frame, box, mask_fn):
        if frame is None:
            return 0.0
        x1, y1, x2, y2 = self._viewport.xyxy(box, frame.shape[:2])
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return 0.0
        b = patch[:, :, 0].astype(int)
        g = patch[:, :, 1].astype(int)
        r = patch[:, :, 2].astype(int)
        return float(mask_fn(r, g, b).mean())

    def _contract_ratios(self, frame, box):
        """返回 (亮绿, 亮红, 暗红) 像素占比（阈值同旧 AutoFarm Contract 行识别）。"""
        return (
            self._color_ratio(frame, box, lambda r, g, b: (g > 130) & (r < 90) & (b < 110)),
            self._color_ratio(frame, box, lambda r, g, b: (r > 135) & (g < 70) & (b < 70)),
            self._color_ratio(frame, box,
                              lambda r, g, b: (r > 55) & (r < 115) & (g < 45) & (b < 45)),
        )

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

    def rebirth_buy_all_pending(self, frame):
        """Upgrades 页右下角 Buy All 处于橙底待确认（第 1 击已生效）。"""
        if frame is None:
            return False
        return self._color_ratio(
            frame, REBIRTH_BUY_ALL_BOX,
            lambda r, g, b: (r > 180) & (g > 110) & (g < 200) & (b < 100),
        ) >= REBIRTH_BUY_ALL_ORANGE_MIN

    def rebirth_settle_patch(self, frame):
        """Upgrades 升级文字区灰度图（int16），用来比对 Buy All 结算是否还在跳数值。"""
        if frame is None or frame.size == 0:
            return None
        x1, y1, x2, y2 = self._viewport.xyxy(REBIRTH_SETTLE_TEXT_BOX, frame.shape[:2])
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return None
        return cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.int16)

    def rebirth_settle_changed(self, prev_patch, patch):
        """两帧文字区是否有足够像素变化（仍在结算）；拿不到图按变了处理，不误判。"""
        if prev_patch is None or patch is None or prev_patch.shape != patch.shape:
            return True
        changed = float((np.abs(patch - prev_patch) > REBIRTH_SETTLE_PIXEL_DIFF).mean())
        return changed >= REBIRTH_SETTLE_CHANGE_MIN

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

    def rebirth_contract_max_selected(self, frame):
        """Contracts 底栏 Buy Max 是否绿底选中。"""
        green, _red, _dark = self._contract_ratios(frame, REBIRTH_CONTRACT_MULT_BOX)
        return green >= REBIRTH_CONTRACT_MULT_GREEN_MIN

    def _contract_button_state(self, frame, cy):
        """按行中心 cy 检测右侧购买按钮：red 可买 / green Maxed / dark 点数不足 / none。"""
        rel_x, rel_y, w, h = REBIRTH_CONTRACT_BUTTON_BOX_REL
        box = (rel_x, cy + rel_y, rel_x + w, cy + rel_y + h)
        green, red, dark = self._contract_ratios(frame, box)
        if green >= REBIRTH_CONTRACT_BUY_GREEN_MIN:
            return "green"
        if red >= REBIRTH_CONTRACT_BUY_RED_MIN:
            return "red"
        if dark >= REBIRTH_CONTRACT_BUY_DARK_MIN:
            return "dark"
        return "none"

    def rebirth_contract_rows(self, frame):
        """扫描 Contracts 列表当前可见的升级行：返回 [{"y": 行中心基准 y, "state": 按钮态}]（按 y 升序）。"""
        if frame is None or frame.size == 0:
            return []
        x1, y1, x2, y2 = self._viewport.xyxy(REBIRTH_CONTRACT_LIST_BOX, frame.shape[:2])
        strip = frame[y1:y2, x1:x2]
        if strip.size == 0:
            return []
        b = strip[:, :, 0].astype(int)
        g = strip[:, :, 1].astype(int)
        r = strip[:, :, 2].astype(int)
        colored = (
            ((g > 130) & (r < 90) & (b < 110))
            | ((r > 135) & (g < 70) & (b < 70))
            | ((r > 55) & (r < 115) & (g < 45) & (b < 45))
        ).mean(axis=1) >= 0.35
        runs = []
        start = None
        for i, flag in enumerate(colored):
            if flag and start is None:
                start = i
            elif not flag and start is not None:
                runs.append((start, i))
                start = None
        if start is not None:
            runs.append((start, len(colored)))
        ky = frame.shape[0] / 1920.0
        top, bottom = REBIRTH_CONTRACT_LIST_BOX[1], REBIRTH_CONTRACT_LIST_BOX[3]
        rows = []
        for s, e in runs:
            height = (e - s) / ky
            if not (REBIRTH_CONTRACT_ROW_MIN_H <= height <= REBIRTH_CONTRACT_ROW_MAX_H):
                continue
            cy = (y1 + (s + e) / 2.0) / ky
            if cy < top + REBIRTH_CONTRACT_ROW_MARGIN or cy > bottom - REBIRTH_CONTRACT_ROW_MARGIN:
                continue
            rows.append({"y": int(round(cy)), "state": self._contract_button_state(frame, cy)})
        rows.sort(key=lambda row: row["y"])
        return rows

    def rebirth_contract_row_state(self, frame, cy):
        """取行中心 cy 附近（±60 基准像素）购买按钮的当前状态；没有按钮返回 none。"""
        best = None
        for row in self.rebirth_contract_rows(frame):
            dist = abs(row["y"] - cy)
            if dist <= 60 and (best is None or dist < best[0]):
                best = (dist, row["state"])
        return best[1] if best is not None else "none"

    def rebirth_contract_row_sig(self, frame, cy):
        """行右侧（等级框 + 购买按钮）的灰度缩略签名（int16）；同 y 换行或价格/等级变化会变。"""
        if frame is None or frame.size == 0:
            return None
        parts = []
        for rel in (REBIRTH_CONTRACT_LEVEL_BOX_REL, REBIRTH_CONTRACT_BUTTON_BOX_REL):
            rel_x, rel_y, w, h = rel
            box = (rel_x, cy + rel_y, rel_x + w, cy + rel_y + h)
            x1, y1, x2, y2 = self._viewport.xyxy(box, frame.shape[:2])
            patch = frame[y1:y2, x1:x2]
            if patch.size == 0:
                return None
            gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
            parts.append(cv2.resize(gray, (64, 32), interpolation=cv2.INTER_AREA))
        return np.hstack(parts).astype(np.int16)

    def rebirth_contract_sig_changed(self, prev_sig, sig):
        """两帧行签名是否变化（拿不到签名按变了处理，不误判卡住）。"""
        if prev_sig is None or sig is None or prev_sig.shape != sig.shape:
            return True
        diff = np.abs(sig - prev_sig) > REBIRTH_CONTRACT_SIG_PIXEL_DIFF
        return float(diff.mean()) >= REBIRTH_CONTRACT_SIG_CHANGE_MIN
