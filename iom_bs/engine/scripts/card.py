# -*- coding: utf-8 -*-
"""Card 脚本流程：清理左侧提示框，把识别到的 10/10 卡牌交给卡牌图鉴核对。"""
from __future__ import annotations

import time

from ... import diag
from ...card_combine import category_layout
from ...vision import (
    CARD_COMBINE_COL_STEP, CARD_COMBINE_GRID_X,
    CARD_COMBINE_SCROLL_CENTER_Y, CARD_COMBINE_SCROLL_DURATION,
    CARD_COMBINE_SCROLL_GAIN, CARD_COMBINE_SCROLL_MAX_STEP,
    CARD_COMBINE_SCROLL_MIN_STEP, CARD_COMBINE_SCROLL_X,
    CARD_COMBINE_SLOT_W,
)


class CardScriptMixin:
    """Card 脚本流程：清理提示框；识别到 10/10 时请求卡牌图鉴核对。"""

    def _run_card_action(self, name, item, last_run, done):
        # Card 子脚本：正常清提示框并记命中；识别到 10/10 时交给卡牌图鉴核对
        last_run[name] = time.monotonic()
        diag.trace_event("step", stage="card_clear")
        events = []
        cleared = self._recognizer.clear_card_popups(on_10of10=events.append)
        diag.trace_event("read", stage="card_clear", ok=True, cleared=cleared)
        self._record_hits(name, cleared)
        queued = bool(events and not self._stop_flag.is_set())
        if events:
            diag.trace_event("decision", stage="card_10of10",
                             count=len(events), queued=queued,
                             events=[dict(e) for e in events[:5]])
        if queued:
            self.request_compendium_after_card_10of10(events, name)
        diag.trace_event("result", stage="card", ok=True, cleared=cleared,
                         queued=queued)
        return self._finish_action(name, done)

    # ---------- 基础点击 / 拖动（卡牌图鉴核对也复用）

    def _card_click(self, pos):
        """点固定坐标不等待；失败返回 False。"""
        x, y = self._scale_point(pos)
        return self._click(x, y)

    def _card_drag(self, start, end):
        try:
            self._device.drag(self._scale_point(start), self._scale_point(end),
                              CARD_COMBINE_SCROLL_DURATION)
        except Exception as exc:
            self._log("Cards 网格拖动失败：%s" % exc)
            return False
        return True

    def _card_scroll(self, delta):
        """delta>0 内容上移看后面分类；delta<0 内容下移回看前面分类。"""
        if self._stop_flag.is_set():
            return False
        step = min(CARD_COMBINE_SCROLL_MAX_STEP, max(
            CARD_COMBINE_SCROLL_MIN_STEP, abs(int(delta))))
        sign = 1 if delta > 0 else -1
        cy = CARD_COMBINE_SCROLL_CENTER_Y
        x = CARD_COMBINE_SCROLL_X
        if sign > 0:
            start = (x, cy + step / 2.0)
            end = (x, cy - step / 2.0)
        else:
            start = (x, cy - step / 2.0)
            end = (x, cy + step / 2.0)
        if not self._card_drag(start, end):
            return False
        return self._wait_scroll_settle(0.9)

    def _card_scroll_offset(self, frame):
        """用当前帧可见分类标题条和目录布局推当前滚动偏移。"""
        bars = self._recognizer.card_category_bars(frame)
        if not bars:
            return None
        layout = {b["name"]: b for b in category_layout()}
        offsets = []
        for category, y_top in bars:
            block = layout.get(category)
            if block is not None:
                offsets.append(float(block["top"]) - float(y_top))
        if not offsets:
            return None
        if len(offsets) == 1:
            return offsets[0]
        # 多标题条同时可见时取互相一致的那个偏移，避免个别 OCR 误读带偏滚动
        best = offsets[0]
        best_count = 0
        for cand in offsets:
            count = sum(1 for x in offsets if abs(x - cand) <= 8.0)
            if count > best_count:
                best, best_count = cand, count
        return best

    def _card_slot_center_x(self, col):
        return (CARD_COMBINE_GRID_X[0] + CARD_COMBINE_SLOT_W // 2
                + CARD_COMBINE_COL_STEP * col)

    def _card_scroll_step_for(self, diff):
        """把目标像素差折算成手指拖动距离（delta>0 看后面分类）。"""
        raw = int(round(abs(diff) / CARD_COMBINE_SCROLL_GAIN))
        step = min(CARD_COMBINE_SCROLL_MAX_STEP, max(
            CARD_COMBINE_SCROLL_MIN_STEP, raw))
        return step if diff > 0 else -step
