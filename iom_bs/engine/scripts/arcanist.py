# -*- coding: utf-8 -*-
"""Arcanist 脚本流程：读 Satchel Essence 数量并切到最少的一种。"""
from __future__ import annotations

import time

from ...vision import ARCANIST_AWAY_DISMISS_POS, ARCANIST_AWAY_POPUP_TIMEOUT, ARCANIST_AWAY_POPUP_TRIES, ARCANIST_ENTRY_POS, ARCANIST_ESSENCE_TAB_POS, ARCANIST_LEFT_POS, ARCANIST_MENU_POS, ARCANIST_RIGHT_POS, ARCANIST_SATCHEL_POS, ESSENCE_BATTLE_POLL, ESSENCE_BATTLE_WAIT_RATIO, ESSENCE_BATTLE_WAIT_TIMEOUT, ESSENCE_NAMES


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
        if state == "respawn":
            return True
        if state is None:
            shot = self._recognizer.save_shot(
                frame, "Arcanist battle fail", force=True)
            self._log("%s 战斗状态识别失败（读到「%s」），不等待直接切换 ｜ 截图：%s"
                      % (name, raw or "空", shot or "（未保存）"))
            return True
        if ratio is None or ratio >= ESSENCE_BATTLE_WAIT_RATIO:
            if ratio is None:
                shot = self._recognizer.save_shot(
                    frame, "Arcanist battle ratio fail", force=True)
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
            got, _ = self._poll_frame(_popup, ARCANIST_AWAY_POPUP_TIMEOUT)
            if got is None:
                return True
            if not self._arcanist_click(ARCANIST_AWAY_DISMISS_POS):
                return False
            if not self._recovery.guard_foreground(name):
                return False
            gone, _ = self._poll_frame(_gone, ARCANIST_AWAY_POPUP_TIMEOUT)
            if gone is not None:
                self._log("%s 已点掉挂机收益弹窗（While you were away）" % name)
                return True
        self._log("%s 挂机收益弹窗（While you were away）点按 %d 次仍未消失，本次跳过"
                  % (name, ARCANIST_AWAY_POPUP_TRIES))
        return False

    def _run_arcanist_essence(self, name, item):
        """Arcanist 脚本：读 Satchel Essence 数量 → 切到最少的一种并复核 → 回主界面。"""
        self._note_gap("Arcanist", "本次跳过")
        if not self._recovery.guard_foreground(name):
            return False
        self._state_update(step_total=6, step_index=1, step_label="打开奥术背包")
        if not self._arcanist_click(ARCANIST_MENU_POS):
            return False
        if not self._recovery.guard_foreground(name):
            return False
        if not self._arcanist_click(ARCANIST_ENTRY_POS):
            return False
        if not self._recovery.guard_foreground(name):
            return False
        if not self._arcanist_dismiss_away_popup(name):
            self._back_to_main(quiet=True)
            return False
        if not self._arcanist_click(ARCANIST_SATCHEL_POS):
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
            shot = self._recognizer.save_shot(
                frame, "Arcanist satchel fail", force=True)
            self._log("%s 未读到 Satchel 里的已解锁 Essence，本次跳过 ｜ 截图：%s"
                      % (name, shot or "（未保存）"))
            self._back_to_main(quiet=True)
            return False
        labels = []
        unread = []
        for idx, raw, value in rows:
            label = ESSENCE_NAMES[idx] if idx < len(ESSENCE_NAMES) else str(idx)
            if value is None:
                unread.append("%s(%s)" % (label, raw or "空"))
            else:
                labels.append("%s=%s" % (label, raw or value))
        if unread:
            shot = self._recognizer.save_shot(
                frame, "Arcanist satchel unread", force=True)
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

        # 收起 Satchel，切到 Essence 子页
        self._state_update(step_index=2, step_label="切到 Essence 子页")
        if not self._arcanist_click(ARCANIST_SATCHEL_POS):
            return False
        if not self._arcanist_click(ARCANIST_ESSENCE_TAB_POS):
            return False
        if not self._recovery.guard_foreground(name):
            return False
        if not self._arcanist_dismiss_away_popup(name):
            self._back_to_main(quiet=True)
            return False
        def _current_icon(frame):
            idx, text = self._recognizer.read_essence_current(frame)
            return (idx, text) if idx is not None else None

        got, frame = self._poll_frame(_current_icon, 2.5)
        if got is not None:
            cur_idx, cur_text = got
        else:
            cur_idx, cur_text = None, ""
            if frame is not None:
                cur_idx, cur_text = self._recognizer.read_essence_current(frame)
        if cur_idx is None:
            shot = self._recognizer.save_shot(
                frame, "Arcanist icon fail", force=True)
            self._log("%s 左上图标识别失败（%s），本次不调整 ｜ 截图：%s"
                      % (name, cur_text or "空", shot or "（未保存）"))
            self._back_to_main(quiet=True)
            return False
        cur_name = (ESSENCE_NAMES[cur_idx]
                    if cur_idx < len(ESSENCE_NAMES) else str(cur_idx))
        if cur_idx == best_idx:
            self._note_gap("Arcanist", "保持 %s" % cur_name)
            self._log("%s 当前已是数量最少的 %s（%s），保持不变"
                      % (name, cur_name, best_raw or best_value))
            self._state_update(step_index=6)
            self._back_to_main(quiet=True)
            return True

        self._state_update(step_index=3, step_label="检查当前战斗")
        if not self._wait_arcanist_battle(name):
            return False
        self._state_update(step_index=4, step_label="切换目标 Essence")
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
                shot = self._recognizer.save_shot(
                    frame, "Arcanist icon fail", force=True)
                self._log("%s 第 %d 次点%s切换后左上图标识别失败（%s），停止切换 ｜ 截图：%s"
                          % (name, attempts, dir_name, cur_text or "空",
                             shot or "（未保存）"))
                self._back_to_main(quiet=True)
                return False
            got_name = (ESSENCE_NAMES[cur_idx]
                        if cur_idx < len(ESSENCE_NAMES) else str(cur_idx))
            self._log("%s 第 %d 次点%s切换 → 图标识别 %s"
                      % (name, attempts, dir_name, got_name))
            if ((best_idx > before and cur_idx > best_idx)
                    or (best_idx < before and cur_idx < best_idx)):
                self._log("%s 切换越过了目标 %s，停止" % (name, target_name))
                self._back_to_main(quiet=True)
                return False
        if cur_idx != best_idx:
            self._log("%s 切换 %d 次后仍未到 %s，本次不调整"
                      % (name, attempts, target_name))
            self._back_to_main(quiet=True)
            return False
        self._state_update(step_index=5, step_label="复核并返回主界面")
        self._note_gap("Arcanist", "%s→%s" % (cur_name, target_name))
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
