# -*- coding: utf-8 -*-
"""Obelisk 脚本流程：通用序列流程 + 动态冷却时间戳 + 完成回主界面确认。"""
from __future__ import annotations

import time

from ...vision import OB_FALLBACK_COOLDOWN


class ObeliskScriptMixin:
    """Obelisk 脚本流程：通用序列流程 + 动态冷却时间戳 + 完成回主界面确认。"""

    def _mark_obelisk_ran(self, name):
        if name != "Obelisk":
            return
        dur = getattr(self, "_obelisk_dyn_fight", None)
        if dur is None:
            cd = OB_FALLBACK_COOLDOWN
        else:
            # 冷却 = Fight Duration × 0.51 向上取整（整数算式避开浮点误差）
            cd = (int(dur) * 51 + 99) // 100
        self._obelisk_ready_at = time.monotonic() + cd
        self._state_update(obelisk_ready_at=self._obelisk_ready_at)

    def _obelisk_confirm_main(self):
        """流程结束后确认真的回到主界面；不在就退回，退回也失败返回 False。"""
        hit, frame = self._poll_frame(
            lambda f: self._recognizer.page_state_of(f) == "main", 0.7)
        if hit:
            return True
        state = self._recognizer.page_state_of(frame) if frame is not None else "未知"
        self._log("Obelisk 完成后未回到主界面（当前 %s），尝试退回" % state)
        if self._back_to_main(quiet=False):
            self._log("Obelisk 完成后已退回主界面")
            return True
        _hit, last = self._poll_frame(
            lambda f: self._recognizer.page_state_of(f) == "main", 0.3)
        state = self._recognizer.page_state_of(last) if last is not None else "未知"
        self._step_fail = "完成后未回到主界面（当前 %s）" % state
        return False