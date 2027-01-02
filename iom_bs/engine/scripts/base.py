# -*- coding: utf-8 -*-
"""通用序列流程：按 item['sequence'] 逐步定位/点击/检测（Store/Drone/Lootbug/Obelisk 共用）。"""
from __future__ import annotations

import time

import cv2
import numpy as np

from ... import diag
from ...vision import crop_region, match_one


class SequenceScriptMixin:
    """通用序列流程：按 item['sequence'] 逐步定位/点击/检测（Store/Drone/Lootbug/Obelisk 共用）。"""

    def _run_sequence_action(self, name, item, templates, frame, hit, done):
        cx, cy = hit[1]
        self._lootbug_prepare(name, item, frame)
        t0 = time.monotonic()
        self._step_fail = ""
        self._last_seq_step = {}
        if name == "Obelisk":
            self._obelisk_dyn_fight = None
        diag.trace_event("step", stage="sequence_start", script=name,
                         steps=len(item.get("sequence") or []))
        ok = self._run_sequence(name, item, templates, (cx, cy))
        cost = time.monotonic() - t0
        if ok == "disabled":
            # 已识别的状态：伤害低于 Armor 自动关开关并返回主界面，不计完成也不记失败
            diag.trace_event("result", stage="sequence", script=name, ok=False,
                             action="disabled", reason="damage_below_armor")
            self._note_gap(name, "伤害低于 Armor，已自动关闭开关")
            return self._finish_action(name, done)
        if ok and name == "Obelisk" and not self._obelisk_confirm_main():
            ok = False
        if ok:
            diag.trace_event("result", stage="sequence", script=name, ok=True,
                             claimed=bool(getattr(self, "_early_claimed", False)),
                             elapsed=round(cost, 2))
            self._record_hits(name, 1)
            if name == "Obelisk":
                # 本空档内「Obelisk 本轮完成」次数（含领奖提前结束），供空档小结
                self._obelisk_gap_done += 1
            if self._early_claimed:
                self._log("%s 本轮完成：已领取胜利奖励，后续步骤跳过（用时 %.1f 秒）"
                          % (name, cost))
            else:
                self._log("%s 本轮完成（%d 步，用时 %.1f 秒）"
                          % (name, len(item.get("sequence") or []), cost))
        elif not self._stop_flag.is_set():
            diag.trace_event("result", stage="sequence", script=name, ok=False,
                             reason=self._step_fail or "step_fail",
                             step=getattr(self, "_last_seq_step", {}))
            self._note_skip(name, self._step_fail or "步骤失败")
            shot = None
            if self._step_fail != "Attack 不亮（冷却中）":
                try:
                    scene_frame = self._grab_checked(0.2)
                except Exception:
                    scene_frame = None
                if scene_frame is None:
                    scene_frame = frame
                shot = self._recognizer.save_shot(
                    scene_frame, "engine_sequence_fail", force=True,
                    detail={"script": name, "step_fail": self._step_fail,
                            "step": getattr(self, "_last_seq_step", {})})
            self._log("%s 本轮跳过%s%s"
                      % (name, ("：" + self._step_fail)
                         if self._step_fail else "",
                         diag.shot_suffix(shot)))
        return self._finish_action(name, done)

    def _run_sequence(self, name, item, templates, trigger_point):
        """序列步骤状态用 try/finally 清理；跳过步骤也已推进到该步。"""
        steps = item.get("sequence") or []
        self._state_update(step_index=0,
                           step_total=len(steps) if steps else 0,
                           step_label="")
        try:
            return self._run_sequence_steps(name, item, templates, trigger_point)
        finally:
            self._state_update(step_index=0, step_total=0, step_label="")

    def _run_sequence_steps(self, name, item, templates, trigger_point):
        """按 item["sequence"] 依次执行，任一步超时即中止。

        步骤字段：
          template / pos / skip_if / wait / timeout / threshold / region / scroll / dx / dy
        """
        steps = item.get("sequence") or []
        if not steps:
            self._log("%s 配置为序列动作，但没有 sequence 步骤，跳过" % name)
            return False

        self._early_claimed = False
        self._log("%s 开始流程（共 %d 步）" % (name, len(steps)))
        for index, step in enumerate(steps, 1):
            self._last_seq_step = {"index": index, "total": len(steps),
                                   "label": self._step_label(step)}
            diag.trace_event("step", stage="seq_step", script=name,
                             index=index, total=len(steps),
                             label=self._step_label(step))
            self._state_update(step_index=index,
                               step_label=self._step_label(step))
            if self._stop_flag.is_set():
                self._log("%s 流程被中止" % name)
                return False
            # 每一步动手前都确认游戏还在前台：中途闪退/被别的 App 顶走就立刻
            # 中断本项，主循环会把这轮作废、从第一个勾选的脚本重来
            if not self._recovery.guard_foreground(name):
                self._log("%s 流程中断：游戏不在前台，本轮重来" % name)
                return False

            wait = float(step.get("wait", 0.0))
            if wait > 0 and not self._sleep(wait):
                self._log("%s 流程被中止" % name)
                return False

            skip_if = step.get("skip_if")
            if skip_if:
                probe = {"threshold": float(step.get("skip_if_threshold", 0.85))}
                if self._find_template(
                        skip_if, templates, probe,
                        float(step.get("skip_if_timeout", 0.6))) is not None:
                    diag.trace_event("decision", stage="seq_step", script=name,
                                     index=index, action="skip",
                                     reason="skip_if", signal=skip_if)
                    self._log("%s 第 %d 步：界面已经是 %s 状态，跳过"
                                 % (name, index, skip_if))
                    continue

            part = step.get("part")
            if part:
                parts = item.get("parts") or {}
                if not bool(parts.get(part, True)):
                    diag.trace_event("decision", stage="seq_step", script=name,
                                     index=index, action="skip",
                                     reason="part_disabled", part=part)
                    self._log("%s 第 %d 步：%s 已关闭，跳过"
                              % (name, index, self._step_label(step)))
                    continue

            kind = str(step.get("kind", "")).lower()
            if kind == "detect":
                if not self._seq_detect_red(name, index, step):
                    return False
                continue

            if kind == "click_detect":
                if not self._seq_click_detected(name, index, step):
                    return False
                continue

            if kind == "wait_ready":
                if not self._seq_wait_ready(name, index, step, templates):
                    return False
                continue

            if kind == "drone_fuel":
                self._drone_step(name, index, step)
                continue

            if kind == "claim_or_attack":
                outcome = self._seq_claim_or_attack(
                    name, index, step, item, templates)
                if outcome == "claimed":
                    return True
                if outcome == "disabled":
                    return "disabled"
                if outcome == "stop":
                    return False
                continue

            if kind == "obelisk_result":
                self._seq_obelisk_result(name, index, step)
                continue

            if not self._seq_locate_and_act(name, index, step, templates,
                                            trigger_point):
                return False
        return True

    def _seq_detect_red(self, name, index, step):
        hit = self._detect_red_button(step)
        self._last_detect = hit
        if hit is None:
            self._log("%s 第 %d 步：%s —— 区域内没有亮红按钮"
                      % (name, index, self._step_label(step)))
        else:
            self._log("%s 第 %d 步：%s —— 发现亮红按钮，中心 (%d, %d)"
                      % (name, index, self._step_label(step), hit[0], hit[1]))
        return True

    def _seq_click_detected(self, name, index, step):
        hit = self._last_detect
        if hit is None:
            self._log("%s 第 %d 步：没有可购买按钮，跳过点击" % (name, index))
            return True
        self._do_tap(step, int(hit[0]), int(hit[1]))
        self._log("%s 第 %d 步：%s → 点击 (%d, %d)%s"
                  % (name, index, self._step_label(step), hit[0], hit[1],
                     self._tap_suffix(step)))
        return True

    def _seq_wait_ready(self, name, index, step, templates):
        """轮询页面就位信号，超时中止流程；只判断界面稳定，不判断业务状态。"""
        signal = str(step.get("signal") or "")
        timeout = float(step.get("timeout", 2.0))
        boxes = step.get("boxes") or []
        need = float(step.get("green_ratio", 0.35))
        if signal == "green_any":
            def check(frame):
                for box in boxes:
                    crop, _, _ = crop_region(frame, box)
                    if crop is None:
                        continue
                    gg = crop[:, :, 1].astype(np.int16)
                    rr = crop[:, :, 2].astype(np.int16)
                    bb = crop[:, :, 0].astype(np.int16)
                    mask = (gg > 130) & (rr < 100) & (bb < 120)
                    if mask.size and float(mask.mean()) >= need:
                        return True
                return False
        elif signal == "drone_fuel_labels":
            def check(frame):
                return self._recognizer.drone_fuel_labels_ready(frame)
        elif signal == "drone_page":
            def check(frame):
                return self._recognizer.drone_page_ready(frame)
        elif signal == "drone_fuel_tabs":
            def check(frame):
                return self._recognizer.drone_fuel_tabs_ready(frame)
        elif signal == "template_absent":
            tpl_name = step.get("template") or ""
            tpl = self._template_for_match(tpl_name)
            if tpl is None:
                tpl = (templates or {}).get(tpl_name)
            threshold = float(step.get("threshold", 0.85))

            def check(frame):
                if tpl is None:
                    return True
                return match_one(frame, tpl, threshold,
                                 self._viewport.scales) is None
        else:
            self._log("%s 第 %d 步：未知就位信号 %s" % (name, index, signal or "（空）"))
            return False
        hit, frame = self._poll_frame(check, timeout, 0.12)
        if hit:
            diag.trace_event("page", stage="wait_ready", script=name,
                             index=index, ok=True, signal=signal,
                             label=self._step_label(step))
            return True
        self._step_fail = "第 %d 步超时未等到 %s" % (index, self._step_label(step))
        fid = diag.trace_frame(frame, "等待就位超时")
        diag.trace_event("page", stage="wait_ready", script=name,
                         index=index, ok=False, signal=signal,
                         timeout=timeout, label=self._step_label(step),
                         frame=fid)
        self._log("%s 第 %d 步：%s 超时（%.1fs），流程中止"
                  % (name, index, self._step_label(step), timeout))
        self._recovery.note_freeze_signal()
        return False

    def _seq_claim_or_attack(self, name, index, step, item, templates):
        """同一帧同时识别 ClaimVictory 和 Attack 亮红。

        返回 claimed=已领奖并提前结束，disabled=识别到稿伤低于 Armor 已自动关开关，
        hold=已长按继续后续步骤，stop=冷却返回。
        ClaimVictory 优先；Obelisk 再判伤害低于 Armor 警告；未出现时按最后一帧的
        Attack 红色状态决定长按或返回。
        """
        tpl_name = step.get("template") or "ClaimVictory"
        tpl = self._template_for_match(tpl_name)
        if tpl is None:
            tpl = templates.get(tpl_name)
        if tpl is None:
            self._log("找不到模板 %s.png，无法执行该步骤" % tpl_name)

        threshold = float(step.get("threshold", 0.85))
        region = step.get("region")
        if region and len(region) != 4:
            region = None
        attack_step = dict(step)
        attack_step["region"] = step.get("attack_region") or step.get("region")
        deadline = time.monotonic() + float(step.get("scan_timeout", 1.5))
        attack_hit = None
        while not self._stop_flag.is_set():
            frame = self._grab_checked(0.2)
            if frame is not None:
                if tpl is not None:
                    hit = match_one(frame, tpl, threshold, self._viewport.scales, region)
                    if hit is not None:
                        x, y = int(hit[1][0]), int(hit[1][1])
                        self._do_tap(step, x, y)
                        fid = diag.trace_frame(frame, "ClaimVictory 亮起")
                        diag.trace_event("result", stage="claim_or_attack",
                                         script=name, index=index, ok=True,
                                         action="claimed", frame=fid)
                        self._log(
                            "%s 第 %d 步：%s → 同帧识别到 %s，已点击 (%d, %d)"
                            % (name, index, self._step_label(step),
                               tpl_name, x, y))
                        self._early_claimed = True
                        self._disable_item(name)
                        return "claimed"
                if (name == "Obelisk"
                        and self._recognizer.obelisk_damage_below_armor(frame)):
                    fid = diag.trace_frame(frame, "伤害低于 Armor")
                    diag.trace_event("result", stage="claim_or_attack",
                                     script=name, index=index, ok=False,
                                     action="disabled",
                                     reason="damage_below_armor", frame=fid)
                    self._log(
                        "%s 第 %d 步：%s —— 识别到伤害低于 Armor（右上角稿伤红字 + "
                        "按钮右侧红字警告），自动关闭 %s 启用开关并返回主界面，本轮结束"
                        % (name, index, self._step_label(step), name))
                    self._disable_item(name)
                    self._leave_and_stop(name, step)
                    return "disabled"
                attack_hit = self._detect_red_button(attack_step, frame=frame)
            if time.monotonic() >= deadline:
                break
            if not self._sleep(0.15):
                return "stop"

        if attack_hit is None:
            self._step_fail = "Attack 不亮（冷却中）"
            diag.trace_event("decision", stage="claim_or_attack", script=name,
                             index=index, action="stop",
                             reason="attack_not_ready")
            self._log("%s 第 %d 步：%s —— 没看到 ClaimVictory 且 Attack 不亮（冷却中），不走长按"
                      % (name, index, self._step_label(step)))
            self._leave_and_stop(name, step)
            return "stop"
        pos = step.get("pos") or attack_hit
        if name == "Obelisk":
            dur = self._recognizer.fight_duration_seconds(frame)
            if dur is None:
                self._step_fail = "未识别到 Fight Duration"
                fid = diag.trace_frame(frame, "Fight Duration 未识别")
                diag.trace_event("read", stage="fight_duration", script=name,
                                 index=index, ok=False, reason="unreadable",
                                 frame=fid)
                self._log("%s 第 %d 步：%s —— 未识别到 Fight Duration，放弃长按"
                          % (name, index, self._step_label(step)))
                self._leave_and_stop(name, step)
                return "stop"
            secs = float(dur + 1)
            self._obelisk_dyn_fight = dur
            diag.trace_event("read", stage="fight_duration", script=name,
                             index=index, ok=True, seconds=int(dur),
                             press_secs=round(secs, 1))
            self._device.long_press(int(pos[0]), int(pos[1]), secs)
            self._log("%s 第 %d 步：%s → 同帧未见 ClaimVictory，Attack 亮红，"
                      "Fight Duration %d:%02d（%d 秒）→ 长按 (%d, %d) %.1f 秒"
                      % (name, index, self._step_label(step),
                         dur // 60, dur % 60, dur,
                         int(pos[0]), int(pos[1]), secs))
            return "hold"
        secs = float(item.get("press_seconds") or 3.0)
        diag.trace_event("decision", stage="claim_or_attack", script=name,
                         index=index, action="long_press",
                         press_secs=round(secs, 1))
        self._device.long_press(int(pos[0]), int(pos[1]), secs)
        self._log("%s 第 %d 步：%s → 同帧未见 ClaimVictory，Attack 亮红，长按 (%d, %d) %.1f 秒"
                  % (name, index, self._step_label(step),
                     int(pos[0]), int(pos[1]), secs))
        return "hold"

    def _seq_obelisk_result(self, name, index, step):
        """Obelisk 长按结束后读本场伤害/剩余血量并写统计日志；诊断附加，失败不拦流程。"""
        try:
            self._report_obelisk_result(name, index)
        except Exception as exc:
            self._log("%s 第 %d 步：读取本场伤害/剩余血量异常：%s"
                      % (name, index, exc))
        return True

    def _seq_locate_and_act(self, name, index, step, templates,
                            trigger_point):
        found = self._locate_step(step, templates, trigger_point)
        if found is not None:
            x = int(found[0]) + int(step.get("dx", 0))
            y = int(found[1]) + int(step.get("dy", 0))

        if found is None:
            self._step_fail = "第 %d 步超时未找到 %s" % (
                index, self._step_label(step))
            diag.trace_event("decision", stage="locate_step", script=name,
                             index=index, ok=False, action="abort",
                             reason="not_found", label=self._step_label(step))
            self._log("%s 第 %d 步超时未找到 %s，流程中止"
                         % (name, index, self._step_label(step)))
            # 该出现的面板/按钮一直不出现，也算一次「画面不动」的信号
            self._recovery.note_freeze_signal()
            return False

        self._do_tap(step, x, y)
        self._log("%s 第 %d 步：%s → 点击 (%d, %d)%s"
                     % (name, index, self._step_label(step), x, y,
                        self._tap_suffix(step)))
        return True

    def _leave_and_stop(self, name, step):
        """条件不满足时点底部返回按钮回主界面，然后结束本轮流程。"""
        else_pos = step.get("else_pos")
        if not else_pos:
            return
        self._click(int(else_pos[0]), int(else_pos[1]))
        self._log("%s 点返回按钮回主界面 (%d, %d)，本轮结束"
                  % (name, int(else_pos[0]), int(else_pos[1])))

    def _do_tap(self, step, x, y):
        """taps>1 表示同按钮二次确认双连点（自动完成两次确认），否则单击。"""
        tries = max(1, int(step.get("taps", 1) or 1))
        if tries > 1:
            self._tap_pair_px(x, y)
        else:
            self._click(x, y)

    def _tap_suffix(self, step):
        tries = max(1, int(step.get("taps", 1) or 1))
        return "（双连点）" if tries > 1 else ""

    def _find_with_scroll(self, name, templates, step, scroll, per_try):
        found = self._find_template(name, templates, step, per_try)
        if found is None and scroll:
            found = self._scroll_look(name, templates, step, scroll, per_try)
        return found

    def _scroll_look(self, name, templates, step, scroll, per_try):
        """找不到目标模板：先拖回顶部，再一格一格往下找。

        拖动列只落在列表右侧留白（axis_x），避开卡片按钮和右边缘手势区。
        """
        tries = int(scroll.get("tries", 5))
        start = scroll.get("from") or [int(self._viewport.dev_w * 0.946), int(self._viewport.dev_h * 0.729)]
        end = scroll.get("to") or [int(self._viewport.dev_w * 0.946), int(self._viewport.dev_h * 0.406)]
        duration = float(scroll.get("duration", 0.35))
        wait = float(scroll.get("wait", 1.0))
        rewind = int(scroll.get("rewind", 4))

        for _ in range(rewind):
            self._device.drag(end, start, duration)
            if not self._wait_scroll_settle(wait):
                return None

        for attempt in range(tries):
            found = self._find_template(name, templates, step, per_try)
            if found is not None:
                return found
            if self._stop_flag.is_set():
                return None
            self._log("没找到 %s，向下拖动列表重试（第 %d/%d 次）"
                         % (name, attempt + 1, tries))
            self._device.drag(start, end, duration)
            if not self._wait_scroll_settle(wait):
                return None

        return self._find_template(name, templates, step, per_try)

    def _detect_red_button(self, step, frame=None):
        """在 region 内找"亮红"按钮（可升级、买得起），返回该块中心坐标。

        不依赖模板：买不起的按钮是暗红（实测 R 均值 81、峰值 107），
        能买的按钮是亮红（R 均值 166、峰值 222），阈值 R>=130 即可分开。
        阈值、最小面积都可在步骤里覆盖（red_min / green_max / blue_max / min_area）。
        frame 传入时直接复用同一帧，避免重复截屏。
        """
        if frame is None:
            frame = self._grab_checked(0.1)
        if frame is None:
            return None
        region = step.get("region") or [0, 0, frame.shape[1], frame.shape[0]]
        crop, l, t = crop_region(frame, region)
        if crop is None:
            return None
        blue = crop[:, :, 0].astype(np.int16)
        green = crop[:, :, 1].astype(np.int16)
        red = crop[:, :, 2].astype(np.int16)
        mask = ((red >= int(step.get("red_min", 130)))
                & (green <= int(step.get("green_max", 80)))
                & (blue <= int(step.get("blue_max", 90)))).astype(np.uint8)
        kv = (self._viewport.kx + self._viewport.ky) / 2.0
        kernel = max(1, int(round(9 * kv)))
        if kernel % 2 == 0:
            kernel += 1
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE,
                                np.ones((kernel, kernel), np.uint8))
        count, _, stats, cents = cv2.connectedComponentsWithStats(mask, 8)
        min_area = int(step.get("min_area", 3500 * self._viewport.kx * self._viewport.ky))
        hits = []
        for i in range(1, count):
            area = int(stats[i][4])
            if area >= min_area:
                hits.append((int(cents[i][1]) + t, int(cents[i][0]) + l, area))
        if not hits:
            return None
        # 多行都可升级时取最上面那个，和手动从顶部往下买的习惯一致
        hits.sort(key=lambda h: h[0])
        return hits[0][1], hits[0][0]

    def _locate_step(self, step, templates, trigger_point):
        if step.get("pos"):
            pos = step["pos"]
            return int(pos[0]), int(pos[1])
        name = step.get("template")
        if not name:
            return trigger_point
        timeout = float(step.get("timeout", 3.0))
        scroll = step.get("scroll")
        if scroll:
            return self._find_with_scroll(name, templates, step, scroll, timeout)
        return self._find_template(name, templates, step, timeout)

    def _find_template(self, name, templates, step, timeout):
        tpl = self._template_for_match(name)
        if tpl is None:
            tpl = templates.get(name)
        if tpl is None:
            self._log("找不到模板 %s.png，无法执行该步骤" % name)
            return None

        threshold = float(step.get("threshold", 0.85))
        region = step.get("region")
        if region and len(region) != 4:
            region = None
        deadline = time.monotonic() + timeout
        while not self._stop_flag.is_set():
            frame = self._grab_checked(0.2)
            if frame is None:
                if self._stop_flag.is_set():
                    return None
                continue
            hit = match_one(frame, tpl, threshold, self._viewport.scales, region)
            if hit is not None:
                return hit[1]
            if time.monotonic() >= deadline:
                return None
            if not self._sleep(0.15):
                return None
        return None

    @staticmethod
    def _step_label(step):
        return step.get("desc") or step.get("template") or "目标"
