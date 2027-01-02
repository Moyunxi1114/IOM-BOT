# -*- coding: utf-8 -*-
"""Drone 识别器：燃料时间 OCR 与油量计数读取。"""

from __future__ import annotations

import re
import time

import cv2
import numpy as np

from ... import diag, font_ocr
from ...vision import match_one, crop_region
from .base import RecognizerBase, LOOTBUG_COUNTER_FONT_MIN_SCORE, LOOTBUG_COUNTER_MIN_SCORE, LOOTBUG_COUNTER_NUM_H, LOOTBUG_COUNTER_NUM_W, LOOTBUG_COUNTER_REGION


class DroneRecognizer(RecognizerBase):
    def _lootbug_counter_value(self, frame):
        """读左侧虫图标旁的计数；找不到图标或读不出数字返回 None。"""
        tpl = self._io.template_for_match("LootbugDriftIcon")
        if tpl is None:
            if not getattr(self, "_lootbug_icon_warned", False):
                self._io.log("缺少 LootbugDriftIcon.png，Lootbug 计数识别不可用，按原位点击")
                self._lootbug_icon_warned = True
            return None
        sx, sy = self._viewport.frame_scale(frame.shape[:2])
        counter_region = [
            int(round(LOOTBUG_COUNTER_REGION[0] * sx)),
            int(round(LOOTBUG_COUNTER_REGION[1] * sy)),
            int(round(LOOTBUG_COUNTER_REGION[2] * sx)),
            int(round(LOOTBUG_COUNTER_REGION[3] * sy)),
        ]
        hit = match_one(frame, tpl, LOOTBUG_COUNTER_MIN_SCORE,
                        [max(0.01, sy)], counter_region)
        if hit is None:
            if not getattr(self, "_lootbug_icon_miss_warned", False):
                shot = self.save_shot(
                    frame, "Lootbug counter icon miss", force=True,
                    detail={"region": [round(v, 1) for v in counter_region],
                            "score": LOOTBUG_COUNTER_MIN_SCORE},
                    marks=[{"rect": list(LOOTBUG_COUNTER_REGION), "label": "blue box"}])
                self._io.log("Lootbug 计数图标未找到（蓝框内没有匹配到）%s"
                             % diag.shot_suffix(shot))
                self._lootbug_icon_miss_warned = True
            return None
        _, (cx, cy) = hit
        ih = max(1, int(round(tpl.shape[0] * sy)))
        iw = max(1, int(round(tpl.shape[1] * sx)))
        ix, iy = cx - iw // 2, cy - ih // 2
        fh, fw = frame.shape[:2]
        x0 = max(0, min(ix + iw + 2, fw - 1))
        y0 = max(0, min(iy - 4, fh - 1))
        x1 = min(fw, x0 + max(1, int(round(LOOTBUG_COUNTER_NUM_W * sx))))
        y1 = min(fh, y0 + max(1, int(round(LOOTBUG_COUNTER_NUM_H * sy))))
        crop = frame[y0:y1, x0:x1]
        if crop.size == 0:
            return None
        b, g, r = cv2.split(crop)
        mask = ((b > 170) & (g > 170) & (r > 170)).astype(np.uint8) * 255
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                  cv2.CHAIN_APPROX_SIMPLE)
        boxes = []
        min_h = max(1, int(round(12 * sy)))
        max_h = max(min_h, int(round(28 * sy)))
        min_w = max(1, int(round(2 * sx)))
        max_w = max(min_w, int(round(16 * sx)))
        min_contour = max(1.0, 8.0 * sx * sy)
        for c in cnts:
            bx, by, bw, bh = cv2.boundingRect(c)
            if (min_h <= bh <= max_h and min_w <= bw <= max_w
                    and cv2.contourArea(c) >= min_contour):
                boxes.append((bx, by, bw, bh, c))
        if not boxes:
            if not getattr(self, "_lootbug_digit_miss_warned", False):
                shot = self.save_shot(
                    frame, "Lootbug counter digits miss", force=True,
                    detail={"crop": [x0, y0, x1, y1]},
                    marks=[{"rect": [round(x0 / sx), round(y0 / sy),
                                     round((x1 - x0) / sx), round((y1 - y0) / sy)],
                            "label": "digits"}])
                self._io.log("Lootbug 计数数字区域没有白色数字%s"
                             % diag.shot_suffix(shot))
                self._lootbug_digit_miss_warned = True
            return None
        boxes.sort(key=lambda box: box[0])
        left = min(b[0] for b in boxes)
        right = max(b[0] + b[2] for b in boxes)
        top = min(b[1] for b in boxes)
        bottom = max(b[1] + b[3] for b in boxes)
        yt0, yt1 = max(0, top - 2), bottom + 2
        xt0, xt1 = max(0, left - 2), right + 2
        tight = crop[yt0:yt1, xt0:xt1]
        if tight.size == 0:
            return None
        # 紧裁区内的数字墨迹：白阈值降到 140 保住「4」斜笔的 1px 抗锯齿边
        glyph_mask = ((b > 140) & (g > 140) & (r > 140))[yt0:yt1, xt0:xt1]

        # RapidOCR 主用（2~4 位数字读得准，单个数字容易读空/误读）；
        # 官方游戏字模（FontSize12×2）兜底，OCR 读成功时只比对记不一致日志留证。
        ocr_value = self._lootbug_counter_ocr(tight)
        glyph_value = self._lootbug_counter_glyphs(glyph_mask, sx, sy)
        if ocr_value is not None:
            if glyph_value is not None and glyph_value != ocr_value:
                mark = [{"rect": [round(x0 / sx), round(y0 / sy),
                                  round((x1 - x0) / sx), round((y1 - y0) / sy)],
                         "label": "counter"}]
                shot = self.save_shot(
                    frame, "Lootbug counter mismatch", force=True,
                    detail={"ocr": ocr_value, "glyph": glyph_value}, marks=mark)
                self._io.log("Lootbug 计数 OCR=%d 与字模=%d 不一致，采用 OCR%s"
                             % (ocr_value, glyph_value, diag.shot_suffix(shot)))
            return ocr_value
        if glyph_value is not None:
            self._font_fallback_count += 1
            return glyph_value
        return None

    def _lootbug_counter_ocr(self, tight):
        """RapidOCR 读 Lootbug 计数（主用）；读不出返回 None。"""
        if self._rapid_ocr_engine() is None:
            return None
        for scale, interp in ((4, cv2.INTER_NEAREST),
                              (4, cv2.INTER_CUBIC),
                              (5, cv2.INTER_NEAREST)):
            big = cv2.resize(tight, None, fx=scale, fy=scale,
                             interpolation=interp)
            text = "".join(line[4] for line in self._rapid_ocr_lines(big, resize=scale))
            text_digits = "".join(ch for ch in text if ch.isdigit())
            if text_digits and len(text_digits) <= 5:
                return int(text_digits)
        return None

    def _lootbug_counter_glyphs(self, tight_mask, sx, sy):
        """FontSize12×2 官方字模识别计数（OCR 兜底）；读不出返回 None。"""
        if abs(sx - 1) > 0.01 or abs(sy - 1) > 0.01:
            gw = max(1, int(round(tight_mask.shape[1] / sx)))
            gh = max(1, int(round(tight_mask.shape[0] / sy)))
            tight_mask = cv2.resize(tight_mask.astype(np.uint8), (gw, gh),
                                    interpolation=cv2.INTER_NEAREST)
        try:
            read = font_ocr.recognize(tight_mask, font="FontSize12", scale=2,
                                      charset="0123456789")
        except (OSError, KeyError, ValueError):
            return None
        text = read.text.replace(" ", "")
        if (read.score >= LOOTBUG_COUNTER_FONT_MIN_SCORE
                and text.isdigit() and len(text) <= 5):
            return int(text)
        return None

    @staticmethod
    def _time_crop(frame, region):
        crop, _, _ = crop_region(frame, region)
        return crop

    @staticmethod
    def _time_text_valid(text):
        if not text or "?" in text:
            return False
        return bool(re.fullmatch(
            r"(?:\d+d(?:\d+h(?:\d+m)?)?|\d+h(?:\d+m)?|\d+m|\d+:[0-5]\d)",
            text.strip().lower()))

    def _read_time_ocr(self, crop):
        """用 RapidOCR 读 Drone 时间标签，返回归一化后的合法时间（如 2d01h、0:34），失败返回空串。"""
        if crop is None or crop.size == 0:
            return ""
        try:
            big = cv2.resize(crop, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
            raw = " ".join(line[4] for line in self._rapid_ocr_lines(big, resize=4))
        except Exception:
            return ""
        text = raw.lower()
        text = text.translate(str.maketrans({"o": "0", "l": "1", "i": "1", "|": "1", "：": ":"}))
        text = re.sub(r"[^0-9dhm:]", "", text)
        if re.fullmatch(r"\d{2,4}", text):
            # 0:00 的冒号 OCR 偶尔漏掉（读成 0 00 / 000），按 M:SS 补回
            text = text[:-2] + ":" + text[-2:]
        return text if self._time_text_valid(text) else ""

    def _read_drone_time(self, frame, region):
        """用 RapidOCR 读 Drone 燃料剩余时间，读不出返回空串。"""
        crop = self._time_crop(frame, region)
        if crop is None:
            return ""
        return self._read_time_ocr(crop)

    @staticmethod
    def _time_need_refill(text, max_hours):
        """判断剩余时间是否低于阈值。换算成分钟/秒再比，读不准返回 False。

        11h20m → 680 分钟，补；2d00h → 2880 分钟，不补（默认阈值 48 小时）；
        23h → 1380 分钟，补；燃料不足 1 小时时游戏显示 M:SS 倒计时（0:00、0:34），
        按 分×60+秒 换算后恒低于阈值，补。
        """
        if not text:
            return False
        s = text.strip().lower()
        colon = re.fullmatch(r"(\d+):([0-5]\d)", s)
        if colon:
            total_seconds = int(colon.group(1)) * 60 + int(colon.group(2))
            return total_seconds < max_hours * 3600
        total = 0
        m = re.search(r"(\d+)d", s)
        if m:
            total += int(m.group(1)) * 1440
        m = re.search(r"(\d+)h", s)
        if m:
            total += int(m.group(1)) * 60
        m = re.search(r"(\d+)m", s)
        if m:
            total += int(m.group(1))
        if not re.search(r"\d+[dhm]", s):
            return False
        return total < max_hours * 60

    def _box_color_fractions(self, frame, box):
        """基准坐标框内红/绿按钮底色占比（0..1）；用于 Drone 页面就位判据。"""
        if frame is None or frame.size == 0:
            return 0.0, 0.0
        sx, sy = self._viewport.frame_scale(frame.shape[:2])
        x, y, w, h = box
        x0, y0 = max(0, int(round(x * sx))), max(0, int(round(y * sy)))
        x1, y1 = int(round((x + w) * sx)), int(round((y + h) * sy))
        crop = frame[y0:y1, x0:x1].astype(np.int16)
        if crop.size == 0:
            return 0.0, 0.0
        b, g, r = crop[:, :, 0], crop[:, :, 1], crop[:, :, 2]
        red = ((r > 60) & (r > g + 25) & (r > b + 10)).mean()
        green = ((g > 80) & (g > r + 15)).mean()
        return float(red), float(green)

    def drone_page_ready(self, frame):
        """Drones 页面底部导航已出现（主界面同区域红占比仅约 0.3）。"""
        red, _green = self._box_color_fractions(frame, [250, 1620, 580, 110])
        return red >= 0.50

    def drone_fuel_tabs_ready(self, frame):
        """Fuel 分类顶部三标签就位：当前选中 1 绿 + 其余 2 红，排除 Suits 等全红页。"""
        boxes = ([150, 120, 245, 72], [410, 120, 250, 72], [680, 120, 220, 72])
        greens = reds = 0
        for box in boxes:
            red, green = self._box_color_fractions(frame, box)
            if green >= 0.35:
                greens += 1
            elif red >= 0.45:
                reds += 1
        return greens == 1 and reds == 2

    def drone_fuel_labels_ready(self, frame):
        """Fuel Drones 页燃料时间标签是否就位：首架黄字首行稳定在 y=430..438。"""
        if frame is None or frame.size == 0:
            return False
        sx, sy = self._viewport.frame_scale(frame.shape[:2])
        x0, y0 = int(round(140 * sx)), int(round(400 * sy))
        x1, y1 = int(round(232 * sx)), int(round(520 * sy))
        crop = frame[y0:y1, x0:x1].astype(np.int16)
        if crop.size == 0:
            return False
        b, g, r = crop[:, :, 0], crop[:, :, 1], crop[:, :, 2]
        mask = (r > 180) & (g > 150) & (b < 120)
        rows = mask.sum(axis=1)
        count = int(mask.sum())
        ys = [i for i, v in enumerate(rows) if v >= 4]
        if not ys or count < max(10, int(60 * sx * sy)):
            return False
        top = (y0 + min(ys)) / sy if sy else float(y0 + min(ys))
        return 430 <= top <= 438

    def _wait_fuel_labels_ready(self, timeout=2.5):
        deadline = time.monotonic() + timeout
        frame = None
        while not self._io.is_stopped():
            frame = self._io.grab_checked(0.1)
            if frame is not None and self.drone_fuel_labels_ready(frame):
                return frame
            if time.monotonic() >= deadline:
                break
            if not self._io.sleep(0.12):
                return None
        return frame

    def drone_fuel_step(self, name, index, step):
        """逐架无人机读燃料剩余时间（OCR），低于阈值的点它那一行的 100 燃料按钮。

        点一次会重新截图复查，还是不够就继续点，直到够了或达到 max_clicks。
        5 架处理完后保存一次全屏截图，无论本次有没有补燃料。
        """
        frame = self._wait_fuel_labels_ready()
        if frame is None:
            diag.trace_event("result", stage="drone_fuel", name=name,
                             index=index, ok=False, reason="no_frame")
            self._io.log("%s 第 %d 步：截不到画面，跳过" % (name, index))
            return
        labels_ready = self.drone_fuel_labels_ready(frame)
        if not labels_ready:
            diag.trace_event("page", stage="drone_fuel_labels", name=name,
                             index=index, ok=False, reason="timeout")
            self._io.log("%s 第 %d 步：等 Fuel Drones 时间标签就位超时，按当前帧继续读"
                         % (name, index))
        else:
            diag.trace_event("page", stage="drone_fuel_labels", name=name,
                             index=index, ok=True)
        max_hours = float(step.get("max_hours", 48))
        max_clicks = int(step.get("max_clicks", 30))
        slots = step.get("slots") or []
        diag.trace_event("step", stage="drone_fuel", name=name, index=index,
                         slots=len(slots), max_hours=max_hours)
        refilled = 0
        for i, slot in enumerate(slots, 1):
            text = self._read_drone_time(frame, slot.get("label"))
            pos = slot.get("pos")
            need_refill = self._time_need_refill(text, max_hours)
            diag.trace_event("read", stage="drone_fuel_slot", slot=i,
                             label=slot.get("label"), text=text or "",
                             need_refill=need_refill, max_hours=max_hours)
            if not need_refill:
                shot = None
                if not text:
                    shot = self.save_shot(
                        frame, "Drone fuel unread", force=True,
                        detail={"slot": i, "label": slot.get("label"), "pos": pos})
                self._io.log("%s 第 %d 步：第 %d 架剩余 %s，不用补%s"
                          % (name, index, i, text or "?", diag.shot_suffix(shot)))
                continue
            if not pos:
                continue
            diag.trace_event("decision", stage="drone_fuel", slot=i,
                             action="refill", start_text=text or "",
                             max_clicks=max_clicks)
            for attempt in range(1, max_clicks + 1):
                self._io.click(int(pos[0]), int(pos[1]))
                refilled += 1
                self._io.log("%s 第 %d 步：第 %d 架剩余 %s → 点 100 燃料 (%d, %d) 第 %d 次"
                          % (name, index, i, text, int(pos[0]), int(pos[1]), attempt))
                prev_frame = frame
                frame = self._io.grab_checked(0.15)
                text = self._read_drone_time(
                    frame, slot.get("label"))
                if not self._time_need_refill(text, max_hours):
                    diag.trace_event("result", stage="drone_fuel_slot", ok=True,
                                     slot=i, clicks=attempt, text=text or "")
                    self._io.log("%s 第 %d 步：第 %d 架已补到 %s，够了"
                              % (name, index, i, text or "?"))
                    break
                if attempt >= max_clicks:
                    scene_frame = frame if frame is not None else prev_frame
                    fid = diag.trace_frame(scene_frame, "Drone 补油未达标")
                    diag.trace_event("result", stage="drone_fuel_slot", ok=False,
                                     slot=i, clicks=attempt, text=text or "",
                                     reason="still_low", frame=fid)
                    shot = self.save_shot(
                        scene_frame, "Drone fuel refill fail", force=True,
                        detail={"slot": i, "attempts": attempt, "text": text,
                                "max_hours": max_hours})
                    self._io.log("%s 第 %d 步：第 %d 架补了 %d 次还是 %s，先放过%s"
                              % (name, index, i, attempt, text or "?",
                                 diag.shot_suffix(shot)))
        if refilled == 0:
            self._io.log("%s 第 %d 步：燃料都够，本次没点" % (name, index))
        diag.trace_event("result", stage="drone_fuel", name=name, index=index,
                         ok=True, refilled=refilled)
        shot = self._io.grab_checked(0.15)
        if shot is not None:
            frame = shot
        self.save_shot(frame, "Drone fuel done")
