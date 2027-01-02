# -*- coding: utf-8 -*-
"""Arcanist 脚本流程：读 Satchel Essence 数量并切到最少的一种。"""
from __future__ import annotations

import time

from ... import diag
from ...vision import ARCANIST_AWAY_DISMISS_POS, ARCANIST_AWAY_POPUP_TIMEOUT, ARCANIST_AWAY_POPUP_TRIES, ARCANIST_ENTRY_POS, ARCANIST_ESSENCE_TAB_POS, ARCANIST_LEFT_POS, ARCANIST_MENU_POS, ARCANIST_RIGHT_POS, ARCANIST_SATCHEL_POS, ESSENCE_BATTLE_POLL, ESSENCE_BATTLE_WAIT_RATIO, ESSENCE_BATTLE_WAIT_TIMEOUT, ESSENCE_NAMES

_NAV_TRIES = 2
_ESSENCE_TAB_TRIES = 3
_ESSENCE_TAB_TIMEOUT = 2.5
_MENU_TIMEOUT = 1.2
_PAGE_TIMEOUT = 1.5
_SATCHEL_TIMEOUT = 1.5


class ArcanistScriptMixin:
    """Arcanist 脚本流程：读 Satchel Essence 数量并切到最少的一种。"""

    def _arcanist_click(self, pos):
        """点固定坐标不等待；失败返回 False。"""
        x, y = self._scale_point(pos)
        return self._click(x, y)

    def _wait_arcanist_battle(self, name):
        """需要切换前检查当前战斗：血量低于 30% 才等 Respawn 出现，否则直接切。

        返回 True 表示可以继续切换；False 表示被打断或等待超时放弃
        （超时已退回主界面）。
        """
        frame = self._grab_checked(0.3)
        state, ratio, raw = self._recognizer.read_essence_battle(frame)
        for _ in range(2):
            if state is not None:
                break
            if not self._sleep(ESSENCE_BATTLE_POLL):
                return False
            frame = self._grab_checked(0.3)
            state, ratio, raw = self._recognizer.read_essence_battle(frame)
        diag.trace_event("read", stage="battle", state=state or "",
                         ratio=ratio, raw=raw or "")
        if state == "respawn":
            return True
        if state is None:
            detail = {"stage": "检查当前战斗", "expected_page": "arcanist",
                      "raw": raw or "", "state": ""}
            shot = self._recognizer.save_shot(
                frame, "Arcanist battle fail", force=True, detail=detail)
            self._log("%s 战斗状态识别失败（读到「%s」），不等待直接切换 ｜ 截图：%s"
                      % (name, raw or "空", shot or "（未保存）"))
            return True
        if ratio is None or ratio >= ESSENCE_BATTLE_WAIT_RATIO:
            if ratio is None:
                detail = {"stage": "检查当前战斗", "expected_page": "arcanist",
                          "raw": raw or "", "state": state}
                shot = self._recognizer.save_shot(
                    frame, "Arcanist battle ratio fail", force=True, detail=detail)
                self._log("%s 血量读数解析失败（读到「%s」），不等待直接切换 ｜ 截图：%s"
                          % (name, raw or "空", shot or "（未保存）"))
            else:
                self._log("%s 当前血量 %d%%（≥30%%），不等待直接切换"
                          % (name, int(round(ratio * 100))))
            return True
        self._log("%s 当前血量 %d%%（<30%%），等待战斗结束"
                  % (name, int(round(ratio * 100))))
        deadline = time.monotonic() + ESSENCE_BATTLE_WAIT_TIMEOUT
        while time.monotonic() < deadline:
            if not self._sleep(ESSENCE_BATTLE_POLL):
                return False
            state, ratio, raw = self._recognizer.read_essence_battle(
                self._grab_checked(0.3))
            if state == "respawn":
                self._log("%s 战斗已结束（%s），继续切换"
                          % (name, raw or "Respawn"))
                return True
        self._log("%s 等待战斗结束超时（%d 秒），本次不调整"
                  % (name, int(ESSENCE_BATTLE_WAIT_TIMEOUT)))
        self._back_to_main(quiet=True)
        return False

    def _arcanist_dismiss_away_popup(self, name):
        """进入 Arcanist 页后点掉 `While you were away` 挂机收益弹窗，避免遮挡后续读数。"""
        def _popup(frame):
            return True if (frame is not None
                            and self._recognizer.arcanist_away_popup_visible(frame)) else None

        def _gone(frame):
            return True if (frame is not None
                            and not self._recognizer.arcanist_away_popup_visible(frame)) else None

        for _ in range(ARCANIST_AWAY_POPUP_TRIES):
            got, pframe = self._poll_frame(_popup, ARCANIST_AWAY_POPUP_TIMEOUT)
            if got is None:
                diag.trace_event("popup", stage="check", present=False)
                return True
            fid = diag.trace_frame(pframe, "挂机收益弹窗")
            diag.trace_event("popup", stage="detected", present=True, frame=fid)
            if not self._arcanist_click(ARCANIST_AWAY_DISMISS_POS):
                return False
            if not self._recovery.guard_foreground(name):
                return False
            gone, gframe = self._poll_frame(_gone, ARCANIST_AWAY_POPUP_TIMEOUT)
            if gone is not None:
                fid = diag.trace_frame(gframe, "弹窗已点掉")
                diag.trace_event("popup", stage="cleared", present=False, frame=fid)
                self._log("%s 已点掉挂机收益弹窗（While you were away）" % name)
                return True
            diag.trace_event("popup", stage="still_visible", present=True)
        self._log("%s 挂机收益弹窗（While you were away）点按 %d 次仍未消失，本次跳过"
                  % (name, ARCANIST_AWAY_POPUP_TRIES))
        return False

    def _arcanist_record_page(self, stage, frame, attempt=None):
        """记录一次页面校验结果，返回识别器读到的指标。"""
        info = self._recognizer.arcanist_page_info(frame)
        fields = {
            "stage": stage, "ok": bool(info.get("is_page")),
            "page_state": (self._page_state_of(frame)
                           if frame is not None else "无画面"),
            "menu_red": info.get("menu_red"),
            "satchel_orange": info.get("satchel_orange"),
            "satchel_red": info.get("satchel_red"),
            "satchel_open": info.get("satchel_open"),
            "attempt": attempt,
        }
        diag.trace_event("page", **fields)
        return info

    def _arcanist_enter_page(self, name):
        """从主界面进入 Arcanist 页：点菜单→点入口→页面校验，没进页就退回重试。"""
        last_frame = None
        last_info = {}
        last_stage = "打开底部菜单"
        last_state = "无画面"
        for attempt in range(1, _NAV_TRIES + 1):
            diag.trace_event("step", stage="enter_arcanist", attempt=attempt)
            if not self._arcanist_click(ARCANIST_MENU_POS):
                return False
            menu, mframe = self._poll_frame(
                lambda f: True if (f is not None
                                   and self._page_state_of(f) != "main") else None,
                _MENU_TIMEOUT)
            if menu is None or mframe is None:
                last_frame = mframe
                last_stage = "打开底部菜单"
                last_state = (self._page_state_of(mframe)
                              if mframe is not None else "无画面")
                last_info = self._recognizer.arcanist_page_info(mframe)
                diag.trace_event("page", stage="menu_open", ok=False,
                                 attempt=attempt, page_state=last_state)
                if not self._back_to_main(quiet=True):
                    return False
                continue
            diag.trace_event("page", stage="menu_open", ok=True,
                             attempt=attempt, page_state="menu")
            fid = diag.trace_frame(mframe, "底部菜单页")
            diag.trace_event("frame", stage="menu_open", frame=fid)
            if not self._sleep(0.3):
                return False
            if not self._arcanist_click(ARCANIST_ENTRY_POS):
                return False
            ok, frame = self._poll_frame(
                lambda f: True if (f is not None
                                   and self._recognizer.arcanist_page_visible(f)) else None,
                _PAGE_TIMEOUT)
            if ok is not None:
                self._arcanist_record_page("enter_arcanist", frame, attempt)
                fid = diag.trace_frame(frame, "进入 Arcanist")
                diag.trace_event("frame", stage="enter_arcanist", frame=fid)
                if not self._recovery.guard_foreground(name):
                    return False
                return True
            last_frame = frame
            last_stage = "进入 Arcanist 页"
            last_state = (self._page_state_of(frame)
                          if frame is not None else "无画面")
            last_info = self._arcanist_record_page(
                "enter_arcanist", frame, attempt)
            if attempt < _NAV_TRIES:
                self._log("%s 进入 Arcanist 未成功（当前 %s），重试"
                          % (name, last_state))
            if not self._back_to_main(quiet=True):
                return False
        detail = {
            "stage": last_stage, "expected_page": "arcanist",
            "page_state": last_state, "attempts": _NAV_TRIES,
            "menu_red": last_info.get("menu_red"),
            "satchel_orange": last_info.get("satchel_orange"),
            "satchel_red": last_info.get("satchel_red"),
        }
        diag.trace_event("result", success=False, action="enter_fail",
                         attempts=_NAV_TRIES, page_state=last_state)
        shot = self._recognizer.save_shot(
            last_frame, "Arcanist nav fail", force=True, detail=detail)
        self._log("%s 进入 Arcanist 连续 %d 次失败（当前 %s），本次跳过 ｜ 截图：%s"
                  % (name, _NAV_TRIES, last_state, shot or "（未保存）"))
        return False

    def _arcanist_open_satchel(self, name):
        """点 Satchel 并校验弹层已打开（按钮选中态）；失败重试一次，仍失败留痕返回 None。"""
        last_frame = None
        last_info = {}
        for attempt in range(1, _NAV_TRIES + 1):
            diag.trace_event("step", stage="open_satchel", attempt=attempt)
            if not self._arcanist_click(ARCANIST_SATCHEL_POS):
                return None
            ok, frame = self._poll_frame(
                lambda f: True if (f is not None
                                   and self._recognizer.arcanist_satchel_open(f)) else None,
                _SATCHEL_TIMEOUT)
            if ok is not None:
                self._arcanist_record_page("satchel_open", frame, attempt)
                fid = diag.trace_frame(frame, "Satchel 弹层打开")
                diag.trace_event("frame", stage="satchel_open", frame=fid)
                return frame
            last_frame = frame
            last_info = self._arcanist_record_page(
                "satchel_open", frame, attempt)
            if attempt < _NAV_TRIES:
                self._log("%s 点 Satchel 后弹层未打开，重试" % name)
        detail = {
            "stage": "打开 Satchel 弹层", "expected_page": "arcanist",
            "expected_satchel_open": True,
            "page_state": (self._page_state_of(last_frame)
                           if last_frame is not None else "无画面"),
            "attempts": _NAV_TRIES,
            "menu_red": last_info.get("menu_red"),
            "satchel_orange": last_info.get("satchel_orange"),
            "satchel_red": last_info.get("satchel_red"),
        }
        diag.trace_event("result", success=False, action="satchel_open_fail",
                         attempts=_NAV_TRIES)
        shot = self._recognizer.save_shot(
            last_frame, "Arcanist satchel open fail", force=True, detail=detail)
        self._log("%s Satchel 弹层连续 %d 次未打开（Satchel 按钮红占比 %.2f），本次跳过 ｜ 截图：%s"
                  % (name, _NAV_TRIES, float(last_info.get("satchel_red") or 0.0),
                     shot or "（未保存）"))
        return None

    def _arcanist_close_satchel(self, name):
        """再点 Satchel 收起弹层并校验按钮恢复未选中态；失败重试一次。"""
        last_frame = None
        last_info = {}
        for attempt in range(1, _NAV_TRIES + 1):
            diag.trace_event("step", stage="close_satchel", attempt=attempt)
            if not self._arcanist_click(ARCANIST_SATCHEL_POS):
                return False
            ok, frame = self._poll_frame(
                lambda f: True if (f is not None
                                   and not self._recognizer.arcanist_satchel_open(f)
                                   and self._recognizer.arcanist_page_visible(f)) else None,
                _SATCHEL_TIMEOUT)
            if ok is not None:
                self._arcanist_record_page("satchel_close", frame, attempt)
                return True
            last_frame = frame
            last_info = self._arcanist_record_page("satchel_close", frame, attempt)
            if attempt < _NAV_TRIES:
                self._log("%s 点 Satchel 后弹层未收起，重试" % name)
        detail = {
            "stage": "收起 Satchel 弹层", "expected_page": "arcanist",
            "expected_satchel_open": False,
            "page_state": (self._page_state_of(last_frame)
                           if last_frame is not None else "无画面"),
            "attempts": _NAV_TRIES,
            "menu_red": last_info.get("menu_red"),
            "satchel_orange": last_info.get("satchel_orange"),
            "satchel_red": last_info.get("satchel_red"),
        }
        diag.trace_event("result", success=False, action="satchel_close_fail",
                         attempts=_NAV_TRIES)
        shot = self._recognizer.save_shot(
            last_frame, "Arcanist satchel close fail", force=True, detail=detail)
        self._log("%s Satchel 弹层连续 %d 次未收起，本次跳过 ｜ 截图：%s"
                  % (name, _NAV_TRIES, shot or "（未保存）"))
        return False

    def _run_arcanist_essence(self, name, item):
        """Arcanist 脚本：读 Satchel Essence 数量 → 切到最少的一种并复核 → 回主界面。"""
        self._note_gap("Arcanist", "本次跳过")
        if not self._recovery.guard_foreground(name):
            return False
        self._state_update(step_total=6, step_index=1, step_label="进入 Arcanist 页")
        if not self._arcanist_enter_page(name):
            return False
        if not self._arcanist_dismiss_away_popup(name):
            self._back_to_main(quiet=True)
            return False
        self._state_update(step_index=2, step_label="读取 Satchel")
        if self._arcanist_open_satchel(name) is None:
            self._back_to_main(quiet=True)
            return False
        def _full_satchel(frame):
            got = self._recognizer.read_essence_satchel(frame)
            return got if got and all(v is not None for _, _, v in got) else None

        rows, frame = self._poll_frame(_full_satchel, 3.0)
        if self._stop_flag.is_set():
            return False
        if not rows:
            rows = (self._recognizer.read_essence_satchel(frame)
                    if frame is not None else [])
        if not rows:
            info = self._recognizer.arcanist_page_info(frame)
            detail = {
                "stage": "读取 Satchel", "expected_page": "arcanist",
                "expected_satchel_open": True,
                "page_state": (self._page_state_of(frame)
                               if frame is not None else "无画面"),
                "menu_red": info.get("menu_red"),
                "satchel_orange": info.get("satchel_orange"),
                "satchel_red": info.get("satchel_red"),
                "satchel_open": info.get("satchel_open"),
            }
            diag.trace_event("result", success=False, action="satchel_empty")
            shot = self._recognizer.save_shot(
                frame, "Arcanist satchel fail", force=True, detail=detail)
            self._log("%s 未读到 Satchel 里的已解锁 Essence，本次跳过 ｜ 截图：%s"
                      % (name, shot or "（未保存）"))
            self._back_to_main(quiet=True)
            return False
        labels = []
        unread = []
        rows_detail = []
        for idx, raw, value in rows:
            label = ESSENCE_NAMES[idx] if idx < len(ESSENCE_NAMES) else str(idx)
            rows_detail.append({"idx": idx, "name": label,
                                "raw": raw or "", "value": value})
            if value is None:
                unread.append("%s(%s)" % (label, raw or "空"))
            else:
                labels.append("%s=%s" % (label, raw or value))
        diag.trace_event("read", stage="satchel", rows=rows_detail)
        if unread:
            info = self._recognizer.arcanist_page_info(frame)
            detail = {
                "stage": "读取 Satchel", "expected_page": "arcanist",
                "expected_satchel_open": True,
                "unread": unread, "rows": rows_detail,
                "page_state": (self._page_state_of(frame)
                               if frame is not None else "无画面"),
                "menu_red": info.get("menu_red"),
                "satchel_orange": info.get("satchel_orange"),
                "satchel_red": info.get("satchel_red"),
                "satchel_open": info.get("satchel_open"),
            }
            diag.trace_event("result", success=False, action="satchel_unread",
                             unread=unread)
            shot = self._recognizer.save_shot(
                frame, "Arcanist satchel unread", force=True, detail=detail)
            self._log("%s 读数失败：%s；本次不调整，直接返回 ｜ 截图：%s"
                      % (name, "、".join(unread), shot or "（未保存）"))
            self._back_to_main(quiet=True)
            return False
        self._log("%s 背包读数：%s" % (name, "，".join(labels)))
        best_idx, best_raw, best_value = rows[0]
        for idx, raw, value in rows[1:]:
            if value < best_value:
                best_idx, best_raw, best_value = idx, raw, value
        target_name = (ESSENCE_NAMES[best_idx]
                       if best_idx < len(ESSENCE_NAMES) else str(best_idx))

        # 收起 Satchel，切到 Essence 子页（保持零等待：点后立即校验，失败再重按重试）
        self._state_update(step_index=3, step_label="切到 Essence 子页")
        if not self._arcanist_close_satchel(name):
            diag.trace_event("result", success=False, action="satchel_close_fail")
            self._back_to_main(quiet=True)
            return False

        def _current_icon(frame):
            idx, text = self._recognizer.read_essence_current(frame)
            return (idx, text) if idx is not None else None

        cur_idx, cur_text = None, ""
        last_frame = None
        tab_attempts = 0
        for attempt in range(1, _ESSENCE_TAB_TRIES + 1):
            tab_attempts = attempt
            diag.trace_event("step", stage="essence_tab", attempt=attempt)
            if not self._arcanist_click(ARCANIST_ESSENCE_TAB_POS):
                diag.trace_event("result", success=False, action="essence_tab_fail",
                                 reason="click_failed", attempts=attempt)
                return False
            if not self._recovery.guard_foreground(name):
                diag.trace_event("result", success=False, action="essence_tab_fail",
                                 reason="foreground_lost", attempts=attempt)
                return False
            if not self._arcanist_dismiss_away_popup(name):
                diag.trace_event("result", success=False, action="essence_tab_fail",
                                 reason="away_popup", attempts=attempt)
                self._back_to_main(quiet=True)
                return False
            got, frame = self._poll_frame(_current_icon, _ESSENCE_TAB_TIMEOUT)
            if frame is not None:
                last_frame = frame
            if got is not None:
                cur_idx, cur_text = got
                diag.trace_event("read", stage="current_icon", idx=cur_idx,
                                 text=cur_text or "", attempt=attempt)
                break
            cur_idx, cur_text = None, ""
            if frame is not None:
                cur_idx, cur_text = self._recognizer.read_essence_current(frame)
            diag.trace_event("read", stage="current_icon", idx=cur_idx,
                             text=cur_text or "", attempt=attempt)
            if attempt < _ESSENCE_TAB_TRIES:
                diag.trace_event("retry", stage="essence_tab", attempt=attempt,
                                 reason="icon_unread", text=cur_text or "")
        if cur_idx is None:
            frame = last_frame
            info = self._recognizer.arcanist_page_info(frame)
            detail = {
                "stage": "切换到 Essence 子页并读取当前种类图标",
                "expected_page": "arcanist",
                "attempts": tab_attempts,
                "page_state": (self._page_state_of(frame)
                               if frame is not None else "无画面"),
                "raw": cur_text or "",
                "menu_red": info.get("menu_red"),
                "satchel_orange": info.get("satchel_orange"),
                "satchel_red": info.get("satchel_red"),
            }
            diag.trace_event("result", success=False, action="essence_tab_fail",
                             reason="icon_unread", attempts=tab_attempts,
                             text=cur_text or "",
                             page_state=detail["page_state"])
            shot = self._recognizer.save_shot(
                frame, "Arcanist icon fail", force=True, detail=detail)
            self._log("%s 点 Essence 子页 %d 次仍读不到当前种类图标（%s），本次不调整 ｜ 截图：%s"
                      % (name, tab_attempts, cur_text or "空", shot or "（未保存）"))
            self._back_to_main(quiet=True)
            return False
        cur_name = (ESSENCE_NAMES[cur_idx]
                    if cur_idx < len(ESSENCE_NAMES) else str(cur_idx))
        if cur_idx == best_idx:
            self._note_gap("Arcanist", "保持 %s" % cur_name)
            self._log("%s 当前已是数量最少的 %s（%s），保持不变"
                      % (name, cur_name, best_raw or best_value))
            self._state_update(step_index=6, step_label="复核并返回主界面")
            diag.trace_event("result", success=True, action="keep",
                             current=cur_name, target=target_name)
            self._back_to_main(quiet=True)
            return True

        self._state_update(step_index=4, step_label="检查当前战斗")
        if not self._wait_arcanist_battle(name):
            return False
        self._state_update(step_index=5, step_label="切换目标 Essence")
        direction = ARCANIST_RIGHT_POS if best_idx > cur_idx else ARCANIST_LEFT_POS
        dir_name = "右" if best_idx > cur_idx else "左"
        attempts = 0
        while cur_idx != best_idx and attempts < 5:
            if not self._recovery.guard_foreground(name):
                return False
            before = cur_idx
            if not self._arcanist_click(direction):
                return False
            attempts += 1
            def _moved_icon(frame, before=before):
                idx, text = self._recognizer.read_essence_current(frame)
                return (idx, text) if idx is not None and idx != before else None

            got, frame = self._poll_frame(_moved_icon, 2.0)
            if got is not None:
                cur_idx, cur_text = got
            elif frame is not None:
                cur_idx, cur_text = self._recognizer.read_essence_current(frame)
            else:
                cur_idx, cur_text = None, ""
            if cur_idx is None:
                info = self._recognizer.arcanist_page_info(frame)
                detail = {
                    "stage": "切换目标 Essence", "expected_page": "arcanist",
                    "attempts": attempts, "direction": dir_name,
                    "current_before": before, "target": target_name,
                    "page_state": (self._page_state_of(frame)
                                   if frame is not None else "无画面"),
                    "raw": cur_text or "",
                    "menu_red": info.get("menu_red"),
                    "satchel_orange": info.get("satchel_orange"),
                    "satchel_red": info.get("satchel_red"),
                }
                diag.trace_event("result", success=False, action="switch_icon_fail",
                                 reason="icon_unread", attempts=attempts,
                                 direction=dir_name, current_before=before,
                                 target=target_name, text=cur_text or "")
                shot = self._recognizer.save_shot(
                    frame, "Arcanist icon fail", force=True, detail=detail)
                self._log("%s 第 %d 次点%s切换后左上图标识别失败（%s），停止切换 ｜ 截图：%s"
                          % (name, attempts, dir_name, cur_text or "空",
                             shot or "（未保存）"))
                self._back_to_main(quiet=True)
                return False
            got_name = (ESSENCE_NAMES[cur_idx]
                        if cur_idx < len(ESSENCE_NAMES) else str(cur_idx))
            diag.trace_event("switch", direction=dir_name, attempt=attempts,
                             before=before, after=cur_idx, target=best_idx,
                             icon_text=cur_text or "")
            self._log("%s 第 %d 次点%s切换 → 图标识别 %s"
                      % (name, attempts, dir_name, got_name))
            if ((best_idx > before and cur_idx > best_idx)
                    or (best_idx < before and cur_idx < best_idx)):
                diag.trace_event("result", success=False, action="switch_overshoot",
                                 attempts=attempts, direction=dir_name,
                                 current=cur_idx, before=before, target=target_name)
                self._log("%s 切换越过了目标 %s，停止" % (name, target_name))
                self._back_to_main(quiet=True)
                return False
        if cur_idx != best_idx:
            diag.trace_event("result", success=False, action="switch_exhausted",
                             attempts=attempts, current=cur_idx, target=best_idx)
            self._log("%s 切换 %d 次后仍未到 %s，本次不调整"
                      % (name, attempts, target_name))
            self._back_to_main(quiet=True)
            return False
        self._state_update(step_index=6, step_label="复核并返回主界面")
        self._note_gap("Arcanist", "%s→%s" % (cur_name, target_name))
        diag.trace_event("result", success=True, action="switch",
                         current=cur_name, target=target_name,
                         value=best_value, raw=best_raw or "")
        self._log("%s 已切换到数量最少的 %s（%s）"
                  % (name, target_name, best_raw or best_value))
        self._record_hits(name, 1)
        self._back_to_main(quiet=True)
        return True

    def _run_arcanist_action(self, name, item, last_run, done):
        # Arcanist 脚本：读 Satchel Essence 数量，切到最少的那一种
        last_run[name] = time.monotonic()
        self._run_arcanist_essence(name, item)
        return self._finish_action(name, done)
