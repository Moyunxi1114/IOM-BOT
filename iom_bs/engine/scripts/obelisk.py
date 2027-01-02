# -*- coding: utf-8 -*-
"""Obelisk 脚本流程：通用序列流程 + 动态冷却时间戳 + 完成回主界面确认 + 本场战果统计。"""
from __future__ import annotations

import math
import time

from ... import diag
from ...vision import OB_FALLBACK_COOLDOWN, OB_RESULT_WAIT_TIMEOUT


def obelisk_runs_remaining(damage, remaining):
    """按本场伤害估算还需打几次才打空剩余血量；数据无效返回 None。"""
    try:
        d = float(damage)
        h = float(remaining)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(d) or not math.isfinite(h) or d <= 0 or h < 0:
        return None
    if h <= 0:
        return 0
    return int(math.ceil(h / d))


class ObeliskScriptMixin:
    """Obelisk 脚本流程：通用序列流程 + 动态冷却时间戳 + 完成回主界面确认 + 本场战果统计。"""

    def _report_obelisk_result(self, name, index):
        """长按结束后读战斗页本场伤害与剩余血量，写日志估算还需几次；读不到只记日志不拦流程。"""
        _hit, frame = self._poll_frame(
            lambda f: self._recognizer.obelisk_time_left_zero(f),
            OB_RESULT_WAIT_TIMEOUT)
        if frame is None:
            diag.trace_event("read", stage="obelisk_result", ok=False,
                             index=index, reason="no_end_frame")
            self._log("%s 第 %d 步：取不到战斗结束画面，未统计本场伤害与剩余血量"
                      % (name, index))
            return
        damage, damage_text = self._recognizer.obelisk_damage_dealt(frame)
        remain, percent, remain_text = self._recognizer.obelisk_health(frame)
        if damage is None or remain is None:
            missing = "本场伤害" if damage is None else "剩余血量"
            diag.trace_event("read", stage="obelisk_result", ok=False,
                             index=index, missing=missing,
                             damage=damage_text or "", health=remain_text or "")
            self._log("%s 第 %d 步：未识别到%s，不估算还需几次（Damage Dealt 原文 %s；"
                      "Obelisk Health 原文 %s）"
                      % (name, index, missing, damage_text or "空",
                         remain_text or "空"))
            return
        runs = obelisk_runs_remaining(damage, remain)
        if runs is None:
            diag.trace_event("read", stage="obelisk_result", ok=False,
                             index=index, reason="damage_zero",
                             damage=damage_text)
            self._log("%s 第 %d 步：本场伤害 %s，伤害为 0，无法估算还需几次"
                      % (name, index, damage_text))
            return
        diag.trace_event("read", stage="obelisk_result", ok=True,
                         index=index, damage=damage_text, health=remain_text,
                         percent=percent, runs=runs)
        pct = ("（%d%%）" % percent) if percent is not None else ""
        if runs <= 0:
            self._log("%s 第 %d 步：本场伤害 %s，剩余血量 %s%s，方尖碑已清空"
                      % (name, index, damage_text, remain_text, pct))
            return
        self._log("%s 第 %d 步：本场伤害 %s，剩余血量 %s%s，预计还需约 %d 次"
                  % (name, index, damage_text, remain_text, pct, runs))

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
        diag.trace_event("read", stage="obelisk_cooldown", ok=True,
                         fight_duration=dur, cooldown_sec=cd)
        self._state_update(obelisk_ready_at=self._obelisk_ready_at)

    def _obelisk_confirm_main(self):
        """流程结束后确认真的回到主界面；不在就退回，退回也失败返回 False。"""
        hit, frame = self._poll_frame(
            lambda f: self._recognizer.page_state_of(f) == "main", 0.7)
        if hit:
            diag.trace_event("page", stage="obelisk_confirm_main", ok=True)
            return True
        state = self._recognizer.page_state_of(frame) if frame is not None else "未知"
        self._log("Obelisk 完成后未回到主界面（当前 %s），尝试退回" % state)
        if self._back_to_main(quiet=False):
            diag.trace_event("page", stage="obelisk_confirm_main", ok=True,
                             recovered=True, first_state=state)
            self._log("Obelisk 完成后已退回主界面")
            return True
        _hit, last = self._poll_frame(
            lambda f: self._recognizer.page_state_of(f) == "main", 0.3)
        state = self._recognizer.page_state_of(last) if last is not None else "未知"
        diag.trace_event("page", stage="obelisk_confirm_main", ok=False,
                         page_state=state)
        self._step_fail = "完成后未回到主界面（当前 %s）" % state
        return False