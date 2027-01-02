# -*- coding: utf-8 -*-
"""卡牌图鉴实机核对：逐张读取详情，遇到 10/10 可合成卡时直接合成并更新记录。

首次全量按分类布局逐槽点击（跳过无可点灰卡流程除外）；之后增量跳过满级，
复核未满级 / 未拥有 / 待核对；结果以实机为准落盘并留痕。开关与页面收尾在
finally 里用 raw ADB 执行，保证停止/异常时也能恢复原状。
"""
from __future__ import annotations

import threading
import time
import traceback
from datetime import datetime

from ... import card_compendium as cc
from ... import diag
from ...card_combine import (
    ACTION_COMBINE, ACTION_IGNITE, category_layout, match_detail_title,
)
from ...config import TOOL_CARD_COMPENDIUM
from ...vision import (
    CARD_COMBINE_ACTION_POS, CARD_COMBINE_ANIM_TIMEOUT,
    CARD_COMBINE_CLOSE_POS, CARD_COMBINE_ENTRY_POS, CARD_COMBINE_GRID_Y,
    CARD_COMBINE_HEADER_SAFE_Y, CARD_COMBINE_MAX_SCROLL_TRIES,
    CARD_COMBINE_MENU_POS,
    CARD_COMBINE_POLL, CARD_COMBINE_RESULT_TAP_POS,
    CARD_COMBINE_RESULT_WAIT, CARD_COMBINE_ROW_STEP,
    CARD_COMBINE_ROW_TOP_OFFSET, CARD_COMBINE_SCROLL_GAIN,
    CARD_COMBINE_SCROLL_MAX_STEP,
    CARD_COMBINE_SELECTED_MIN, CARD_COMBINE_SLOT_H,
    CARD_COMBINE_TAB_POS,
    CARD_HIDE_MAXED_POS, CARD_HIDE_MENU_BTN_POS, CARD_HIDE_UNOWNED_POS,
)

_CHECKBOX_POS = (("unowned", CARD_HIDE_UNOWNED_POS), ("maxed", CARD_HIDE_MAXED_POS))
_BAND_EDGE_TOL = 4.0  # 槽位中心可点即可，边缘允许几像素贴边


class CompendiumAbort(Exception):
    """核对中止（停止/取消/页面漂移/对齐失败）。"""


class CompendiumToolMixin:
    """卡牌图鉴工具：请求队列、实机扫描、隐藏开关与数据落盘。"""

    # ---------- 初始化与外部请求

    def _init_compendium_tool(self):
        self._compendium_req_lock = threading.Lock()
        self._compendium_request = None
        self._compendium_cancel = threading.Event()
        self._compendium_active = False
        self._compendium_exit_requested = False

    def request_compendium_check(self, mode="auto", trigger="manual",
                                 exit_after=False):
        """投递一次核对请求；已有请求/正在核对时不重复投递，返回 False。"""
        if mode not in ("auto", "full", "incremental"):
            mode = "auto"
        with self._compendium_req_lock:
            if self._compendium_active or self._compendium_request is not None:
                return False
            self._compendium_request = {
                "mode": mode,
                "trigger": trigger,
                "exit_after": bool(exit_after),
            }
        return True

    def cancel_compendium_check(self):
        """请求停止当前/待执行的核对；返回是否有可取消的核对。"""
        with self._compendium_req_lock:
            busy = self._compendium_active or self._compendium_request is not None
            if self._compendium_request is not None and not self._compendium_active:
                self._compendium_request = None
            self._compendium_cancel.set()
        return busy

    def compendium_busy(self):
        with self._compendium_req_lock:
            return bool(self._compendium_active or self._compendium_request is not None)

    def compendium_request_pending(self):
        with self._compendium_req_lock:
            return self._compendium_request is not None

    def _compendium_pending(self, include_card=True):
        with self._compendium_req_lock:
            req = self._compendium_request
        if req is None:
            return False
        if not include_card and req.get("trigger") == "card_10of10":
            return False
        return True

    def _compendium_cancelled(self):
        return bool(self._stop_flag.is_set() or self._compendium_cancel.is_set())

    def _maybe_run_pending_compendium(self, include_card=True):
        """在安全切点消费核对请求；返回是否执行了一次核对。

        include_card=False 用于主循环：Card 10/10 请求不在主流程中途执行，
        留到本轮结束进入空档时再跑；手动/首次/控制通道请求仍立即执行。
        """
        with self._compendium_req_lock:
            if self._compendium_request is None:
                return False
            if not include_card and self._compendium_request.get("trigger") == "card_10of10":
                return False
            req = self._compendium_request
            self._compendium_request = None
            self._compendium_active = True
        self._compendium_cancel.clear()
        prev_phase = self._state.get("phase") or "main"
        if prev_phase == "tool_card_compendium":
            prev_phase = "main"
        was_paused = self.paused
        if was_paused and not self._stop_flag.is_set():
            # 手动核对允许在暂停态执行：核对期间临时放行设备点击，结束恢复暂停
            self._resume_flag.set()
        try:
            self._run_traced("card_compendium", self._run_compendium_check, req,
                             branch="tool")
        except Exception as exc:
            tb_text = traceback.format_exc()
            shot = ""
            try:
                shot = self.save_scene(
                    "card_compendium_error",
                    detail={"error": "%s: %s" % (type(exc).__name__, exc),
                            "traceback": tb_text})
            except Exception:
                shot = ""
            finally:
                diag.clear_traces()
            self._log("卡牌图鉴实机核对异常：%s%s"
                      % (exc, diag.shot_suffix(shot)))
        finally:
            with self._compendium_req_lock:
                self._compendium_active = False
            if was_paused and not self._stop_flag.is_set():
                self._resume_flag.clear()
            if not self._stop_flag.is_set():
                self._state_update(phase=prev_phase, tool_running=False)
            else:
                self._state_update(tool_running=False)
            if req.get("exit_after"):
                self._compendium_exit_requested = True
        return True

    def request_compendium_after_card_10of10(self, events, source_name="Card"):
        """Card 清理识别到 10/10（found/got）后触发一次实机核对；同轮多次识别合并。"""
        hits = []
        seen = set()
        for ev in events or []:
            if not isinstance(ev, dict):
                continue
            if ev.get("event") not in ("found", "got") or ev.get("progress") != 10:
                continue
            key = (ev.get("category", ""), ev.get("name", ""), ev.get("tier", ""))
            if key in seen:
                continue
            seen.add(key)
            hits.append("%s %s %s 10/10" % key)
        if not hits or self._stop_flag.is_set():
            return False
        queued = self.request_compendium_check(mode="auto", trigger="card_10of10")
        if queued:
            self._log("%s 识别到 %d 张 10/10 卡牌（%s），已排队卡牌图鉴核对（本轮结束后执行）"
                      % (source_name, len(hits), "、".join(hits)))
        else:
            self._log("%s 识别到 10/10 卡牌（%s），卡牌图鉴核对已在排队或进行中，本次不重复请求"
                      % (source_name, "、".join(hits)))
        return queued

    # ---------- raw 收尾（不受停止/暂停标志影响）

    def _compendium_raw_tap(self, pos):
        try:
            x, y = self._scale_point(pos)
            return bool(self._device.tap_raw(int(round(x)), int(round(y)),
                                             press_ms=40))
        except Exception:
            return False

    def _compendium_raw_frame(self):
        for _ in range(3):
            try:
                frame = self._device.raw_screenshot()
                if frame is not None and getattr(frame, "size", 0) > 0:
                    return frame
            except Exception:
                pass
            time.sleep(0.15)
        return None

    def _compendium_raw_page(self, frame):
        try:
            return self._page_state_of(frame) if frame is not None else None
        except Exception:
            return None

    def _compendium_restore_hide(self, orig):
        """把两个隐藏开关恢复到核对前状态（raw ADB，停止时也能执行）。"""
        if not orig:
            return True
        touched = bool(orig.get("touched"))
        want = {"unowned": bool(orig.get("unowned")), "maxed": bool(orig.get("maxed"))}
        rec = self._recognizer
        if not touched:
            # 没点过开关也确认一下 Menu Options 没被留在打开状态
            frame = self._compendium_raw_frame()
            if frame is not None and rec.card_hide_menu_open(frame):
                self._compendium_raw_tap(CARD_HIDE_MENU_BTN_POS)
                time.sleep(0.25)
            return True
        for attempt in range(4):
            frame = self._compendium_raw_frame()
            if frame is None:
                time.sleep(0.2)
                continue
            if not rec.card_hide_menu_open(frame):
                self._compendium_raw_tap(CARD_HIDE_MENU_BTN_POS)
                time.sleep(0.35)
                frame = self._compendium_raw_frame()
                if frame is None:
                    continue
            state = rec.card_hide_options_state(frame)
            if state is None:
                # 可能刚打开还没画出或点到了别处：再点一次菜单按钮重试
                self._compendium_raw_tap(CARD_HIDE_MENU_BTN_POS)
                time.sleep(0.3)
                continue
            if all(bool(state[k]) == want[k] for k in ("unowned", "maxed")):
                self._compendium_raw_tap(CARD_HIDE_MENU_BTN_POS)
                time.sleep(0.25)
                return True
            for key, pos in _CHECKBOX_POS:
                if bool(state[key]) != want[key]:
                    self._compendium_raw_tap(pos)
                    time.sleep(0.28)
        frame = self._compendium_raw_frame()
        if frame is not None and rec.card_hide_menu_open(frame):
            self._compendium_raw_tap(CARD_HIDE_MENU_BTN_POS)
            time.sleep(0.25)
        return False

    def _compendium_close_cards_raw(self):
        """关闭 Cards 回主界面；用 raw ADB，保证停止时也尽力收尾。"""
        for _ in range(3):
            frame = self._compendium_raw_frame()
            if frame is None:
                time.sleep(0.25)
                continue
            if self._compendium_raw_page(frame) == "main":
                return True
            if self._recognizer.card_overlay_state(frame):
                self._compendium_raw_tap((540, 1000))
                time.sleep(0.6)
                continue
            self._compendium_raw_tap(CARD_COMBINE_CLOSE_POS)
            time.sleep(0.55)
        frame = self._compendium_raw_frame()
        if frame is not None and self._compendium_raw_page(frame) == "main":
            return True
        if not self._stop_flag.is_set():
            try:
                return bool(self._back_to_main(quiet=True))
            except Exception:
                pass
        return False

    # ---------- 打开 Cards / 隐藏开关

    def _compendium_open_cards(self):
        if not self._back_to_main(quiet=True):
            return False
        frame = self._grab_checked(0.3)
        if frame is not None and self._recognizer.cards_page_open(frame):
            return True
        if not self._card_click(CARD_COMBINE_MENU_POS):
            return False
        if not self._sleep(0.25):
            return False
        if not self._card_click(CARD_COMBINE_ENTRY_POS):
            return False
        hit, frame = self._poll_frame(self._recognizer.cards_page_open, 1.8)
        if not hit:
            if not self._card_click(CARD_COMBINE_TAB_POS):
                return False
            hit, frame = self._poll_frame(self._recognizer.cards_page_open, 1.2)
        if not hit:
            if frame is None:
                frame = self._grab_checked(0.3)
            fid = diag.trace_frame(frame, "Cards 网格页未打开")
            diag.trace_event("page", stage="compendium_open_cards", ok=False,
                             reason="open_failed", frame=fid)
            shot = self._recognizer.save_shot(
                frame, "card_compendium_fail", force=True,
                detail={"reason": "open_cards"})
            self._log("卡牌图鉴：打不开 Cards 网格页 ｜ 截图：%s" % (shot or "（未保存）"))
            return False
        diag.trace_event("page", stage="compendium_open_cards", ok=True)
        return True

    def _compendium_close_menu(self):
        if not self._card_click(CARD_HIDE_MENU_BTN_POS):
            return False
        if not self._sleep(0.28):
            return False
        frame = self._grab_checked(0.25)
        return frame is not None and not self._recognizer.card_hide_menu_open(frame)

    def _compendium_ensure_hide_off(self):
        """打开 Menu Options 读取原状态，确保两个隐藏开关都关闭后关弹窗。

        返回 (ok, orig)；orig 记录原状态与是否点过开关，收尾按它恢复。
        """
        rec = self._recognizer
        orig = None
        for attempt in range(2):
            frame = self._grab_checked(0.3)
            if frame is None:
                continue
            if not rec.card_hide_menu_open(frame):
                if not self._card_click(CARD_HIDE_MENU_BTN_POS):
                    return False, orig
                if not self._sleep(0.35):
                    return False, orig
                frame = self._grab_checked(0.3)
            state = rec.card_hide_options_state(frame) if frame is not None else None
            if state is not None:
                orig = {"unowned": bool(state["unowned"]),
                        "maxed": bool(state["maxed"]), "touched": False}
                break
        if orig is None:
            fail_frame = self._grab_checked(0.2)
            fid = diag.trace_frame(fail_frame, "Menu Options 状态不可读")
            diag.trace_event("page", stage="compendium_hide_menu", ok=False,
                             reason="unreadable", frame=fid)
            shot = self._recognizer.save_shot(
                fail_frame, "card_compendium_fail", force=True,
                detail={"reason": "hide_menu_unreadable"})
            self._log("卡牌图鉴：读不到 Menu Options 隐藏开关状态 ｜ 截图：%s"
                      % (shot or "（未保存）"))
            return False, orig
        # 逐个关闭已勾选的项；失败重试一次，读回状态确认
        for _ in range(2):
            frame = self._grab_checked(0.25)
            state = rec.card_hide_options_state(frame) if frame is not None else None
            if state is None:
                continue
            if not state["unowned"] and not state["maxed"]:
                break
            for key, pos in _CHECKBOX_POS:
                if state[key]:
                    orig["touched"] = True
                    if not self._card_click(pos):
                        return False, orig
                    if not self._sleep(0.3):
                        return False, orig
        frame = self._grab_checked(0.25)
        state = rec.card_hide_options_state(frame) if frame is not None else None
        if state is None or state["unowned"] or state["maxed"]:
            diag.trace_event("page", stage="compendium_hide_menu", ok=False,
                             reason="hide_toggle_failed", state=state)
            self._log("卡牌图鉴：无法把隐藏开关关掉（当前=%s），放弃本次核对" % state)
            return False, orig
        if not self._compendium_close_menu():
            diag.trace_event("page", stage="compendium_hide_menu", ok=False,
                             reason="menu_close_failed")
            self._log("卡牌图鉴：Menu Options 弹窗未能关闭，放弃本次核对")
            return False, orig
        diag.trace_event("read", stage="compendium_hide_menu", ok=True,
                         unowned=orig["unowned"], maxed=orig["maxed"],
                         touched=bool(orig["touched"]))
        if orig["unowned"] or orig["maxed"]:
            self._log("卡牌图鉴：检测到隐藏开关开启，已临时关闭（原 unowned=%s maxed=%s，完成后恢复）"
                      % (orig["unowned"], orig["maxed"]))
        return True, orig

    # ---------- 定位 / 选择 / 详情

    def _compendium_band_fits(self, frame, block, r0, r1):
        """当前滚动位置已能完整显示 [r0..r1] 行时直接返回 (offset, frame)。"""
        offset = self._card_scroll_offset(frame)
        if offset is None:
            return None
        header_y = block["top"] - offset
        top0 = header_y + CARD_COMBINE_ROW_TOP_OFFSET + CARD_COMBINE_ROW_STEP * r0
        bottom1 = (header_y + CARD_COMBINE_ROW_TOP_OFFSET
                   + CARD_COMBINE_ROW_STEP * r1 + CARD_COMBINE_SLOT_H)
        if (top0 >= CARD_COMBINE_GRID_Y[0] - _BAND_EDGE_TOL
                and bottom1 <= CARD_COMBINE_GRID_Y[1] + _BAND_EDGE_TOL):
            return offset, frame
        return None

    @staticmethod
    def _compendium_band_offsets(block, r0, r1):
        """[r0..r1] 行完整落在网格安全区内所需的滚动偏移范围 (lo, hi)。"""
        first_top = CARD_COMBINE_ROW_TOP_OFFSET + CARD_COMBINE_ROW_STEP * r0
        last_bottom = (CARD_COMBINE_ROW_TOP_OFFSET
                       + CARD_COMBINE_ROW_STEP * r1 + CARD_COMBINE_SLOT_H)
        grid_top = CARD_COMBINE_GRID_Y[0] - _BAND_EDGE_TOL
        grid_bottom = CARD_COMBINE_GRID_Y[1] + _BAND_EDGE_TOL
        lo = float(block["top"]) + last_bottom - grid_bottom
        hi = float(block["top"]) + first_top - grid_top
        return lo, hi

    def _compendium_align_band(self, block, r0, r1):
        """确保分类的 [r0..r1] 行完整落在网格内；返回 (offset, frame) 或 None。

        定位只看分类标题条 + 固定行高/列距：标题条可定位且目标行已完整可见时
        直接用当前滚动偏移，不强行对齐到固定线；没完整露出才滚动，滚到可见即停。
        长分类后几行会把本分类标题条顶到可视区上方，此时用下一分类标题条作锚点，
        按固定排版反推当前偏移；中间看不到任何标题条时按上一步滚动量估算继续滚。
        """
        lo, hi = self._compendium_band_offsets(block, r0, r1)
        diag.trace_event("step", stage="compendium_align",
                         category=block["name"], rows=[r0 + 1, r1 + 1])
        if lo > hi:
            diag.trace_event("result", stage="compendium_align", ok=False,
                             category=block["name"], rows=[r0 + 1, r1 + 1],
                             reason="band_too_tall")
            self._log("卡牌图鉴：分类 %s 第 %d~%d 行高度超出网格"
                      % (block["name"], r0, r1))
            return None
        layout = category_layout()
        idx = next((i for i, b in enumerate(layout)
                    if b["name"] == block["name"]), -1)
        next_block = layout[idx + 1] if 0 <= idx < len(layout) - 1 else None
        safe_lo, safe_hi = CARD_COMBINE_HEADER_SAFE_Y
        target_offset = None
        for anchor in (block, next_block):
            if anchor is None:
                continue
            y_lo = max(float(safe_lo), float(anchor["top"]) - hi)
            y_hi = min(float(safe_hi), float(anchor["top"]) - lo)
            if y_lo <= y_hi:
                target_offset = float(anchor["top"]) - (y_lo + y_hi) / 2.0
                break
        if target_offset is None:
            diag.trace_event("result", stage="compendium_align", ok=False,
                             category=block["name"], rows=[r0 + 1, r1 + 1],
                             reason="no_anchor")
            self._log("卡牌图鉴：分类 %s 第 %d~%d 行找不到可见标题条锚点"
                      % (block["name"], r0, r1))
            return None
        prev_offset = None
        stuck = 0
        retry = 0
        est_offset = None
        frame = None
        for _ in range(CARD_COMBINE_MAX_SCROLL_TRIES):
            if self._compendium_cancelled():
                return None
            frame = self._grab_checked(0.3)
            if frame is None:
                if not self._sleep(0.3):
                    return None
                continue
            offset = self._card_scroll_offset(frame)
            if offset is not None:
                fits = self._compendium_band_fits(frame, block, r0, r1)
                if fits is not None:
                    diag.trace_event("result", stage="compendium_align",
                                     ok=True, category=block["name"],
                                     rows=[r0 + 1, r1 + 1],
                                     offset=round(float(fits[0]), 1),
                                     attempts=_ + 1)
                    return fits
                retry = 0
                if prev_offset is not None and abs(offset - prev_offset) <= 2.0:
                    stuck += 1
                else:
                    stuck = 0
                if stuck >= 2:
                    break
                prev_offset = offset
                est_offset = offset
                diff = target_offset - offset
            elif est_offset is None:
                # 一直没看到标题条：先往回滚找一条标题条
                step = -CARD_COMBINE_SCROLL_MAX_STEP
                if not self._card_scroll(step):
                    return None
                continue
            else:
                diff = target_offset - est_offset
            if abs(diff) < 1.0:
                retry += 1
                if retry > 2:
                    break
                if not self._sleep(0.25):
                    return None
                continue
            step = self._card_scroll_step_for(diff)
            if not self._card_scroll(step):
                return None
            if est_offset is not None:
                moved = min(CARD_COMBINE_SCROLL_MAX_STEP, abs(int(step)))
                est_offset += (moved if step > 0 else -moved) * CARD_COMBINE_SCROLL_GAIN
        if self._compendium_cancelled():
            return None
        for _ in range(3):
            frame = self._grab_checked(0.3)
            if frame is not None:
                fits = self._compendium_band_fits(frame, block, r0, r1)
                if fits is not None:
                    diag.trace_event("result", stage="compendium_align",
                                     ok=True, category=block["name"],
                                     rows=[r0 + 1, r1 + 1],
                                     offset=round(float(fits[0]), 1),
                                     recovered=True)
                    return fits
            if not self._sleep(0.2):
                return None
        fid = diag.trace_frame(frame, "分类行对齐失败")
        diag.trace_event("result", stage="compendium_align", ok=False,
                         category=block["name"], rows=[r0 + 1, r1 + 1],
                         reason="not_fitted", frame=fid)
        shot = self._recognizer.save_shot(
            frame, "card_compendium_fail", force=True,
            detail={"reason": "align", "category": block["name"],
                    "rows": [r0, r1]})
        self._log("卡牌图鉴：分类 %s 第 %d~%d 行未完整露出 ｜ 截图：%s"
                  % (block["name"], r0, r1, shot or "（未保存）"))
        return None

    def _compendium_recover_page(self):
        """扫描中页面偏离 Cards：尝试恢复一次。"""
        if self._compendium_cancelled():
            return False
        self._log("卡牌图鉴：核对中页面偏离 Cards，尝试恢复一次")
        try:
            if not self._back_to_main(quiet=True):
                return False
            if not self._sleep(0.2):
                return False
            if not self._card_click(CARD_COMBINE_MENU_POS):
                return False
            if not self._sleep(0.25):
                return False
            if not self._card_click(CARD_COMBINE_ENTRY_POS):
                return False
            hit, _frame = self._poll_frame(self._recognizer.cards_page_open, 1.6)
            return bool(hit)
        except Exception:
            return False

    def _compendium_read_detail(self, frame):
        detail = self._recognizer.read_card_detail(frame)
        if detail.get("title"):
            return detail
        # 标题没读出来：等一拍再抓一帧重读一次
        if not self._sleep(0.25):
            return detail
        frame2 = self._grab_checked(0.25)
        if frame2 is None:
            return detail
        return self._recognizer.read_card_detail(frame2)

    def _compendium_record_change(self, ctx, card, base_values, frame):
        """不一致留痕：运行日志 + changes + 截图。仅 collect 模式记录。"""
        if not ctx["collect"] or base_values is None:
            return
        new_values = cc.card_values(card)
        if new_values == base_values:
            return
        key = cc.card_key(card["category"], card["name"])
        old_text = ctx["old_text"].get(key) or "（无记录）"
        new_text = cc.card_value_text(card)
        entry = {"category": card["category"], "name": card["name"],
                 "old": old_text, "new": new_text}
        ctx["changes"].append(entry)
        diag.trace_event("read", stage="compendium_change", ok=True,
                         category=card["category"], name=card["name"],
                         old=old_text, new=new_text)
        shot = self._recognizer.save_shot(
            frame, "card_compendium_change", force=True,
            detail={"category": card["category"], "name": card["name"],
                    "old": old_text, "new": new_text})
        self._log("卡牌图鉴不一致：%s %s %s → %s（以实机为准）｜ 截图：%s"
                  % (card["category"], card["name"], old_text, new_text,
                     shot or "（未保存）"))

    @staticmethod
    def _compendium_combine_plan(detail):
        """详情满足一键合成条件时返回 (action, after_tier)，否则 (None, '')。"""
        if not detail:
            return None, ""
        if detail.get("progress") != 10 or not detail.get("action_ready"):
            return None, ""
        tier = detail.get("tier") or ""
        action = detail.get("action")
        if tier == "Gilded" and action == ACTION_COMBINE:
            return ACTION_COMBINE, "Polychrome"
        if tier == "Polychrome" and action == ACTION_IGNITE:
            return ACTION_IGNITE, "Infernal"
        return None, ""

    def _compendium_dismiss_result(self):
        """结果页点一次继续并等回 Cards 网格；仍在结果页允许补点一次。"""
        rec = self._recognizer
        now = None
        for attempt in range(2):
            self._compendium_raw_tap(CARD_COMBINE_RESULT_TAP_POS)
            time.sleep(CARD_COMBINE_RESULT_WAIT)
            now = self._compendium_raw_frame()
            if now is not None and rec.cards_page_open(now):
                return True, now
            if now is not None and rec.card_overlay_state(now) == "result":
                if attempt == 0:
                    continue
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                time.sleep(0.3)
                now = self._compendium_raw_frame()
                if now is not None and rec.cards_page_open(now):
                    return True, now
            if now is not None and rec.card_overlay_state(now) == "result":
                continue
            break
        return False, now

    def _compendium_combine_card(self, card, detail, frame, center_x, top):
        """满足 10/10 可合成条件时点一次合成并复核成品。

        返回结果 dict（ok / detail / frame / reason）；未触发合成返回 None。
        点击后使用 raw 截图/点屏，停止或取消也要等动画自然结束并回到网格。
        """
        action, after_tier = self._compendium_combine_plan(detail)
        if not action:
            return None
        rec = self._recognizer
        tier = detail.get("tier") or ""
        before_fid = diag.trace_frame(frame, "合成前详情")
        diag.trace_event("decision", stage="compendium_combine", ok=True,
                         category=card["category"], name=card["name"],
                         tier=tier, action=action, after_tier=after_tier,
                         progress=detail.get("progress"), frame=before_fid)
        self._log("卡牌图鉴：%s %s 为 %s 10/10 且 %s 可用，执行 %s → %s"
                  % (card["category"], card["name"], tier, action, action, after_tier))
        if not self._compendium_raw_tap(CARD_COMBINE_ACTION_POS):
            diag.trace_event("result", stage="compendium_combine", ok=False,
                             category=card["category"], name=card["name"],
                             reason="tap_failed")
            return {"ok": False, "detail": detail, "frame": frame,
                    "reason": "点击 %s 失败" % action}
        started = time.monotonic()
        deadline = started + CARD_COMBINE_ANIM_TIMEOUT
        last = frame
        reached_grid = False
        while time.monotonic() < deadline:
            time.sleep(CARD_COMBINE_POLL)
            fr = self._compendium_raw_frame()
            if fr is None:
                continue
            last = fr
            state = rec.card_overlay_state(fr)
            if state == "result":
                self._log("卡牌图鉴：%s 合成动画结束，结果页点屏继续" % card["name"])
                dismissed, fr2 = self._compendium_dismiss_result()
                if not dismissed:
                    fail_frame = fr2 if fr2 is not None else fr
                    fid = diag.trace_frame(fail_frame, "合成结果页未返回网格")
                    diag.trace_event("result", stage="compendium_combine",
                                     ok=False, category=card["category"],
                                     name=card["name"],
                                     reason="result_dismiss_failed",
                                     frame=fid)
                    return {"ok": False, "detail": detail,
                            "frame": fail_frame,
                            "reason": "结果页点屏后未回到 Cards 网格"}
                last = fr2
                reached_grid = True
                break
            if state == "animation":
                continue
            if (time.monotonic() - started >= 0.8
                    and rec.cards_page_open(fr)):
                reached_grid = True
                break
        if not reached_grid:
            fid = diag.trace_frame(last, "合成动画结束超时")
            diag.trace_event("result", stage="compendium_combine", ok=False,
                             category=card["category"], name=card["name"],
                             reason="anim_timeout", frame=fid)
            return {"ok": False, "detail": detail, "frame": last,
                    "reason": "等待合成动画结束超时（%.1fs）" % CARD_COMBINE_ANIM_TIMEOUT}
        # 回网格后复核成品：先读当前画面（可能仍停留在成品详情），不符再点原槽位重读
        time.sleep(0.25)
        rf = self._compendium_raw_frame()
        final_frame = rf if rf is not None else last
        target = cc.target_for(card)
        if target is None:
            diag.trace_event("result", stage="compendium_combine", ok=False,
                             category=card["category"], name=card["name"],
                             reason="target_missing")
            return {"ok": False, "detail": detail, "frame": final_frame,
                    "reason": "卡表中找不到目标卡"}
        final_detail = None
        for attempt in range(2):
            if attempt == 0:
                final_detail = rec.read_card_detail(final_frame)
            else:
                self._compendium_raw_tap(
                    (center_x, int(round(top + CARD_COMBINE_SLOT_H / 2.0))))
                time.sleep(0.3)
                rf = self._compendium_raw_frame()
                final_frame = rf if rf is not None else final_frame
                final_detail = rec.read_card_detail(final_frame)
            title_now = (final_detail or {}).get("title") or ""
            matched, _tier, _score = match_detail_title(
                title_now, target, expected_tier=after_tier)
            if matched:
                fid = diag.trace_frame(final_frame, "合成后成品复核通过")
                diag.trace_event("result", stage="compendium_combine", ok=True,
                                 category=card["category"], name=card["name"],
                                 action=action, after_tier=after_tier,
                                 title=title_now, frame=fid)
                return {"ok": True, "detail": final_detail,
                        "frame": final_frame, "reason": ""}
            if attempt == 0 and (not title_now or rec.cards_page_open(final_frame)):
                # 标题没读出或已经回到网格但仍是旧标题：点原槽位重读一次
                continue
            break
        title_now = (final_detail or {}).get("title") or "空"
        fid = diag.trace_frame(final_frame, "合成后成品复核不符")
        diag.trace_event("result", stage="compendium_combine", ok=False,
                         category=card["category"], name=card["name"],
                         action=action, after_tier=after_tier,
                         title=title_now, reason="verify_mismatch",
                         frame=fid)
        return {"ok": False, "detail": detail, "frame": final_frame,
                "reason": "成品复核不符（期望 %s，读到「%s」）"
                          % (after_tier, title_now)}

    def _compendium_probe_slot(self, ctx, state, block, slot_index, row, col,
                               top, expected_card, slot_to_card, dirty):
        """点击一个槽位并读详情；返回 (status, matched_card, dirty)。

        status: updated / error / aborted。
        """
        ts = ctx["ts"]
        rec = self._recognizer
        center_x = int(round(self._card_slot_center_x(col)))
        center_y = int(round(top + CARD_COMBINE_SLOT_H / 2.0))
        selected = False
        frame = None
        detail = None
        title = ""
        for attempt in range(2):
            if self._compendium_cancelled():
                return "aborted", None, dirty
            if not self._card_click((center_x, center_y)):
                if self._compendium_cancelled():
                    return "aborted", None, dirty
                continue
            frame = self._grab_checked(0.3)
            if frame is None:
                continue
            if not rec.cards_page_open(frame):
                if not self._compendium_recover_page():
                    return "aborted", None, dirty
                continue
            if rec.card_slot_selected(frame, center_x, top) < CARD_COMBINE_SELECTED_MIN:
                continue  # 灰卡或点击被吞
            selected = True
            detail = self._compendium_read_detail(frame)
            title = (detail or {}).get("title") or ""
            if title:
                break
        if not selected:
            # 两次点击都没有选中框：灰卡（未拥有）。Misc 的可见槽位理论上都是已解锁，
            # 读不到就保留旧记录并留痕，不把它误标成未拥有。
            if expected_card is None:
                fid = diag.trace_frame(frame, "Misc 槽位点击无选中框")
                diag.trace_event("result", stage="compendium_slot", ok=False,
                                 reason="misc_slot_no_select",
                                 category=block["name"], row=row + 1,
                                 col=col + 1, frame=fid)
                shot = rec.save_shot(frame, "card_compendium_fail", force=True,
                                     detail={"reason": "misc_slot_no_select",
                                             "row": row, "col": col})
                self._log("卡牌图鉴：Misc 槽位（行 %d 列 %d）点击无选中框，保留旧记录 ｜ 截图：%s"
                          % (row + 1, col + 1, shot or "（未保存）"))
                return "error", None, dirty
            key = cc.card_key(expected_card["category"], expected_card["name"])
            base = ctx["old_vals"].get(key) if ctx["collect"] else None
            if base is None and ctx["collect"]:
                base = cc.card_values(expected_card)
            cc.mark_live_unowned(expected_card, ts)
            ctx["checked"] += 1
            self._compendium_record_change(ctx, expected_card, base, frame)
            return "updated", expected_card, dirty
        if not title:
            fid = diag.trace_frame(frame, "卡牌详情标题未读出")
            diag.trace_event("result", stage="compendium_slot", ok=False,
                             reason="title_empty", category=block["name"],
                             row=row + 1, col=col + 1, frame=fid)
            shot = rec.save_shot(frame, "card_compendium_fail", force=True,
                                 detail={"reason": "title_empty",
                                         "category": block["name"],
                                         "row": row, "col": col})
            self._log("卡牌图鉴：%s（行 %d 列 %d）选中后读不到详情标题，保留旧记录 ｜ 截图：%s"
                      % (block["name"], row + 1, col + 1, shot or "（未保存）"))
            return "error", None, dirty

        if expected_card is not None:
            target = cc.target_for(expected_card)
            if target is None:
                return "error", None, dirty
            matched, _tier, _score = match_detail_title(title, target)
            if not matched:
                # 再点一次重读，排除 OCR 瞬时抖动
                if self._compendium_cancelled():
                    return "aborted", None, dirty
                if self._card_click((center_x, center_y)):
                    frame2 = self._grab_checked(0.3)
                    if frame2 is not None and rec.cards_page_open(frame2):
                        detail2 = self._compendium_read_detail(frame2)
                        matched2, _t2, _s2 = match_detail_title(
                            detail2.get("title") or "", target)
                        if matched2:
                            matched, detail, frame, title = True, detail2, frame2, detail2.get("title") or ""
            if not matched:
                fid = diag.trace_frame(frame, "卡牌详情标题不匹配")
                diag.trace_event("result", stage="compendium_slot", ok=False,
                                 reason="title_mismatch",
                                 category=block["name"],
                                 expected=expected_card["name"], read=title,
                                 row=row + 1, col=col + 1, frame=fid)
                shot = rec.save_shot(frame, "card_compendium_fail", force=True,
                                     detail={"reason": "title_mismatch",
                                             "category": block["name"],
                                             "expected": expected_card["name"],
                                             "read": title})
                self._log("卡牌图鉴：%s 期望「%s」读到「%s」，保留旧记录 ｜ 截图：%s"
                          % (block["name"], expected_card["name"], title,
                             shot or "（未保存）"))
                return "error", None, dirty
            card = expected_card
        else:
            # Misc 动态槽位：按详情标题在 Misc 全候选里匹配
            card, _score = cc.match_misc_title(state, title)
            if card is None:
                if self._compendium_cancelled():
                    return "aborted", None, dirty
                if self._card_click((center_x, center_y)):
                    frame2 = self._grab_checked(0.3)
                    if frame2 is not None and rec.cards_page_open(frame2):
                        detail2 = self._compendium_read_detail(frame2)
                        title2 = detail2.get("title") or ""
                        card2, _s2 = cc.match_misc_title(state, title2)
                        if card2 is not None:
                            card, detail, frame, title = card2, detail2, frame2, title2
            if card is None:
                fid = diag.trace_frame(frame, "Misc 标题匹配失败")
                diag.trace_event("result", stage="compendium_slot", ok=False,
                                 reason="misc_title_unmatched",
                                 category=block["name"], row=row + 1,
                                 col=col + 1, read=title, frame=fid)
                shot = rec.save_shot(frame, "card_compendium_fail", force=True,
                                     detail={"reason": "misc_title_unmatched",
                                             "row": row, "col": col, "read": title})
                self._log("卡牌图鉴：Misc 槽位（行 %d 列 %d）标题「%s」匹配不到卡表，保留旧记录 ｜ 截图：%s"
                          % (row + 1, col + 1, title, shot or "（未保存）"))
                return "error", None, dirty
            exp = slot_to_card.get((block["name"], slot_index))
            if ctx["collect"] and not dirty and exp is not None and exp is not card:
                dirty = True
                self._log("卡牌图鉴：Misc 槽位顺序与上次记录不一致（槽位 %d 上次是 %s，本次是 %s），"
                          "后续槽位改为逐个点击核对" % (slot_index + 1, exp["name"], card["name"]))
            card["slot"] = int(slot_index)

        key = cc.card_key(card["category"], card["name"])
        base = ctx["old_vals"].get(key) if ctx["collect"] and ctx["old_vals"] is not None else None
        if base is None and ctx["collect"]:
            base = ctx["old_values_before"].get(key)
        combine = self._compendium_combine_card(card, detail, frame, center_x, top)
        if combine is not None and not combine.get("ok"):
            reason = combine.get("reason") or "合成失败"
            fail_frame = combine.get("frame")
            if fail_frame is None:
                fail_frame = frame
            fid = diag.trace_frame(fail_frame, "卡牌合成失败现场")
            diag.trace_event("result", stage="compendium_slot", ok=False,
                             reason="combine_failed", category=card["category"],
                             name=card["name"], why=reason, frame=fid)
            shot = rec.save_shot(fail_frame, "card_compendium_fail", force=True,
                                 detail={"reason": "combine",
                                         "category": card["category"],
                                         "name": card["name"],
                                         "why": reason})
            self._log("卡牌图鉴：%s %s 合成失败：%s ｜ 截图：%s"
                      % (card["category"], card["name"], reason,
                         shot or "（未保存）"))
            cc.apply_live_detail(card, detail, ts)
            ctx["checked"] += 1
            self._compendium_record_change(ctx, card, base, frame)
            if fail_frame is not None and rec.card_overlay_state(fail_frame):
                raise CompendiumAbort("合成失败后仍停留在合成页/动画页")
            return "error", card, dirty
        combined = combine is not None
        if combined:
            detail = combine["detail"]
            if combine.get("frame") is not None:
                frame = combine["frame"]
        cc.apply_live_detail(card, detail, ts)
        ctx["checked"] += 1
        if combined:
            self._log("卡牌图鉴：%s %s 合成完成，实机复核通过，记录更新为 %s"
                      % (card["category"], card["name"], cc.card_value_text(card)))
        if card.get("status") == cc.STATUS_UNKNOWN:
            fid = diag.trace_frame(frame, "卡牌详情读数不完整")
            diag.trace_event("result", stage="compendium_slot", ok=False,
                             reason="detail_incomplete",
                             category=card["category"], name=card["name"],
                             frame=fid)
            shot = rec.save_shot(frame, "card_compendium_fail", force=True,
                                 detail={"reason": "detail_incomplete",
                                         "category": card["category"],
                                         "name": card["name"],
                                         "detail": {k: detail.get(k) for k in (
                                             "title", "progress_text", "action_text")}})
            self._log("卡牌图鉴：%s %s 详情读数不完整（进度空、按钮未识别），标记待核对 ｜ 截图：%s"
                      % (card["category"], card["name"], shot or "（未保存）"))
        self._compendium_record_change(ctx, card, base, frame)
        return "updated", card, dirty

    # ---------- 主核对流程

    def _run_compendium_check(self, request):
        started_dt = datetime.now().astimezone()
        started_at = cc.now_iso(started_dt)
        t0 = time.monotonic()
        req_mode = request.get("mode") or "auto"
        trigger = request.get("trigger") or "manual"
        self._compendium_cancel.clear()

        old_state, load_err = cc.load_compendium()
        if load_err:
            tag = "schema" if "schema" in load_err else "corrupt"
            backup = cc.archive_bad_compendium(tag=tag)
            diag.trace_event("read", stage="compendium_state", ok=False,
                             error=load_err, backup=backup or "")
            self._log("卡牌图鉴：%s；旧文件备份到 %s，本次改为全量核对"
                      % (load_err, backup or "（备份失败）"))
            old_state = None
        sig = cc.catalog_signature()
        need_full = (req_mode == "full" or old_state is None
                     or not old_state.get("initialized")
                     or old_state.get("catalog_signature") != sig)
        full = bool(need_full)
        mode = "full" if full else "incremental"
        if full:
            state = cc.new_state(now=started_dt)
        else:
            state = old_state

        collect = bool(old_state and old_state.get("initialized"))
        old_vals = cc.snapshot_values(old_state) if collect else None
        old_text = {cc.card_key(c["category"], c["name"]): cc.card_value_text(c)
                    for c in (old_state or {}).get("cards") or []} if collect else {}

        layout = category_layout()
        fixed_slots = {}
        misc_slots = {}
        for card in state["cards"]:
            if card.get("dynamic"):
                if isinstance(card.get("slot"), int) and card["slot"] >= 0:
                    misc_slots[(card["category"], card["slot"])] = card
            elif isinstance(card.get("slot"), int) and card["slot"] >= 0:
                fixed_slots[(card["category"], card["slot"])] = card
        total = 0
        for block in layout:
            cname = block["name"]
            for idx in range(block["count"]):
                if block["dynamic"]:
                    skip = False
                    if not full:
                        exp = misc_slots.get((cname, idx))
                        skip = exp is not None and exp.get("status") == cc.STATUS_MAXED
                    if not skip:
                        total += 1
                else:
                    card = fixed_slots.get((cname, idx))
                    if full or (card is not None and card.get("status") != cc.STATUS_MAXED):
                        total += 1
        skipped_maxed = 0 if full else sum(
            1 for c in state["cards"]
            if c.get("status") == cc.STATUS_MAXED and not c.get("unlisted"))

        ctx = {
            "ts": started_at, "full": full, "collect": collect,
            "old_vals": old_vals, "old_text": old_text,
            "old_values_before": {cc.card_key(c["category"], c["name"]): cc.card_values(c)
                                  for c in cc.clone_cards(state)},
            "changes": [], "checked": 0, "errors": 0, "done": 0, "total": total,
        }
        result = "error"
        error = ""
        opened = False
        orig_hide = None
        self._state_update(phase="tool_card_compendium", current_name="",
                           current_branch="", step_index=0, step_total=0,
                           step_label="", tool_name=TOOL_CARD_COMPENDIUM,
                           tool_running=True, tool_index=0, tool_total=total,
                           tool_label="准备打开 Cards")
        self._log("卡牌图鉴实机核对开始：%s（%s），计划核对 %d 个槽位，跳过满级 %d 张"
                  % ("全量" if full else "增量", trigger, total, skipped_maxed))
        diag.trace_event("step", stage="compendium_check", mode=mode,
                         trigger=trigger, total=total,
                         skipped_maxed=skipped_maxed)
        try:
            if not self._compendium_open_cards():
                raise CompendiumAbort("打不开 Cards 网格页")
            opened = True
            ok, orig_hide = self._compendium_ensure_hide_off()
            if not ok:
                raise CompendiumAbort("无法确认/关闭隐藏开关")
            self._state_update(tool_label="开始逐槽核对")
            for block in layout:
                if self._stop_flag.is_set() or self._compendium_cancel.is_set():
                    raise CompendiumAbort("")
                cname = block["name"]
                rows = block["rows"]
                count = block["count"]
                if rows <= 0:
                    continue
                diag.trace_event("step", stage="compendium_block",
                                 category=cname, rows=rows, count=count)
                bands = [(0, rows - 1)] if rows <= 6 else [(0, 5), (6, rows - 1)]
                dirty = False
                for r0, r1 in bands:
                    # 本期是否有点击任务（增量跳过已满级固定槽位 / Misc 旧槽位映射的满级）
                    has_work = False
                    for row in range(r0, r1 + 1):
                        row_count = min(9, count - 9 * row)
                        for col in range(row_count):
                            idx = row * 9 + col
                            if block["dynamic"]:
                                if full:
                                    has_work = True
                                elif dirty:
                                    has_work = True
                                else:
                                    exp = misc_slots.get((cname, idx))
                                    if exp is None or exp.get("status") != cc.STATUS_MAXED:
                                        has_work = True
                            else:
                                card = fixed_slots.get((cname, idx))
                                if card is not None and (
                                        full or card.get("status") != cc.STATUS_MAXED):
                                    has_work = True
                            if has_work:
                                break
                        if has_work:
                            break
                    if not has_work:
                        continue
                    aligned = self._compendium_align_band(block, r0, r1)
                    if aligned is None:
                        raise CompendiumAbort("分类 %s 第 %d~%d 行对齐失败" % (cname, r0 + 1, r1 + 1))
                    offset, _frame = aligned
                    header_y = block["top"] - offset
                    for row in range(r0, r1 + 1):
                        row_count = min(9, count - 9 * row)
                        for col in range(row_count):
                            idx = row * 9 + col
                            expected = None
                            if block["dynamic"]:
                                if not full and not dirty:
                                    exp = misc_slots.get((cname, idx))
                                    if exp is not None and exp.get("status") == cc.STATUS_MAXED:
                                        continue
                            else:
                                expected = fixed_slots.get((cname, idx))
                                if expected is None:
                                    continue
                                if not full and expected.get("status") == cc.STATUS_MAXED:
                                    continue
                            if self._stop_flag.is_set() or self._compendium_cancel.is_set():
                                raise CompendiumAbort("")
                            top = int(round(header_y + CARD_COMBINE_ROW_TOP_OFFSET
                                            + CARD_COMBINE_ROW_STEP * row))
                            if (top < CARD_COMBINE_GRID_Y[0] - _BAND_EDGE_TOL
                                    or top + CARD_COMBINE_SLOT_H > CARD_COMBINE_GRID_Y[1] + _BAND_EDGE_TOL):
                                raise CompendiumAbort(
                                    "分类 %s 行 %d 槽位越出网格（%d..%d）"
                                    % (cname, row + 1, top, top + CARD_COMBINE_SLOT_H))
                            label_name = expected["name"] if expected is not None else (
                                (misc_slots.get((cname, idx)) or {}).get("name")
                                or "槽位 %d" % (idx + 1))
                            self._state_update(
                                tool_index=min(total, ctx["done"] + 1),
                                tool_total=total,
                                tool_label="%s · %s" % (cname, label_name))
                            status, matched, dirty = self._compendium_probe_slot(
                                ctx, state, block, idx, row, col, top, expected,
                                misc_slots, dirty)
                            if status == "aborted":
                                raise CompendiumAbort("")
                            ctx["done"] += 1
                            if status == "error":
                                ctx["errors"] += 1
                            self._state_update(tool_index=min(ctx["done"], total))
                diag.trace_event("result", stage="compendium_block",
                                 ok=True, category=cname,
                                 checked=ctx["checked"], errors=ctx["errors"])
                # 全量核对结束：Misc 未在可见槽位出现的 4 张未解锁卡记未拥有
                if block["dynamic"] and full:
                    for card in state["cards"]:
                        if (card.get("category") == cname and card.get("unlisted")
                                and card.get("status") == cc.STATUS_UNKNOWN):
                            cc.mark_live_unowned(card, started_at, note=cc.NOTE_LOCKED_MISC)
            result = "ok"
        except CompendiumAbort as exc:
            msg = str(exc or "")
            if self._stop_flag.is_set() or self._compendium_cancel.is_set():
                result = "stopped"
                error = ""
                self._log("卡牌图鉴实机核对已中止（%s），已核对结果保留"
                          % ("停止引擎" if self._stop_flag.is_set() else "用户停止核对"))
            else:
                result = "error"
                error = msg or "核对中止"
                self._log("卡牌图鉴实机核对中止：%s" % error)
        except Exception as exc:
            result = "error"
            error = "异常：%s" % exc
            self._log("卡牌图鉴实机核对异常：%s" % exc)
        finally:
            if orig_hide is not None:
                restored = self._compendium_restore_hide(orig_hide)
                if not restored:
                    self._log("卡牌图鉴：隐藏开关恢复校验未通过（原 unowned=%s maxed=%s），请留意游戏设置"
                              % (orig_hide.get("unowned"), orig_hide.get("maxed")))
                elif orig_hide.get("touched"):
                    self._log("卡牌图鉴：隐藏开关已恢复原状态")
            if opened:
                closed = self._compendium_close_cards_raw()
                if closed:
                    self._log("卡牌图鉴：已退出 Cards 并回到主界面")
                else:
                    self._log("卡牌图鉴：收尾时未能确认回到主界面")

        # 结果落盘：成功才置 initialized=True；中断/失败保留已核对记录与旧值
        if result == "ok":
            state["initialized"] = True
        state["catalog_signature"] = sig
        finished_dt = datetime.now().astimezone()
        finished_at = cc.now_iso(finished_dt)
        record = cc.make_check_record(
            mode=mode, trigger=trigger, started_at=started_at,
            finished_at=finished_at, result=result,
            checked=ctx["checked"], skipped_maxed=skipped_maxed,
            changes=ctx["changes"], duration_sec=time.monotonic() - t0,
            error=error, errors=ctx["errors"])
        state["last_live_check"] = record
        state["updated_at"] = finished_at
        try:
            cc.save_compendium(state)
        except Exception as exc:
            self._log("卡牌图鉴写盘失败：%s" % exc)
        self._state_update(tool_index=total, tool_total=total, tool_label="")
        dur = record["duration_sec"]
        diag.trace_event("result", stage="compendium_check",
                         ok=(result == "ok"), result=result, mode=mode,
                         trigger=trigger, checked=ctx["checked"],
                         skipped_maxed=skipped_maxed,
                         changes=len(ctx["changes"]), errors=ctx["errors"],
                         duration_sec=round(dur, 1), error=error)
        if result == "ok":
            self._log("卡牌图鉴实机核对完成：核对 %d 张，跳过满级 %d 张，进度变化 %d 张，读数失败 %d 处，用时 %d 分 %.0f 秒"
                      % (ctx["checked"], skipped_maxed, len(ctx["changes"]),
                         ctx["errors"], int(dur // 60), dur % 60))
        else:
            self._log("卡牌图鉴实机核对结束（%s）：核对 %d 张，变化 %d 张，读数失败 %d 处，用时 %d 分 %.0f 秒"
                      % (result, ctx["checked"], len(ctx["changes"]),
                         ctx["errors"], int(dur // 60), dur % 60))
        self._recognizer.flush_font_ocr_summary("本次核对")
