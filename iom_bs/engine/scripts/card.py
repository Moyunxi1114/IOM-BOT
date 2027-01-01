# -*- coding: utf-8 -*-
"""Card 脚本流程：清理左侧提示框，并把本次清理遇到的 10/10 卡牌自动合成。"""
from __future__ import annotations

import time

from ...card_combine import category_layout, match_detail_title
from ...vision import (
    CARD_COMBINE_ACTION_POS, CARD_COMBINE_ANCHOR_TOL,
    CARD_COMBINE_ANIM_TIMEOUT, CARD_COMBINE_CLOSE_POS,
    CARD_COMBINE_COL_STEP,
    CARD_COMBINE_ENTRY_POS, CARD_COMBINE_FAIL_LABEL,
    CARD_COMBINE_FLOAT_INTERVAL, CARD_COMBINE_FLOAT_SAMPLES,
    CARD_COMBINE_GRID_SETTLE, CARD_COMBINE_GRID_X, CARD_COMBINE_GRID_Y,
    CARD_COMBINE_HEADER_SAFE_Y, CARD_COMBINE_MENU_POS,
    CARD_COMBINE_MAX_SCROLL_TRIES,
    CARD_COMBINE_MISC_WINDOWS,
    CARD_COMBINE_POLL, CARD_COMBINE_RESULT_TAP_POS, CARD_COMBINE_RESULT_WAIT,
    CARD_COMBINE_ROW_STEP, CARD_COMBINE_ROW_TOP_OFFSET,
    CARD_COMBINE_SCROLL_CENTER_Y, CARD_COMBINE_SCROLL_DURATION,
    CARD_COMBINE_SCROLL_GAIN, CARD_COMBINE_SCROLL_MAX_STEP,
    CARD_COMBINE_SCROLL_MIN_STEP,
    CARD_COMBINE_SCROLL_X, CARD_COMBINE_SELECTED_MIN, CARD_COMBINE_SLOT_H,
    CARD_COMBINE_SLOT_W, CARD_COMBINE_TAB_POS,
)


class CardScriptMixin:
    """Card 脚本流程：清理提示框，本次清理结束后处理收集到的 10/10 请求。"""

    def _run_card_action(self, name, item, last_run, done):
        # Card 子脚本：正常清提示框并记命中；本次清理出现 10/10 时，清完再自动合成
        last_run[name] = time.monotonic()
        requests = []
        cleared = self._recognizer.clear_card_popups(on_10of10=requests.append)
        self._record_hits(name, cleared)
        if requests and not self._stop_flag.is_set():
            self._run_card_combine_requests(name, requests)
        return self._finish_action(name, done)

    # ---------- 自动合成入口与队列

    def _run_card_combine_requests(self, name, requests):
        seen = set()
        todo = []
        for req in requests:
            if req.key in seen:
                continue
            seen.add(req.key)
            todo.append(req)
        if not todo:
            return
        self._log("%s 本次清理发现 %d 张 10/10 卡牌，清理结束后开始自动合成"
                  % (name, len(todo)))
        for req in todo:
            if self._stop_flag.is_set():
                break
            self._log("%s 自动合成开始：%s %s 10/10 → %s（点 %s）"
                      % (name, req.target.name, req.tier, req.after_tier, req.action))
            try:
                ok = self._run_one_card_combine(name, req)
            except Exception as exc:
                self._log("%s 自动合成 %s 异常：%s" % (name, req.target.name, exc))
                ok = False
            if ok:
                self._log("%s 自动合成完成：%s 已变为 %s"
                          % (name, req.target.name, req.after_tier))
            else:
                self._log("%s 自动合成失败：%s（%s 10/10），本次跳过"
                          % (name, req.target.name, req.tier))
            self._card_close_to_main(name)

    def _run_one_card_combine(self, name, req):
        if not self._card_open_grid(name):
            return False
        if req.target.dynamic:
            loc = self._card_locate_misc(name, req)
        else:
            loc = self._card_locate_fixed(name, req)
        if loc is None:
            return False
        if not self._card_trigger_and_wait(name, req, loc):
            return False
        return self._card_verify_final(name, req, loc)

    # ---------- 基础点击 / 拖动 / 失败留图

    def _card_click(self, pos):
        """点固定坐标不等待；失败返回 False。"""
        x, y = self._scale_point(pos)
        return self._click(x, y)

    def _card_tap(self, pos, wait):
        x, y = self._scale_point(pos)
        if not self._click(x, y):
            return False
        return self._sleep(wait)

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

    def _card_fail_shot(self, frame, label):
        shot = self._recognizer.save_shot(
            frame, "%s_%s" % (CARD_COMBINE_FAIL_LABEL, label), force=True)
        return shot or "（未保存）"

    # ---------- Cards 页面开合与定位

    def _card_open_grid(self, name):
        """主界面 → 菜单 → Cards → 确认 Cards 网格页。"""
        if not self._ensure_main(name + " 卡牌合成"):
            return False
        if not self._card_click(CARD_COMBINE_MENU_POS):
            return False
        if not self._card_click(CARD_COMBINE_ENTRY_POS):
            return False
        hit, frame = self._poll_frame(self._recognizer.cards_page_open, 1.8)
        if not hit:
            if not self._card_click(CARD_COMBINE_TAB_POS):
                return False
            hit, frame = self._poll_frame(self._recognizer.cards_page_open, 1.0)
        if not hit:
            if frame is None:
                frame = self._grab_checked(0.3)
            shot = self._card_fail_shot(frame, "open")
            self._log("%s 打不开 Cards 网格页，放弃自动合成 ｜ 截图：%s"
                      % (name, shot))
            return False
        return True

    def _card_close_to_main(self, name):
        """关闭 Cards 回主界面；结果页/动画页先处理掉再点底部 X。"""
        for _ in range(3):
            frame = self._grab_checked(0.3)
            if frame is not None:
                if self._page_state_of(frame) == "main":
                    return True
                overlay = self._recognizer.card_overlay_state(frame)
                if overlay == "result":
                    self._card_tap(CARD_COMBINE_RESULT_TAP_POS,
                                   CARD_COMBINE_RESULT_WAIT)
                    continue
                if overlay == "animation":
                    # 失败兜底才跳过动画，正常流程等自然结束
                    self._card_tap((540, 1000), CARD_COMBINE_RESULT_WAIT)
                    continue
            if self._stop_flag.is_set():
                break
            if not self._card_click(CARD_COMBINE_CLOSE_POS):
                break
            hit, _frame = self._poll_frame(
                lambda f: self._page_state_of(f) == "main", 0.9)
            if hit:
                return True
        frame = self._grab_checked(0.3)
        if frame is not None and self._page_state_of(frame) == "main":
            return True
        if frame is not None and (self._recognizer.cards_page_open(frame)
                                  or self._recognizer.card_overlay_state(frame)):
            self._log("%s 自动合成收尾时 Cards 页未能关闭" % name)
            return False
        return self._back_to_main(quiet=True)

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

    def _card_align_header(self, anchor, desired_y, tol):
        """从当前滚动位置把 anchor 分类标题条顶边对齐到 desired_y；返回 (offset, frame)。"""
        desired_offset = float(anchor["top"]) - float(desired_y)
        last_offset = None
        last_step = 0
        retry = 0
        for _ in range(CARD_COMBINE_MAX_SCROLL_TRIES):
            if self._stop_flag.is_set():
                return None
            ccancel = getattr(self, "_compendium_cancel", None)
            if (getattr(self, "_compendium_active", False) and ccancel is not None
                    and ccancel.is_set()):
                return None
            frame = self._grab_checked(0.3)
            if frame is None:
                if not self._sleep(0.3):
                    return None
                continue
            offset = self._card_scroll_offset(frame)
            if offset is not None:
                retry = 0
                last_offset = offset
                diff = desired_offset - offset
                if abs(diff) <= tol:
                    return offset, frame
                step = self._card_scroll_step_for(diff)
                if not self._card_scroll(step):
                    return None
                last_step = step
                continue
            if last_offset is None:
                # 当前落在长分类内部、看不到标题条：先向顶部找一条标题条
                step = -CARD_COMBINE_SCROLL_MAX_STEP
            else:
                est = last_offset + last_step * CARD_COMBINE_SCROLL_GAIN
                diff = desired_offset - est
                if abs(diff) <= tol and retry == 0:
                    # 可能只是 OCR 漏读，原位置再抓一帧；仍读不到再动
                    retry = 1
                    last_step = 0
                    if not self._sleep(CARD_COMBINE_GRID_SETTLE):
                        return None
                    continue
                step = self._card_scroll_step_for(diff)
            if not self._card_scroll(step):
                return None
            last_step = step
        return None

    def _card_locate_fixed(self, name, req):
        """固定槽位分类：把目标行对齐到网格可视区，再点选核对详情。"""
        layout = category_layout()
        blocks = {b["name"]: b for b in layout}
        block = blocks.get(req.target.category)
        if block is None or req.target.index < 0:
            self._log("%s 卡表里没有固定槽位：%s" % (name, req.target.name))
            return None
        row = req.target.index // 9
        col = req.target.index % 9
        safe_lo, safe_hi = CARD_COMBINE_HEADER_SAFE_Y
        if row <= 4:
            anchor = block
            lo = max(safe_lo, CARD_COMBINE_GRID_Y[0] + 4
                     - CARD_COMBINE_ROW_TOP_OFFSET
                     - CARD_COMBINE_ROW_STEP * row)
            hi = min(safe_hi, CARD_COMBINE_GRID_Y[1] - 4
                     - CARD_COMBINE_SLOT_H - CARD_COMBINE_ROW_TOP_OFFSET
                     - CARD_COMBINE_ROW_STEP * row)
        else:
            idx = next((i for i, b in enumerate(layout)
                        if b["name"] == block["name"]), -1)
            if idx < 0 or idx + 1 >= len(layout):
                self._log("%s 固定槽位分类 %s 缺少下一分类锚点"
                          % (name, block["name"]))
                return None
            anchor = layout[idx + 1]
            stride = anchor["top"] - block["top"]
            lo = max(safe_lo, CARD_COMBINE_GRID_Y[0] + 4 + stride
                     - CARD_COMBINE_ROW_TOP_OFFSET
                     - CARD_COMBINE_ROW_STEP * row)
            hi = min(safe_hi, CARD_COMBINE_GRID_Y[1] - 4 - CARD_COMBINE_SLOT_H
                     + stride - CARD_COMBINE_ROW_TOP_OFFSET
                     - CARD_COMBINE_ROW_STEP * row)
        if hi < lo:
            self._log("%s 固定槽位 %s 找不到可见标题条位置"
                      % (name, req.target.name))
            return None
        tol = min(CARD_COMBINE_ANCHOR_TOL, max(12.0, (hi - lo) / 2.0 - 4.0))
        aligned = self._card_align_header(anchor, (lo + hi) / 2.0, tol)
        if aligned is None:
            frame = self._grab_checked(0.3)
            shot = self._card_fail_shot(frame, "locate")
            self._log("%s 定位固定槽位 %s 超时 ｜ 截图：%s"
                      % (name, req.target.name, shot))
            return None
        offset, frame = aligned
        header_y = block["top"] - offset
        top = int(round(header_y + CARD_COMBINE_ROW_TOP_OFFSET
                        + CARD_COMBINE_ROW_STEP * row))
        bottom = top + CARD_COMBINE_SLOT_H
        if (top < CARD_COMBINE_GRID_Y[0] + 2
                or bottom > CARD_COMBINE_GRID_Y[1] - 2):
            shot = self._card_fail_shot(frame, "locate")
            self._log("%s 定位固定槽位 %s 越出网格（%d..%d）｜ 截图：%s"
                      % (name, req.target.name, top, bottom, shot))
            return None
        center_x = int(round(self._card_slot_center_x(col)))
        center_y = int(round(top + CARD_COMBINE_SLOT_H / 2.0))
        status, _detail, shot_frame, reason = self._card_click_and_check(
            req, center_x, top)
        if status == "ready":
            return {"center": (center_x, center_y), "top": top}
        if status == "aborted":
            return None
        shot = self._card_fail_shot(shot_frame or frame, "detail")
        self._log("%s 选中 %s 核对未通过：%s ｜ 截图：%s"
                  % (name, req.target.name, reason, shot))
        return None

    def _card_misc_slots(self, block, offset, scanned):
        """按当前偏移量列出窗口内完整可见且未扫描过的 Misc 槽位。"""
        header_y = block["top"] - offset
        slots = []
        for row in range(block["rows"]):
            row_count = min(9, block["count"] - 9 * row)
            for col in range(row_count):
                if (row, col) in scanned:
                    continue
                top = int(round(header_y + CARD_COMBINE_ROW_TOP_OFFSET
                                + CARD_COMBINE_ROW_STEP * row))
                if (top < CARD_COMBINE_GRID_Y[0]
                        or top + CARD_COMBINE_SLOT_H > CARD_COMBINE_GRID_Y[1]):
                    continue
                slots.append((row, col, top,
                              int(round(self._card_slot_center_x(col)))))
        return slots

    def _card_locate_misc(self, name, req):
        """Misc 动态槽位：分两段稳定窗口抓多帧浮动候选，再逐个点选读标题确认。"""
        layout = category_layout()
        blocks = {b["name"]: b for b in layout}
        block = blocks.get("Misc")
        if block is None:
            self._log("%s 卡表缺少 Misc 分类" % name)
            return None
        scanned = set()
        checked_any = False
        last_frame = None
        for anchor_name, desired_y in CARD_COMBINE_MISC_WINDOWS:
            anchor = blocks.get(anchor_name)
            if anchor is None:
                self._log("%s 卡表缺少 Misc 扫描锚点 %s" % (name, anchor_name))
                return None
            aligned = self._card_align_header(
                anchor, desired_y, CARD_COMBINE_ANCHOR_TOL)
            if aligned is None:
                frame = self._grab_checked(0.3)
                shot = self._card_fail_shot(frame or last_frame, "misc_scroll")
                self._log("%s 滚动到 Misc 网格失败 ｜ 截图：%s" % (name, shot))
                return None
            offset, frame = aligned
            last_frame = frame
            slots = self._card_misc_slots(block, offset, scanned)
            if not slots:
                continue
            scanned.update((slot[0], slot[1]) for slot in slots)
            frames = [frame]
            for _ in range(CARD_COMBINE_FLOAT_SAMPLES - 1):
                if not self._sleep(CARD_COMBINE_FLOAT_INTERVAL):
                    return None
                fr = self._grab_checked(0.3)
                if fr is None:
                    return None
                frames.append(fr)
            candidates = self._recognizer.card_float_candidates(frames, slots)
            last_frame = frames[-1]
            if not candidates:
                continue
            checked_any = True
            header_y = block["top"] - offset
            for row, col, _peak in candidates:
                if self._stop_flag.is_set():
                    return None
                top = int(round(header_y + CARD_COMBINE_ROW_TOP_OFFSET
                                + CARD_COMBINE_ROW_STEP * row))
                center_x = int(round(self._card_slot_center_x(col)))
                status, _detail, shot_frame, reason = self._card_click_and_check(
                    req, center_x, top)
                if shot_frame is not None:
                    last_frame = shot_frame
                if status == "ready":
                    return {"center": (center_x,
                                       int(round(top + CARD_COMBINE_SLOT_H / 2.0))),
                            "top": top}
                if status == "aborted":
                    return None
                if status == "title_match_not_ready":
                    shot = self._card_fail_shot(
                        shot_frame or last_frame, "misc_detail")
                    self._log("%s 选中 %s 核对未通过：%s ｜ 截图：%s"
                              % (name, req.target.name, reason, shot))
                    return None
        if not checked_any:
            shot = self._card_fail_shot(last_frame, "misc_float")
            self._log("%s Misc 多帧未筛出上下浮动候选，放弃本次 ｜ 截图：%s"
                      % (name, shot))
            return None
        shot = self._card_fail_shot(last_frame, "misc_not_found")
        self._log("%s 未在 Misc 浮动候选中找到 %s（%s）｜ 截图：%s"
                  % (name, req.target.name, req.tier, shot))
        return None

    # ---------- 详情核对

    def _card_detail_status(self, detail, frame, req, center_x, slot_top):
        """核对标题/品阶/10/10/按钮文案与启用色/选中黄框；返回 (title_ok, ready, reason)。"""
        title_ok, _tier, _score = match_detail_title(
            detail["title"], req.target, expected_tier=req.tier)
        if not title_ok:
            return False, False, "详情标题不符（读到「%s」）" % (
                detail["title"] or "空")
        if detail["progress"] != 10:
            return True, False, "进度不是 10/10（读到「%s」）" % (
                detail["progress_text"] or "空")
        if detail["action"] != req.action:
            return True, False, "按钮不是 %s（读到「%s」）" % (
                req.action, detail["action_text"] or "空")
        if not detail["action_ready"]:
            return True, False, "%s 按钮未处于 10/10 启用色" % req.action
        selected = self._recognizer.card_slot_selected(
            frame, center_x, slot_top)
        if selected < CARD_COMBINE_SELECTED_MIN:
            return True, False, "槽位未出现选中亮黄框（占比 %.2f）" % selected
        return True, True, ""

    def _card_click_and_check(self, req, center_x, slot_top):
        """点选中卡槽并核对详情；空标题（点击被吞）补点一次。

        返回 (status, detail, frame, reason)；status:
        ready / title_match_not_ready / title_mismatch / aborted。
        """
        last_detail, last_frame, last_reason = None, None, ""
        for attempt in range(2):
            if not self._card_click((center_x, slot_top + CARD_COMBINE_SLOT_H // 2)):
                return "aborted", last_detail, last_frame, "点击中断"
            frame = self._grab_checked(0.3)
            if frame is None:
                last_reason = "截不到选中后的画面"
                continue
            detail = self._recognizer.read_card_detail(frame)
            title_ok, ready, reason = self._card_detail_status(
                detail, frame, req, center_x, slot_top)
            last_detail, last_frame, last_reason = detail, frame, reason
            if ready:
                return "ready", detail, frame, ""
            if title_ok:
                return "title_match_not_ready", detail, frame, reason
            if detail["title"] or attempt == 1:
                return "title_mismatch", detail, frame, reason
        return "title_mismatch", last_detail, last_frame, last_reason

    # ---------- 点击合成、等待自然结束、结果与复核

    def _card_dismiss_result(self, name, frame):
        """结果页点屏一次继续，并等回 Cards 网格；仍在结果页才允许补点一次。"""
        now = frame
        for attempt in range(2):
            if not self._card_tap(CARD_COMBINE_RESULT_TAP_POS,
                                  CARD_COMBINE_RESULT_WAIT):
                return False
            now = self._grab_checked(0.3)
            if now is not None and self._recognizer.cards_page_open(now):
                return True
            if now is not None and self._recognizer.card_overlay_state(now) == "result":
                if attempt == 0:
                    continue
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if self._stop_flag.is_set():
                    return False
                if not self._sleep(0.3):
                    return False
                now = self._grab_checked(0.3)
                if now is not None and self._recognizer.cards_page_open(now):
                    return True
            if now is not None and self._recognizer.card_overlay_state(now) == "result":
                continue
            break
        shot = self._card_fail_shot(now, "result")
        self._log("%s 结果页点屏后未回到 Cards 网格 ｜ 截图：%s" % (name, shot))
        return False

    def _card_trigger_and_wait(self, name, req, loc):
        """点 Combine/Ignite 一次；等动画自然结束到结果页，再点屏一次回网格。"""
        self._log("%s 点击 %s 一次（%s 10/10 → %s），等待动画自然结束"
                  % (name, req.action, req.tier, req.after_tier))
        if not self._card_tap(CARD_COMBINE_ACTION_POS, 0.0):
            return False
        start = time.monotonic()
        deadline = start + CARD_COMBINE_ANIM_TIMEOUT
        last = None
        while time.monotonic() < deadline:
            if self._stop_flag.is_set():
                return False
            if not self._sleep(CARD_COMBINE_POLL):
                return False
            frame = self._grab_checked(0.3)
            if frame is None:
                continue
            last = frame
            state = self._recognizer.card_overlay_state(frame)
            if state == "result":
                self._log("%s 合成动画结束，结果页点屏一次继续" % name)
                return self._card_dismiss_result(name, frame)
            if state == "animation":
                continue
            if (time.monotonic() - start >= 0.8
                    and self._recognizer.cards_page_open(frame)):
                return True
        shot = self._card_fail_shot(last, "anim_timeout")
        self._log("%s 等待合成动画结束超时（%.1fs），放弃本次 ｜ 截图：%s"
                  % (name, CARD_COMBINE_ANIM_TIMEOUT, shot))
        return False

    def _card_verify_final(self, name, req, loc):
        """回网格后复核成品品阶；不要求进度条或按钮区消失，不读加成数值。"""
        frame = None
        detail = None
        for attempt in range(2):
            if self._stop_flag.is_set():
                return False
            if attempt == 0:
                if not self._sleep(0.3):
                    return False
                frame = self._grab_checked(0.3)
                if frame is None:
                    continue
                detail = self._recognizer.read_card_detail(frame)
                ok, _tier, _score = match_detail_title(
                    detail["title"], req.target, expected_tier=req.after_tier)
                if ok:
                    self._record_compendium_combine(req, detail)
                    return True
            if not self._card_click(loc["center"]):
                return False
            frame = self._grab_checked(0.3)
            if frame is None:
                continue
            detail = self._recognizer.read_card_detail(frame)
            ok, _tier, _score = match_detail_title(
                detail["title"], req.target, expected_tier=req.after_tier)
            if ok:
                self._record_compendium_combine(req, detail)
                return True
            if detail["title"] and attempt == 0:
                # 点选后仍未到目标品阶：不再补点，留图失败
                break
        shot = self._card_fail_shot(frame, "verify")
        title = detail["title"] if detail is not None else "取不到画面"
        self._log("%s 成品复核失败：期望 %s %s，读到「%s」｜ 截图：%s"
                  % (name, req.after_tier, req.target.name, title, shot))
        return False

    def _record_compendium_combine(self, req, detail):
        """自动合成成功后同步卡牌图鉴；失败只写日志不打断挂机。"""
        try:
            from ...card_compendium import record_combine_result
            record_combine_result(req.target.category, req.target.name,
                                  req.after_tier, detail=detail)
        except Exception as exc:
            self._log("卡牌图鉴同步合成结果失败：%s" % exc)