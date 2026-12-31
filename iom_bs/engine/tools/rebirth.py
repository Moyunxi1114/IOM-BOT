# -*- coding: utf-8 -*-
"""重生 小工具：挂机空档空闲时循环「Buy All → Contracts → 查 World Quest → 世界4 就重生」。

进入空档先回主界面校对 5 套无人机、打开楼层 Auto、确认自动炸弹为转换炸弹，之后每 60 秒跑一轮：
Upgrades 每轮一次 adb 批量双连点 Buy All（未回红/橙态才补单点，随后等结算文字区相对基线有变化并稳定）→
进 Contracts 保证 Buy Max 后不滚动点当前屏亮红可买项（点后变暗即停本轮）→
回主界面 → OCR 主界面 World Quest 文字，出现（= 已到世界4）就 底部菜单 →
Prestige 双连点一次下发 → 回主界面。暂停/让出期间倒计时冻结；出错自动关开关。
"""
from __future__ import annotations

import time

from ...config import TOOL_REBIRTH
from ...game_json import DRONE_SUIT_NAMES
from ...vision import (
    REBIRTH_AUTO_POS, REBIRTH_BUY_ALL_FEEDBACK_TIMEOUT, REBIRTH_BUY_ALL_PAIR_GAP,
    REBIRTH_BUY_ALL_POS, REBIRTH_BUY_ALL_ROUNDS, REBIRTH_BUY_ALL_SETTLE_INTERVAL,
    REBIRTH_BUY_ALL_SETTLE_QUIET, REBIRTH_BUY_ALL_SETTLE_TIMEOUT,
    REBIRTH_BUY_ALL_TAP_ATTEMPTS, REBIRTH_CONTRACT_BUY_X,
    REBIRTH_CONTRACT_CLICK_TIMEOUT, REBIRTH_CONTRACT_HOLD,
    REBIRTH_CONTRACT_MAX_CLICKS, REBIRTH_CONTRACT_MULT_POS,
    REBIRTH_CONTRACT_TAP_RETRY, REBIRTH_CONTRACTS_POS, REBIRTH_INTERVAL,
    REBIRTH_MENU_POS, REBIRTH_MIN_ROUND_REMAIN, REBIRTH_PAGE_TIMEOUT,
    REBIRTH_PRESTIGE_ENTRY_POS, REBIRTH_PRESTIGE_POS,
    REBIRTH_TAP_GAP, REBIRTH_UPGRADES_POS,
)

# 无人机 5 套：Bomb Bear / Chain Bomber / Midas / Elixir / Void（下标见 game_json.DRONE_SUITS）
REBIRTH_DRONE_SUITS = tuple(DRONE_SUIT_NAMES[i] for i in (0, 1, 2, 6, 7))
# 空档入口确认的自动炸弹：转换炸弹
REBIRTH_AUTO_BOMB = "Transmuter Bomb (G)"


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
        """进空档校对一次无人机 + Auto + 转换炸弹，然后循环跑轮次（60 秒倒计时暂停/让出冻结）。"""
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
        """空档进入工具时校对一次：回主界面 → 5 套无人机（一致跳过）→ 楼层 Auto 开 → 转换炸弹。"""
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
        reason = self._rebirth_ensure_auto()
        if reason:
            return reason
        return self._rebirth_ensure_transmuter_bomb()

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
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail("点击楼层 Auto 后按钮未变绿", frame)
        self._log("重生 已打开楼层 Auto")
        return ""

    def _rebirth_ensure_transmuter_bomb(self):
        """主界面确认自动炸弹为转换炸弹（复用 AutoFarm 的 Bomb 面板切换流程）。"""
        if not self._af_ensure_auto_bomb(REBIRTH_AUTO_BOMB, "转换炸弹", prefix="重生"):
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail("转换炸弹确认/切换失败")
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
        """一轮：Upgrades Buy All 两轮 → Contracts 点可买升级项 → 主界面查 World Quest（有就重生）。"""
        reason = self._rebirth_enter(REBIRTH_UPGRADES_POS,
                                     self._recognizer.rebirth_buy_all_ready,
                                     "Upgrades")
        if reason:
            return reason
        reason = self._rebirth_buy_all_rounds()
        if reason:
            return reason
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
        reason = self._rebirth_contracts_buy()
        if reason:
            return reason
        if not self._back_to_main(quiet=True):
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail("Contracts 返回后没能退回主界面")
        frame = self._grab_checked(0.3)
        if frame is None:
            return self._rebirth_fail("截不到主界面画面，无法检测 World Quest")
        if not self._recognizer.rebirth_world_quest_visible(frame):
            self._log("重生 第 %d 轮：Upgrades Buy All 两轮、Contracts 可买项已点，"
                      "主界面未见 World Quest" % index)
            return ""
        self._log("重生 第 %d 轮：主界面出现 World Quest（已到世界4），执行重生" % index)
        return self._rebirth_do_prestige()

    # ---------- Upgrades Buy All（双连点批量输入 + 文字区变化确认 + 等结算稳定）

    def _rebirth_buy_all_red(self, frame):
        """Buy All 红底就绪且不是橙色待确认。"""
        return (frame is not None
                and self._recognizer.rebirth_buy_all_ready(frame)
                and not self._recognizer.rebirth_buy_all_pending(frame))

    def _rebirth_buy_all_rounds(self):
        for round_no in range(1, REBIRTH_BUY_ALL_ROUNDS + 1):
            reason = self._rebirth_buy_all_once(round_no)
            if reason:
                return reason
        return ""

    def _rebirth_buy_all_once(self, round_no):
        """一轮 Buy All：等红 → 记文字区基线 → 双连点一次下发 → 确认回红 → 等结算稳定。"""
        hit, frame = self._poll_frame(self._recognizer.rebirth_buy_all_ready,
                                      REBIRTH_PAGE_TIMEOUT)
        if not hit:
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail(
                "Upgrades Buy All 第 %d 轮前按钮不是红色" % round_no, frame)
        before_patch = self._recognizer.rebirth_settle_patch(frame)
        reason = self._rebirth_tap_pair(REBIRTH_BUY_ALL_POS, REBIRTH_BUY_ALL_PAIR_GAP)
        if reason:
            return reason
        reason = self._rebirth_buy_all_confirm_after_pair(round_no)
        if reason:
            return reason
        return self._rebirth_buy_all_wait_settled(round_no, before_patch)

    def _rebirth_buy_all_confirm_after_pair(self, round_no):
        """双连点返回后确认按钮落红；停在橙色待确认（第 1 击被吞）就单点补确认。"""
        deadline = time.monotonic() + REBIRTH_BUY_ALL_FEEDBACK_TIMEOUT
        last = None
        while True:
            frame = self._grab_checked(0.2)
            if frame is not None:
                last = frame
                if self._rebirth_buy_all_red(frame):
                    return ""
                if self._recognizer.rebirth_buy_all_pending(frame):
                    return self._rebirth_buy_all_tap_until(
                        self._rebirth_buy_all_red,
                        "Upgrades Buy All 第 %d 轮橙态补确认" % round_no)
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            if time.monotonic() >= deadline:
                return self._rebirth_fail(
                    "Upgrades Buy All 第 %d 轮双连点后 %.1f 秒内按钮未回红"
                    % (round_no, REBIRTH_BUY_ALL_FEEDBACK_TIMEOUT), last)
            if not self._sleep(0.15):
                return "aborted"

    def _rebirth_buy_all_tap_until(self, check, label):
        """点 Buy All 直到 check(frame) 成立；没生效就补点（结算期点击被吞），多次仍不成立判失败。"""
        last = None
        for attempt in range(1, REBIRTH_BUY_ALL_TAP_ATTEMPTS + 1):
            reason = self._rebirth_tap(REBIRTH_BUY_ALL_POS)
            if reason:
                return reason
            hit, last = self._poll_frame(check, REBIRTH_BUY_ALL_FEEDBACK_TIMEOUT)
            if hit:
                if attempt > 1:
                    self._log("重生 %s：第 %d 次点击后生效" % (label, attempt))
                return ""
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
        return self._rebirth_fail(
            "%s点了 %d 次按钮仍未变化" % (label, REBIRTH_BUY_ALL_TAP_ATTEMPTS), last)

    def _rebirth_buy_all_wait_settled(self, round_no, before_patch):
        """确认回红后等结算：文字区须先相对点击前基线有变化，再连续多次无变化算完成。"""
        start = time.monotonic()
        changed_seen = False
        prev = before_patch
        quiet = 0
        last = None
        while True:
            frame = self._grab_checked(0.2)
            if frame is not None:
                last = frame
                patch = self._recognizer.rebirth_settle_patch(frame)
                if not changed_seen:
                    if self._recognizer.rebirth_settle_changed(before_patch, patch):
                        changed_seen = True
                        quiet = 0
                elif self._recognizer.rebirth_settle_changed(prev, patch):
                    quiet = 0
                else:
                    quiet += 1
                prev = patch
                if changed_seen and quiet >= REBIRTH_BUY_ALL_SETTLE_QUIET:
                    self._log("重生 Upgrades Buy All 第 %d 轮已确认（结算稳定 %.1f 秒）"
                              % (round_no, time.monotonic() - start))
                    return ""
            if time.monotonic() - start >= REBIRTH_BUY_ALL_SETTLE_TIMEOUT:
                if not changed_seen:
                    return self._rebirth_fail(
                        "Upgrades Buy All 第 %d 轮点 Buy All 后 %.0f 秒内升级文字区无变化"
                        % (round_no, REBIRTH_BUY_ALL_SETTLE_TIMEOUT), last)
                return self._rebirth_fail(
                    "Upgrades Buy All 第 %d 轮结算 %.0f 秒内文字区未稳定"
                    % (round_no, REBIRTH_BUY_ALL_SETTLE_TIMEOUT), last)
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            if not self._sleep(REBIRTH_BUY_ALL_SETTLE_INTERVAL):
                return "aborted"

    # ---------- Contracts 当前屏点可买升级项

    def _rebirth_contracts_buy(self):
        """Contracts 页：保证 Buy Max → 不滚动只点当前屏亮红可买项；点后变暗即停本轮。"""
        frame = self._grab_checked(0.3)
        if frame is None:
            return self._rebirth_fail("Contracts 页截不到画面，无法确认 Buy Max")
        if not self._recognizer.rebirth_contract_max_selected(frame):
            reason = self._rebirth_tap(REBIRTH_CONTRACT_MULT_POS)
            if reason:
                return reason
            hit, frame = self._poll_frame(
                self._recognizer.rebirth_contract_max_selected, REBIRTH_PAGE_TIMEOUT)
            if not hit:
                if self._stop_flag.is_set() or self._round_invalid:
                    return "aborted"
                return self._rebirth_fail("点击 Contracts Buy Max 后按钮未变绿", frame)
            self._log("重生 Contracts 已切到 Buy Max")
        clicks = 0
        dark_stop = False
        while clicks < REBIRTH_CONTRACT_MAX_CLICKS:
            rows = self._recognizer.rebirth_contract_rows(frame)
            reds = [row for row in rows if row["state"] == "red"]
            if not reds:
                break
            cy = reds[0]["y"]
            before_sig = self._recognizer.rebirth_contract_row_sig(frame, cy)
            tapped = False
            for _attempt in range(1, REBIRTH_CONTRACT_TAP_RETRY + 2):
                reason = self._rebirth_tap((REBIRTH_CONTRACT_BUY_X, cy))
                if reason:
                    return reason
                def page_changed(f, before=rows, before_sig=before_sig, cy=cy):
                    """点后同一 y 仍可能换成下一行亮红：除行列表外再比被点行的等级/价格签名。"""
                    now = self._recognizer.rebirth_contract_rows(f)
                    sig = self._recognizer.rebirth_contract_row_sig(f, cy)
                    if now != before or self._recognizer.rebirth_contract_sig_changed(before_sig, sig):
                        return (now, sig)
                    return None

                hit, last = self._poll_frame(page_changed, REBIRTH_CONTRACT_CLICK_TIMEOUT)
                if self._stop_flag.is_set() or self._round_invalid:
                    return "aborted"
                if last is not None:
                    frame = last
                if hit:
                    tapped = True
                    break
            if not tapped:
                return self._rebirth_fail(
                    "Contracts 升级项（y=%d）点了 %d 次页面仍无变化"
                    % (cy, REBIRTH_CONTRACT_TAP_RETRY + 1), frame)
            clicks += 1
            state = self._recognizer.rebirth_contract_row_state(frame, cy)
            if state == "dark":
                dark_stop = True
                break
        if dark_stop:
            self._log("重生 Contracts：点掉 %d 项可买升级项，点数不足转暗，等待下一轮补充点数"
                      % clicks)
        elif clicks:
            self._log("重生 Contracts：当前屏点掉 %d 项可买升级项（已自动隐藏），"
                      "当前屏无剩余可买" % clicks)
        else:
            self._log("重生 Contracts：当前屏无可买升级项")
        return ""

    # ---------- Prestige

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
        reason = self._rebirth_tap_pair(REBIRTH_PRESTIGE_POS, REBIRTH_TAP_GAP)
        if reason:
            return reason
        self._rebirth_gap_prestiges += 1
        self._log("重生 已执行重生（本段空档累计 %d 次）" % self._rebirth_gap_prestiges)
        if not self._back_to_main(quiet=True):
            if self._stop_flag.is_set() or self._round_invalid:
                return "aborted"
            return self._rebirth_fail("重生后没能退回主界面")
        return ""

    # ---------- 单步动作

    def _rebirth_tap_pair(self, pos, gap):
        """同一按钮双连点合并成一条 adb 批量输入；成功返回空串，否则返回结束原因。"""
        self._wait_resume()
        if self._stop_flag.is_set() or self._round_invalid:
            return "aborted"
        x, y = self._scale_point(pos)
        press_ms = int(max(40, round(self._press * 1000)))
        ok = self._device.tap_batch([(x, y), (x, y)], press_ms=press_ms, gap=gap)
        if ok:
            return ""
        if self._stop_flag.is_set() or self._round_invalid:
            return "aborted"
        return self._rebirth_fail("点击 %s 下发失败" % (pos,))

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
