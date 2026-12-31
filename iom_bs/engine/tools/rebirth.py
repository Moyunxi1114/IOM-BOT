# -*- coding: utf-8 -*-
"""重生 小工具：挂机空档空闲时循环「Buy All → Contracts → 查 World Quest → 世界4 就重生」。

进入空档先回主界面校对 5 套无人机并打开楼层 Auto，之后每 60 秒跑一轮：
Upgrades 点两轮 Buy All（每轮两次确认，共 4 击）→ 进 Contracts 停一下再回
主界面 → OCR 主界面 World Quest 文字，出现（= 已到世界4）就 底部菜单 →
Prestige 点两次 → 回主界面。暂停/让出期间倒计时冻结；出错自动关开关。
"""
from __future__ import annotations

import time

from ...config import TOOL_REBIRTH
from ...game_json import DRONE_SUIT_NAMES
from ...vision import (
    REBIRTH_AUTO_POS, REBIRTH_BUY_ALL_POS, REBIRTH_BUY_ALL_TAPS,
    REBIRTH_CONTRACT_HOLD, REBIRTH_CONTRACTS_POS, REBIRTH_INTERVAL,
    REBIRTH_MENU_POS, REBIRTH_MIN_ROUND_REMAIN, REBIRTH_PAGE_TIMEOUT,
    REBIRTH_PRESTIGE_ENTRY_POS, REBIRTH_PRESTIGE_POS, REBIRTH_PRESTIGE_TAPS,
    REBIRTH_TAP_GAP, REBIRTH_UPGRADES_POS,
)

# 无人机 5 套：Bomb Bear / Chain Bomber / Elixir / Void / Angler（下标见 game_json.DRONE_SUITS）
REBIRTH_DRONE_SUITS = tuple(DRONE_SUIT_NAMES[i] for i in (0, 1, 6, 7, 8))


class RebirthToolMixin:
    """重生：空档里每 60 秒攒升级 / 卡 contract，到世界4 就 Prestige 重生，循环到手动关。"""

    # ---------- 配置与待跑判定

    def _rebirth_pending(self):
        """开关打开且本次挂机还没出错停用过，空档里可以跑这个工具。"""
        with self._lock:
            tool = (self._cfg.get("tools") or {}).get(TOOL_REBIRTH) or {}
            return bool(tool.get("enabled", False)) and TOOL_REBIRTH not in self._tools_done

    def _rebirth_enabled(self):
        with self._lock:
            tool = (self._cfg.get("tools") or {}).get(TOOL_REBIRTH) or {}
            return bool(tool.get("enabled", False))

    # ---------- 空档入口

    def _run_rebirth_gap_tool(self, deadline, pause_base, yield_fn=None):
        """空档空闲时跑 重生；非停止状态下结束都先退回主界面，返回结束原因。"""
        self._rebirth_gap_ran = True
        reason = self._rebirth_gap_loop(deadline, pause_base, yield_fn)
        if not self._stop_flag.is_set() and not self._round_invalid:
            self._back_to_main(quiet=True)
        return reason

    def _rebirth_gap_loop(self, deadline, pause_base, yield_fn=None):
        """进空档校对一次无人机 + Auto，然后循环跑轮次（60 秒倒计时暂停/让出冻结）。"""
        reason = self._rebirth_gap_entry()
        if reason:
            return reason
        while True:
            reason = self._rebirth_wait_next(deadline, pause_base, yield_fn)
            if reason != "due":
                return reason
            reason = self._rebirth_round(self._rebirth_gap_rounds + 1)
            if reason:
                return reason
            self._rebirth_gap_rounds += 1
            self._rebirth_remain = REBIRTH_INTERVAL

    def _rebirth_gap_entry(self):
        """空档进入工具时校对一次：回主界面 → 5 套无人机（一致跳过）→ 楼层 Auto 开。"""
        if not self._back_to_main(quiet=True):
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail("进入空档工具前没能退回主界面")
        if not self._switch_drone_suits(list(REBIRTH_DRONE_SUITS), label="重生"):
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail("无人机 5 套校对/切换失败")
        if not self._back_to_main(quiet=True):
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail("无人机校对后没能退回主界面")
        return self._rebirth_ensure_auto()

    def _rebirth_ensure_auto(self):
        """主界面确认 / 打开楼层 Auto（亮绿即已开，暗色点一次并轮询复检）。"""
        frame = self._grab_checked(0.3)
        if frame is None:
            return self._rebirth_fail("截不到主界面画面，无法确认楼层 Auto")
        if self._recognizer.rebirth_auto_enabled(frame):
            self._log("重生 楼层 Auto 已是开启状态")
            return ""
        reason = self._rebirth_tap(REBIRTH_AUTO_POS)
        if reason:
            return reason
        hit, frame = self._poll_frame(
            self._recognizer.rebirth_auto_enabled, REBIRTH_PAGE_TIMEOUT)
        if not hit:
            return self._rebirth_fail("点击楼层 Auto 后按钮未变绿", frame)
        self._log("重生 已打开楼层 Auto")
        return ""

    def _rebirth_wait_next(self, deadline, pause_base, yield_fn):
        """等下一轮（剩余秒数在暂停/让出期间冻结）；返回到点 due 或让出原因。"""
        start = time.monotonic()
        start_paused = self._paused_total_seconds()
        base_remain = max(0.0, self._rebirth_remain)
        while True:
            self._wait_resume()
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            if not self._rebirth_enabled():
                self._rebirth_remain = 0.0
                self._log("重生 已停用，退出让出（本段空档已重生 %d 次）"
                          % self._rebirth_gap_prestiges)
                return "disabled"
            elapsed = (time.monotonic() - start
                       - (self._paused_total_seconds() - start_paused))
            left = base_remain - max(0.0, elapsed)
            if left <= 0:
                self._rebirth_remain = 0.0
                return "due"
            if self._gap_remaining(deadline, pause_base) < REBIRTH_MIN_ROUND_REMAIN:
                self._rebirth_remain = left
                self._log("重生 空档剩余不足 %.0f 秒，下段空档继续（本段空档已重生 %d 次）"
                          % (REBIRTH_MIN_ROUND_REMAIN, self._rebirth_gap_prestiges))
                return "yield"
            if yield_fn is not None and yield_fn():
                self._rebirth_remain = left
                self._log("重生 有间隔脚本到期，先让出（本段空档已重生 %d 次）"
                          % self._rebirth_gap_prestiges)
                return "yield"
            if not self._sleep(min(0.5, left)):
                return "aborted"

    # ---------- 单轮动作

    def _rebirth_round(self, index):
        """一轮：Upgrades Buy All 两轮 → Contracts 进出 → 主界面查 World Quest（有就重生）。"""
        reason = self._rebirth_enter(REBIRTH_UPGRADES_POS,
                                     self._recognizer.rebirth_buy_all_ready,
                                     "Upgrades")
        if reason:
            return reason
        for tap_no in range(REBIRTH_BUY_ALL_TAPS):
            reason = self._rebirth_tap(REBIRTH_BUY_ALL_POS)
            if reason:
                return reason
            if tap_no < REBIRTH_BUY_ALL_TAPS - 1 and not self._sleep(REBIRTH_TAP_GAP):
                return "aborted"
        if not self._back_to_main(quiet=True):
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail("Upgrades 点完 Buy All 后没能退回主界面")
        reason = self._rebirth_enter(REBIRTH_CONTRACTS_POS, self._rebirth_page_other,
                                     "Contracts")
        if reason:
            return reason
        if not self._sleep(REBIRTH_CONTRACT_HOLD):
            return "aborted"
        if not self._back_to_main(quiet=True):
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail("Contracts 返回后没能退回主界面")
        frame = self._grab_checked(0.3)
        if frame is None:
            return self._rebirth_fail("截不到主界面画面，无法检测 World Quest")
        if not self._recognizer.rebirth_world_quest_visible(frame):
            self._log("重生 第 %d 轮：Upgrades Buy All 两轮、Contracts 进出完成，"
                      "主界面未见 World Quest" % index)
            return ""
        self._log("重生 第 %d 轮：主界面出现 World Quest（已到世界4），执行重生" % index)
        return self._rebirth_do_prestige()

    def _rebirth_do_prestige(self):
        """主界面 → 底部菜单 → Prestige → 点两次 Prestige 按钮 → 回主界面。"""
        reason = self._rebirth_enter(REBIRTH_MENU_POS, self._rebirth_page_other,
                                     "底部菜单")
        if reason:
            return reason
        reason = self._rebirth_enter(REBIRTH_PRESTIGE_ENTRY_POS,
                                     self._recognizer.rebirth_prestige_ready,
                                     "Prestige")
        if reason:
            return reason
        for tap_no in range(REBIRTH_PRESTIGE_TAPS):
            reason = self._rebirth_tap(REBIRTH_PRESTIGE_POS)
            if reason:
                return reason
            if tap_no < REBIRTH_PRESTIGE_TAPS - 1 and not self._sleep(REBIRTH_TAP_GAP):
                return "aborted"
        self._rebirth_gap_prestiges += 1
        self._log("重生 已执行重生（本段空档累计 %d 次）" % self._rebirth_gap_prestiges)
        if not self._back_to_main(quiet=True):
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail("重生后没能退回主界面")
        return ""

    # ---------- 单步动作

    def _rebirth_tap(self, pos):
        """点固定坐标；成功返回空串，否则返回结束原因 aborted / error。"""
        if self._tap_pos(pos):
            return ""
        if self._stop_flag.is_set() or self._round_invalid:
            return "aborted"
        return self._rebirth_fail("点击 %s 下发失败" % (pos,))

    def _rebirth_page_other(self, frame):
        """离开主界面（底部出现返回 X，页面状态判 other）算入口已生效。"""
        return self._page_state_of(frame) == "other"

    def _rebirth_enter(self, pos, check, label):
        """主界面点入口 → 轮询 check(frame) 确认目标页就绪；返回空串 / aborted / error。"""
        reason = self._rebirth_tap(pos)
        if reason:
            return reason
        hit, frame = self._poll_frame(check, REBIRTH_PAGE_TIMEOUT)
        if not hit:
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail("点击 %s 入口后没进入 %s 页" % (pos, label), frame)
        return ""

    def _rebirth_fail(self, detail, frame=None):
        """出错收尾：强制存截图 + 写日志 + 自动关开关；返回 error。"""
        shot = None
        if frame is not None and getattr(frame, "size", 0):
            shot = self._recognizer.save_shot(frame, "rebirth fail", force=True)
        self._log("重生 %s%s，开关已自动关闭"
                  % (detail, (" ｜ 截图：%s" % shot) if shot else ""))
        self._notify_tool_off(TOOL_REBIRTH)
        return "error"
