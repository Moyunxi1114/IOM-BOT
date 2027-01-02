# -*- coding: utf-8 -*-
"""relics刷新 小工具：挂机空档空闲时打开 Relics 重抽并开箱，直到 Your Average 达标。

流程全部固定坐标点击，识别点：Summary 页 OCR 读 1/N（读不出时点识别区关掉 Summary / 挡屏弹层，
再点一次 Summary 重开重读，仍读不出才判失败）、重置后 Open All 亮起判定可点、
点击后右侧词条数值区出现变化判定开箱已启动（没生效补点，最多 3 次）、
Open All 变暗判定开箱结束。关闭开关只在轮次边界退出：正在进行的开箱会等变暗完成再退回主界面。
达标或出错后通知控制器关闭开关并写回配置。
"""
from __future__ import annotations

import time

from ... import diag
from ...config import RELICS_AVG_DEFAULT, TOOL_RELICS
from ...vision import (
    RELICS_AVG_TAP_POS, RELICS_BUY_200_POS, RELICS_ENTRY_POS, RELICS_MENU_POS,
    RELICS_MIN_ROUND_REMAIN, RELICS_OPENALL_FEEDBACK_TIMEOUT, RELICS_OPENALL_POLL,
    RELICS_OPENALL_READY_TIMEOUT, RELICS_OPENALL_TAP_ATTEMPTS, RELICS_OPENALL_TIMEOUT,
    RELICS_OPEN_ALL_POS, RELICS_READ_REOPEN_TRIES, RELICS_READ_RETRY_WAIT, RELICS_READ_TRIES,
    RELICS_REROLL_POS, RELICS_SUMMARY_CLOSE_POS, RELICS_SUMMARY_POS,
)


class RelicsToolMixin:
    """relics刷新：空档里重抽 Relics 宝箱直到 Divine 档 Your Average ≥ 1/分母。"""

    # ---------- 配置与待跑判定

    def _relics_cfg(self):
        """返回 (开关是否启用, 达标分母 N)。"""
        with self._lock:
            tool = dict((self._cfg.get("tools") or {}).get(TOOL_RELICS) or {})
        enabled = bool(tool.get("enabled", False))
        try:
            denominator = int(tool.get("average_denominator", RELICS_AVG_DEFAULT))
        except (TypeError, ValueError):
            denominator = RELICS_AVG_DEFAULT
        return enabled, denominator

    def _relics_pending(self):
        """开关打开且本次挂机还没达标/出错停用过，空档里可以跑这个工具。"""
        with self._lock:
            tool = (self._cfg.get("tools") or {}).get(TOOL_RELICS) or {}
            return bool(tool.get("enabled", False)) and TOOL_RELICS not in self._tools_done

    def _mark_tool_done(self, tool_id=TOOL_RELICS):
        with self._lock:
            self._tools_done.add(tool_id)

    def _notify_tool_off(self, tool_id=TOOL_RELICS):
        """达标/出错：标记本次挂机不再跑，并通知控制器把开关关掉写回配置。"""
        self._mark_tool_done(tool_id)
        cb = self._callbacks.on_tool_off
        if cb is not None:
            try:
                cb(tool_id)
            except Exception:
                pass

    # ---------- 空档入口

    def _run_relics_gap_tool(self, deadline, pause_base, yield_fn=None):
        """空档空闲时跑 relics刷新，直到达标 / 停用 / 到点 / yield_fn 到期让出。

        非停止状态下结束都先退回主界面，交回间隔调度继续；返回结束原因。
        """
        reason = self._relics_refresh_loop(deadline, pause_base, yield_fn)
        diag.trace_event("result", stage="relics_gap", ok=(reason == "done"),
                         reason=reason)
        labels = {"done": "达标", "disabled": "已停用",
                  "error": "失败", "yield": "进行中"}
        if reason in labels:
            self._note_gap("relics", labels[reason])
        if not self._stop_flag.is_set() and not self._round_invalid:
            self._back_to_main(quiet=True)
        return reason

    def _relics_refresh_loop(self, deadline, pause_base, yield_fn=None):
        """进 Relics → 读 Summary → 未达标 Reroll/200 钻双连点/Open All 等变暗 → 再读。"""
        if not self._back_to_main(quiet=True):
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._relics_fail("进 Relics 前没能退回主界面")
        for pos in (RELICS_MENU_POS, RELICS_ENTRY_POS):
            reason = self._relics_tap(pos)
            if reason:
                return reason
        _, denominator = self._relics_cfg()
        diag.trace_event("step", stage="relics_open", denominator=denominator)
        self._log("relics刷新 已打开 Relics，目标 Your Average ≥ 1/%d" % denominator)
        rerolls = 0
        while True:
            self._wait_resume()
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            enabled, denominator = self._relics_cfg()
            if not enabled:
                self._log("relics刷新 已停用，退出让出（已刷新 %d 次）" % rerolls)
                return "disabled"
            # 1) 打开 Summary 读 Your Average；读不出时点识别区关掉 Summary / 挡屏弹层，再点一次 Summary 重开重读
            for reopen in range(RELICS_READ_REOPEN_TRIES + 1):
                reason = self._relics_tap(RELICS_SUMMARY_POS)
                if reason:
                    return reason
                value, frame, text = self._relics_read_average()
                if value is not None:
                    break
                if reopen < RELICS_READ_REOPEN_TRIES:
                    self._log("relics刷新 没认出 Your Average（最后读到「%s」），点识别区关掉弹层后重开 Summary 重读"
                              % ((text or "").strip() or "空"))
                    reason = self._relics_tap(RELICS_AVG_TAP_POS)
                    if reason:
                        return reason
            if value is None:
                diag.trace_event("read", stage="relics_average", ok=False,
                                 text=(text or "")[:60], denominator=denominator,
                                 rerolls=rerolls)
                return self._relics_fail(
                    "读取 Your Average 失败（连续 %d 次没认出 1/N，最后读到「%s」）"
                    % (RELICS_READ_TRIES, (text or "").strip() or "空"), frame)
            diag.trace_event("read", stage="relics_average", ok=True,
                             value=round(float(value), 3),
                             denominator=denominator, rerolls=rerolls)
            # 2) 关掉 Summary 回到 Relics 页
            reason = self._relics_tap(RELICS_SUMMARY_CLOSE_POS)
            if reason:
                return reason
            if value <= denominator:
                diag.trace_event("result", stage="relics", ok=True,
                                 action="done", value=round(float(value), 3),
                                 denominator=denominator, rerolls=rerolls)
                self._log("relics刷新 已达标：Your Average 1/%s ≥ 1/%d，开关已自动关闭"
                          % (value, denominator))
                self._notify_tool_off()
                return "done"
            self._log("relics刷新 当前 Your Average 1/%s（目标 ≥ 1/%d，已刷新 %d 次）"
                      % (value, denominator, rerolls))
            # 3) 一轮结束：让出条件只在轮次边界检查（当前画面已在 Relics 页）
            if not enabled:
                self._log("relics刷新 已停用，退出让出（已刷新 %d 次 · 当前 1/%s）"
                          % (rerolls, value))
                return "disabled"
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            if self._gap_remaining(deadline, pause_base) < RELICS_MIN_ROUND_REMAIN:
                self._log("relics刷新 空档剩余不足 %.0f 秒，下段空档继续（已刷新 %d 次 · 当前 1/%s）"
                          % (RELICS_MIN_ROUND_REMAIN, rerolls, value))
                return "yield"
            if yield_fn is not None and yield_fn():
                self._log("relics刷新 有间隔脚本到期，先让出（已刷新 %d 次 · 当前 1/%s）"
                          % (rerolls, value))
                return "yield"
            # 4) 未达标：Reroll → 200 钻双连点 → Open All → 等按钮变暗
            step = self._relics_reroll_once(rerolls + 1)
            if step != "ok":
                return step
            rerolls += 1

    # ---------- 单步动作

    def _tap_pos(self, pos):
        """固定坐标点一下（device.click 内部先等暂停恢复）；停住/失败返回 False。"""
        x, y = self._scale_point(pos)
        return self._click(x, y)

    def _relics_tap(self, pos):
        """点固定坐标；成功返回空串，否则返回结束原因 aborted / error。"""
        if self._tap_pos(pos):
            return ""
        if self._stop_flag.is_set() or self._round_invalid:
            return "aborted"
        return self._relics_fail("点击 %s 下发失败" % (pos,))

    def _relics_read_average(self):
        """刚点完 Summary：截图 + OCR 读 1/N，读不出重截重读至多 RELICS_READ_TRIES 次。"""
        frame = None
        text = ""
        for attempt in range(1, RELICS_READ_TRIES + 1):
            self._wait_resume()
            if self._stop_flag.is_set() or self._round_invalid:
                return None, frame, text
            frame = self._grab_checked(0.2)
            if frame is not None:
                text, value = self._recognizer.read_relics_average(frame)
                if value is not None:
                    return value, frame, text
            if attempt < RELICS_READ_TRIES and not self._sleep(RELICS_READ_RETRY_WAIT):
                return None, frame, text
        return None, frame, text

    def _relics_reroll_once(self, index):
        """Reroll → 200 钻双连点 → 等 Open All 亮起 → 点击确认开箱启动（没生效补点）→ 等变暗。"""
        diag.trace_event("step", stage="relics_reroll", index=index)
        reason = self._relics_tap(RELICS_REROLL_POS)
        if reason:
            return reason
        if not self._tap_pair(RELICS_BUY_200_POS):
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            diag.trace_event("result", stage="relics_reroll", ok=False,
                             index=index, reason="buy200_tap_failed")
            return self._relics_fail("200 钻确认按钮 %s 双连点下发失败" % (RELICS_BUY_200_POS,))
        hit, baseline = self._poll_frame(
            self._recognizer.relics_openall_ready, RELICS_OPENALL_READY_TIMEOUT)
        if not hit:
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            fid = diag.trace_frame(baseline, "Open All 未亮起")
            diag.trace_event("page", stage="relics_openall_ready", ok=False,
                             index=index, timeout=RELICS_OPENALL_READY_TIMEOUT,
                             frame=fid)
            return self._relics_fail(
                "第 %d 次 reroll 重置后 %.1f 秒内 Open All 未亮起"
                % (index, RELICS_OPENALL_READY_TIMEOUT), baseline)
        diag.trace_event("page", stage="relics_openall_ready", ok=True,
                         index=index)
        started = time.monotonic()
        pause_base = self._paused_total_seconds()
        reason = self._relics_openall_until_started(index, baseline)
        if reason:
            return reason
        return self._relics_openall_wait_done(index, started, pause_base)

    def _relics_openall_until_started(self, index, baseline):
        """点 Open All 并确认右侧词条数值区有变化；没变化按被吞补点，多次仍无变化判失败。"""
        frame = baseline
        diag.trace_event("step", stage="relics_openall", index=index,
                         attempts=RELICS_OPENALL_TAP_ATTEMPTS)
        diag.trace_frame(baseline, "Open All 前列表基线")
        for attempt in range(1, RELICS_OPENALL_TAP_ATTEMPTS + 1):
            reason = self._relics_tap(RELICS_OPEN_ALL_POS)
            if reason:
                return reason
            tap_at = time.monotonic()
            tap_pause = self._paused_total_seconds()
            while True:
                self._wait_resume()
                if self._stop_flag.is_set() or self._round_invalid:
                    return "aborted"
                frame = self._grab_checked(0.2)
                if frame is not None and (
                        self._recognizer.relics_openall_done(frame)
                        or self._recognizer.relics_list_changed(baseline, frame)):
                    diag.trace_event("decision", stage="relics_openall", ok=True,
                                     index=index, attempts=attempt,
                                     reason="list_changed_or_done")
                    if attempt > 1:
                        self._log("relics刷新 第 %d 次 reroll Open All 第 %d 次点击后生效"
                                  % (index, attempt))
                    return ""
                waited = (time.monotonic() - tap_at
                          - (self._paused_total_seconds() - tap_pause))
                if waited >= RELICS_OPENALL_FEEDBACK_TIMEOUT:
                    break
                if not self._sleep(0.15):
                    return "aborted"
        fid = diag.trace_frame(frame, "Open All 多次点击无变化")
        diag.trace_event("result", stage="relics_openall", ok=False,
                         index=index, reason="no_list_change",
                         attempts=RELICS_OPENALL_TAP_ATTEMPTS, frame=fid)
        return self._relics_fail(
            "第 %d 次 reroll 点 Open All %d 次列表均无变化"
            % (index, RELICS_OPENALL_TAP_ATTEMPTS), frame)

    def _relics_openall_wait_done(self, index, started, pause_base):
        """轮询 Open All 变暗直到开箱完成；开箱中关闭开关只记提示并等本次开箱完成，stop/作废/超时按原口径结束。"""
        disabled_noted = False
        while True:
            self._wait_resume()
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            frame = self._grab_checked(0.2)
            if frame is not None and self._recognizer.relics_openall_done(frame):
                elapsed = (time.monotonic() - started
                           - (self._paused_total_seconds() - pause_base))
                diag.trace_event("result", stage="relics_openall", ok=True,
                                 index=index,
                                 elapsed=round(max(0.0, elapsed), 1))
                self._log("relics刷新 第 %d 次 reroll 开箱完成（%.1f 秒）"
                          % (index, max(0.0, elapsed)))
                return "ok"
            if not self._relics_cfg()[0] and not disabled_noted:
                diag.trace_event("decision", stage="relics_openall",
                                 action="wait_current_open", index=index,
                                 reason="disabled_during_open")
                self._log("relics刷新 第 %d 次 reroll 开箱中已停用，等开箱完成后退出" % index)
                disabled_noted = True
            elapsed = (time.monotonic() - started
                       - (self._paused_total_seconds() - pause_base))
            if elapsed >= RELICS_OPENALL_TIMEOUT:
                fid = diag.trace_frame(frame, "Open All 开箱超时")
                diag.trace_event("result", stage="relics_openall", ok=False,
                                 index=index, reason="timeout",
                                 elapsed=round(elapsed, 1),
                                 timeout=RELICS_OPENALL_TIMEOUT, frame=fid)
                return self._relics_fail(
                    "第 %d 次 reroll 开箱超时（%.0f 秒 Open All 仍没变暗）"
                    % (index, RELICS_OPENALL_TIMEOUT), frame)
            if not self._sleep(RELICS_OPENALL_POLL):
                return "aborted"

    def _relics_fail(self, detail, frame=None):
        """出错收尾：强制存截图 + 写日志 + 自动关开关；返回 error。"""
        diag.trace_event("result", stage="relics", ok=False,
                         reason=str(detail)[:160])
        shot = None
        if frame is not None and getattr(frame, "size", 0):
            shot = self._recognizer.save_shot(frame, "relics fail", force=True)
        self._log("relics刷新 %s%s，开关已自动关闭"
                  % (detail, (" ｜ 截图：%s" % shot) if shot else ""))
        self._notify_tool_off()
        return "error"