# -*- coding: utf-8 -*-
"""AutoFarm 可复用动作原语：Game JSON 同步、切层、Suits、雕像 OCR、观星/黑洞操作。"""

from __future__ import annotations

import time

from ... import diag
from ...codes import format_clock
from ...config import GAME_JSON_PATH
from ...game_json import (
    DRONE_SUIT_INDEX, GAME_JSON_INTERVAL_DEFAULT, GAME_JSON_RETRY_SECONDS,
    drone_slot_cap_from_stats, load_game_json_cache, owned_drones_from_stats,
    read_adb_clipboard, read_windows_clipboard, save_game_json_cache,
    validate_game_stats_payload, write_windows_clipboard,
)
from ...stargazing import ROTATION_KEYS
from ...statues import STAR_INDEX, STAR_NAMES
from ...vision import (
    CONSTRUCT_ENTRY_POS, CONSTRUCT_MENU_POS, CONSTRUCT_STATUES_POS,
    DRONE_ENTRY_POS, DRONE_MENU_POS, DRONE_SUITS_SCROLL_TOP, DRONE_SUITS_TAB_POS,
    FLOOR_BTN_POS, FLOOR_CLOSE_POS, FLOOR_GRID_DY, FLOOR_GRID_X,
    FLOOR_GRID_Y0, FLOOR_WORLD_POS,
    MINECART_CLOSE_POS, MINECART_ENTRY_POS,
    STAR_CARD_STEP, STAR_CARD_VISIBLE_BAND, STAR_SCROLL_CALIBRATION,
    STAR_SCROLL_MIN_CONTENT_PX, STAR_SCROLL_TARGET_BOTTOM_Y,
    STAR_SCROLL_TARGET_TOP_Y,
    STARGAZING_BLACK_HOLE_FEED_POS, STARGAZING_ENTRY_POS,
    STARGAZING_MENU_POS, STARGAZING_SCROLL_UP,
    STARGAZING_TAB_POS, STARGAZING_WISH_POS,
    STARGAZING_WISH_ROTATION_POS, STAR_HIDE_CHECK_POS, STAR_HIDE_MENU_POS,
    STAR_TOP_TITLE_BAND,
    STATS_ENTRY_POS, STATS_EXPORT_POS, STATS_MENU_POS, STATS_SCROLL_END,
    STATS_SCROLL_START, STATS_SCROLL_TIMES,
)
from ..recognizers.farm import CURRENCIES_VEIN_NAMES
from .autofarm import currency_unlock_rows_error

_WORLD_FLOOR_START = {1: 1, 2: 43, 3: 73, 4: 103}


def plan_star_scroll(want_idx: int, cards: list[dict]) -> tuple[str | None, float]:
    """按当前可见星卡与目标索引估算滚动方向及列表内容位移（像素）。"""
    if not cards:
        return None, 0.0
    target = next((c for c in cards if c.get("index") == want_idx), None)
    if target is not None:
        if target.get("fully_visible"):
            return None, 0.0
        y = float(target.get("y_title", 0))
        if y < STAR_CARD_VISIBLE_BAND[0]:
            return "up", max(STAR_SCROLL_MIN_CONTENT_PX,
                             STAR_SCROLL_TARGET_TOP_Y - y)
        return "down", max(STAR_SCROLL_MIN_CONTENT_PX,
                           y - STAR_SCROLL_TARGET_BOTTOM_Y)
    min_card = min(cards, key=lambda c: int(c.get("index", 0)))
    max_card = max(cards, key=lambda c: int(c.get("index", 0)))
    if want_idx < int(min_card["index"]):
        away = int(min_card["index"]) - int(want_idx)
        est_y = float(min_card["y_title"]) - away * STAR_CARD_STEP
        return "up", max(STAR_SCROLL_MIN_CONTENT_PX,
                         STAR_SCROLL_TARGET_TOP_Y - est_y)
    if want_idx > int(max_card["index"]):
        away = int(want_idx) - int(max_card["index"])
        est_y = float(max_card["y_title"]) + away * STAR_CARD_STEP
        return "down", max(STAR_SCROLL_MIN_CONTENT_PX,
                           est_y - STAR_SCROLL_TARGET_BOTTOM_Y)
    return None, 0.0


def star_scroll_gesture(direction: str, content_px: float):
    """把内容位移换算为基于实机标定表的滑动起止点与时长。"""
    table = STAR_SCROLL_CALIBRATION[direction]
    if content_px <= table[0][1]:
        finger, dur = table[0][0], table[0][2]
    elif content_px >= table[-1][1]:
        finger, dur = table[-1][0], table[-1][2]
    else:
        finger, dur = table[-1][0], table[-1][2]
        for (f0, c0, t0), (f1, c1, t1) in zip(table, table[1:]):
            if content_px <= c1:
                ratio = (content_px - c0) / max(1e-6, c1 - c0)
                finger = f0 + (f1 - f0) * ratio
                dur = t0 + (t1 - t0) * ratio
                break
    if direction == "down":
        cy = 925.0
        start = (540, int(round(cy + finger / 2.0)))
        end = (540, int(round(cy - finger / 2.0)))
    else:
        cy = 1000.0
        start = (540, int(round(cy - finger / 2.0)))
        end = (540, int(round(cy + finger / 2.0)))
    return start, end, round(dur, 3)


def floor_to_world_and_pos(floor: int) -> tuple[int, tuple[int, int]]:
    """把 1..132 层号映射为 (world 1..4, 弹窗内按钮基准坐标)。"""
    f = max(1, min(132, int(floor)))
    world = 1 if f <= 42 else (2 if f <= 72 else (3 if f <= 102 else 4))
    start = _WORLD_FLOOR_START[world]
    offset = f - start
    x = FLOOR_GRID_X[offset % 2]
    y = FLOOR_GRID_Y0 + FLOOR_GRID_DY * (offset // 2)
    return world, (x, y)


def drone_suit_center(suit_name: str) -> tuple[int, int] | None:
    """Suits 网格点击中心（基准 1080×1920，见方案 §9）。"""
    idx = DRONE_SUIT_INDEX.get(suit_name)
    if idx is None:
        return None
    return (140 + 200 * (idx % 5), 540 + 128 * (idx // 5))


def best_wish_rotation(star_name: str, data: dict) -> tuple[str | None, int | None, int]:
    """Wish 最优列：负面标志数最少 → 楼层最高 → A~E 顺序。"""
    rot_map = ((data.get("star_floors") or {}).get(star_name) or {})
    best_key = None
    best = (None, None, 0)
    for idx, rot in enumerate(ROTATION_KEYS):
        info = rot_map.get(rot)
        if not info:
            continue
        neg = int(bool(info.get("reduced_game_speed")))
        neg += int(bool(info.get("reduced_bomb_recharge")))
        floor = int(info.get("floor", 0) or 0)
        key = (neg, -floor, idx)
        if best_key is None or key < best_key:
            best_key = key
            best = (rot, floor, neg)
    return best


class GameActionsMixin:
    """底层游戏交互原语（动作失败都留截图/日志，不静默乱点）。"""

    # ---------- 基础点击 / 滑动 / 轮询

    def _af_click(self, pos, press_ms=None):
        x, y = self._scale_point(pos)
        return self._click(x, y, press_ms=press_ms)

    def _af_swipe(self, start, end, duration=0.35, settle=0.45):
        if self._stop_flag.is_set() or self._round_invalid:
            return False
        p1 = self._scale_point(start)
        p2 = self._scale_point(end)
        try:
            self._device.drag(p1, p2, duration=duration)
        except Exception:
            return False
        try:
            self._wait_scroll_settle(settle)
        except Exception:
            if not self._sleep(0.25):
                return False
        return not self._stop_flag.is_set()

    # ---------- Game JSON 同步（Stats → Export 红→橙→红 → 剪贴板）

    def _restore_game_json_gate(self):
        """启动时从 logs\\game-stats.json 恢复下次更新时间（重启续期）。"""
        self._game_json_ready_at = 0.0
        rec, ok = load_game_json_cache(GAME_JSON_PATH)
        if not ok:
            return
        remain = float(rec.get("next_update_at") or 0.0) - time.time()
        remain = min(remain, 1440 * 60.0)
        if remain > 0:
            self._game_json_ready_at = time.monotonic() + remain
            self._log("游戏JSON 距离下次更新还有 %.0f 分钟（%s）"
                      % (remain / 60.0, format_clock(rec["next_update_at"])))

    def _af_game_stats(self) -> dict | None:
        rec, ok = load_game_json_cache(GAME_JSON_PATH)
        if not ok:
            return None
        stats = (rec.get("data") or {}).get("stats")
        return stats if isinstance(stats, dict) else None

    def _maybe_sync_game_json_before_round(self):
        """AutoFarm 轮前：缓存缺失或到期（30 分钟）才进 Stats 导出，失败冷却 5 分钟。"""
        if self._stop_flag.is_set() or self._round_invalid:
            return False
        rec, ok = load_game_json_cache(GAME_JSON_PATH)
        now = time.time()
        if ok and float(rec.get("next_update_at") or 0.0) > now:
            remain = float(rec["next_update_at"]) - now
            self._game_json_ready_at = time.monotonic() + remain
            return True
        if time.monotonic() < getattr(self, "_game_json_ready_at", 0.0):
            return False
        return self._sync_game_json()

    def _sync_game_json(self) -> bool:
        """进 Stats → 滚底 → Export 双连点（新进页只认红色）→ 读取并还原剪贴板 → 落盘。"""
        if self._stop_flag.is_set() or self._round_invalid:
            return False
        if not self._ensure_main("AutoFarm"):
            self._game_json_ready_at = time.monotonic() + GAME_JSON_RETRY_SECONDS
            return False
        self._log("AutoFarm 开始同步 Game JSON（Stats → Export）")
        diag.trace_event("step", stage="game_json_sync")
        orig_clip, orig_clip_ok = read_windows_clipboard()
        orig_is_json = bool(orig_clip_ok and orig_clip
                            and validate_game_stats_payload(orig_clip)[0] is not None)
        exported_raw = ""
        entered = False
        try:
            self._af_click(STATS_MENU_POS)
            if not self._sleep(0.35):
                return False
            self._af_click(STATS_ENTRY_POS, press_ms=40)
            if not self._sleep(0.5):
                return False
            entered = True
            for _ in range(STATS_SCROLL_TIMES):
                if not self._af_swipe(STATS_SCROLL_START, STATS_SCROLL_END,
                                      duration=0.38, settle=0.45):
                    return False
            frame = self._grab_checked(0.4)
            btn_state = self._recognizer.stats_export_state(frame) if frame is not None else "none"
            if btn_state == "none":
                self._af_swipe(STATS_SCROLL_START, STATS_SCROLL_END,
                               duration=0.38, settle=0.45)
                frame = self._grab_checked(0.4)
                btn_state = self._recognizer.stats_export_state(frame) if frame is not None else "none"
            if btn_state == "none":
                fid = diag.trace_frame(frame, "Export 按钮未识别")
                diag.trace_event("read", stage="game_json_sync", ok=False,
                                 reason="export_missing", frame=fid)
                shot = self._recognizer.save_shot(frame, "AutoFarm stats export miss", force=True)
                self._log("AutoFarm Game JSON 同步失败：未识别到 Export 按钮%s"
                          % ((" ｜ 截图：" + shot) if shot else ""))
                self._game_json_ready_at = time.monotonic() + GAME_JSON_RETRY_SECONDS
                return False
            if btn_state != "red":
                fid = diag.trace_frame(frame, "Export 按钮状态异常")
                diag.trace_event("page", stage="game_json_sync", ok=False,
                                 reason="export_state", state=btn_state,
                                 frame=fid)
                shot = self._recognizer.save_shot(frame, "AutoFarm stats export state", force=True)
                self._log("AutoFarm Game JSON 同步失败：Export 按钮状态异常（%s，新进 Stats 页应为红色）%s"
                          % (btn_state, (" ｜ 截图：" + shot) if shot else ""))
                self._game_json_ready_at = time.monotonic() + GAME_JSON_RETRY_SECONDS
                return False
            if not self._tap_pair(STATS_EXPORT_POS):
                if self._stop_flag.is_set() or self._round_invalid:
                    return False
                diag.trace_event("result", stage="game_json_sync", ok=False,
                                 reason="export_tap_failed")
                shot = self._recognizer.save_shot(
                    self._grab_checked(0.2), "AutoFarm stats export fail", force=True)
                self._log("AutoFarm Game JSON 同步失败：Export 按钮双连点下发失败%s"
                          % ((" ｜ 截图：" + shot) if shot else ""))
                self._game_json_ready_at = time.monotonic() + GAME_JSON_RETRY_SECONDS
                return False
            if not self._sleep(0.45):
                return False
            adb_input = getattr(self._device, "_input", None)
            adb_text = read_adb_clipboard(adb_input)
            if adb_text:
                exported_raw = adb_text
            else:
                for attempt in range(6):
                    win_text, win_ok = read_windows_clipboard()
                    if win_ok and win_text:
                        cand, _ = validate_game_stats_payload(win_text)
                        if cand is not None:
                            if not orig_is_json or win_text != orig_clip or attempt >= 3:
                                exported_raw = win_text
                                break
                    if attempt < 5 and not self._sleep(0.3):
                        break
        finally:
            if orig_clip_ok:
                try:
                    write_windows_clipboard(orig_clip)
                except Exception:
                    pass
            if entered and not self._stop_flag.is_set() and not self._round_invalid:
                self._back_to_main(quiet=True)
        data, err = validate_game_stats_payload(exported_raw)
        if data is None:
            fail_frame = self._grab_checked(0.2)
            fid = diag.trace_frame(fail_frame, "Game JSON 剪贴板无效")
            diag.trace_event("read", stage="game_json_sync", ok=False,
                             reason="clipboard_bad", error=err or "empty",
                             frame=fid)
            shot = self._recognizer.save_shot(
                fail_frame, "AutoFarm stats clipboard bad", force=True)
            self._log("AutoFarm Game JSON 同步失败：%s（5 分钟后重试）%s"
                      % (err or "剪贴板为空", (" ｜ 截图：" + shot) if shot else ""))
            self._game_json_ready_at = time.monotonic() + GAME_JSON_RETRY_SECONDS
            return False
        now = time.time()
        interval = GAME_JSON_INTERVAL_DEFAULT * 60.0
        next_at = now + interval
        if not save_game_json_cache(GAME_JSON_PATH, data, fetched_at=now,
                                    next_update_at=next_at):
            diag.trace_event("result", stage="game_json_sync", ok=False,
                             reason="save_failed")
            self._log("AutoFarm Game JSON 写入 logs\\game-stats.json 失败（5 分钟后重试）")
            self._game_json_ready_at = time.monotonic() + GAME_JSON_RETRY_SECONDS
            return False
        self._game_json_ready_at = time.monotonic() + interval
        st = data.get("stats") or {}
        diag.trace_event("result", stage="game_json_sync", ok=True,
                         version=data.get("version") or "?",
                         floor=int(float(st.get("current_floor", 0) or 0)))
        self._log("AutoFarm Game JSON 更新完成（%s，当前第 %d 层，下次更新 %s）"
                  % (data.get("version") or "?",
                     int(float(st.get("current_floor", 0) or 0)),
                     format_clock(next_at)))
        return True

    # ---------- 切层

    def _switch_floor(self, target_floor: int) -> bool:
        """从主界面切到目标楼层（1..132）；切换楼层后游戏会自动关闭 Auto。"""
        if self._stop_flag.is_set() or self._round_invalid:
            return False
        if not self._ensure_main("AutoFarm"):
            return False
        world, floor_pt = floor_to_world_and_pos(target_floor)
        diag.trace_event("step", stage="switch_floor", target_floor=int(target_floor),
                         world=world)
        self._af_click(FLOOR_BTN_POS)
        cur_world, frame = self._poll_frame(
            lambda f: self._recognizer.floor_popup_world(f), 1.6)
        if cur_world is None:
            fid = diag.trace_frame(frame, "楼层弹窗未打开")
            diag.trace_event("page", stage="switch_floor", ok=False,
                             reason="popup_missing", target_floor=int(target_floor),
                             world=world, frame=fid)
            shot = self._recognizer.save_shot(frame, "AutoFarm floor popup fail", force=True)
            self._log("AutoFarm 切楼层失败：未打开楼层弹窗%s"
                      % ((" ｜ 截图：" + shot) if shot else ""))
            self._back_to_main(quiet=True)
            return False
        if cur_world != world:
            self._af_click(FLOOR_WORLD_POS[world])
            hit, frame = self._poll_frame(
                lambda f: self._recognizer.floor_popup_world(f) == world, 1.2)
            if not hit:
                fid = diag.trace_frame(frame, "楼层世界页签未选中")
                diag.trace_event("page", stage="switch_floor", ok=False,
                                 reason="world_tab_fail", cur_world=cur_world,
                                 want_world=world, frame=fid)
                shot = self._recognizer.save_shot(frame, "AutoFarm floor world fail", force=True)
                self._log("AutoFarm 切楼层失败：World %d 页签未选中%s"
                          % (world, (" ｜ 截图：" + shot) if shot else ""))
                self._back_to_main(quiet=True)
                return False
        self._af_click(floor_pt)
        hit_close, after = self._poll_frame(
            lambda f: self._recognizer.floor_popup_world(f) is None, 1.5)
        if not hit_close:
            self._af_click(FLOOR_CLOSE_POS)
            if not self._sleep(0.25):
                return False
            fid = diag.trace_frame(after, "切层未生效")
            diag.trace_event("page", stage="switch_floor", ok=False,
                             reason="floor_tap_fail", target_floor=int(target_floor),
                             world=world, frame=fid)
            shot = self._recognizer.save_shot(after, "AutoFarm floor tap fail", force=True)
            self._log("AutoFarm 切到第 %d 层未生效（可能未解锁）%s"
                      % (int(target_floor), (" ｜ 截图：" + shot) if shot else ""))
            self._back_to_main(quiet=True)
            return False
        diag.trace_event("result", stage="switch_floor", ok=True,
                         target_floor=int(target_floor), world=world)
        self._log("AutoFarm 已切换至第 %d 层（World %d）" % (int(target_floor), world))
        return True

    # ---------- 无人机 Suits

    def _switch_drone_suits(self, target_suits: list[str],
                            label: str = "AutoFarm") -> bool:
        """Suits 页差量切换（先卸多余再装缺少，每次点击后按 2px 白条复核）。"""
        want = [s for s in target_suits if s in DRONE_SUIT_INDEX]
        stats = self._af_game_stats()
        if stats:
            owned = owned_drones_from_stats(stats)
            want = [s for s in want if s in owned][:drone_slot_cap_from_stats(stats)]
        if not want:
            diag.trace_event("result", stage="drone_suits", label=label,
                             ok=False, reason="no_target")
            self._log("%s 无人机 Suits：无可用目标套装" % label)
            return False
        if self._stop_flag.is_set() or self._round_invalid:
            return False
        if not self._ensure_main(label):
            return False
        entered = False
        try:
            self._af_click(DRONE_MENU_POS)
            if not self._sleep(0.35):
                return False
            self._af_click(DRONE_ENTRY_POS, press_ms=40)
            if not self._sleep(0.4):
                return False
            self._af_click(DRONE_SUITS_TAB_POS, press_ms=40)
            if not self._sleep(0.45):
                return False
            entered = True
            frame = self._grab_checked(0.35)
            if frame is None:
                return False
            current = self._recognizer.read_drone_suits_equipped(frame)
            # Suits 页会保留上次滚动位置（网格在页面最顶端）：读不到白条时先拖回顶部再读
            for _ in range(3):
                if current:
                    break
                if not self._af_swipe(DRONE_SUITS_SCROLL_TOP[0],
                                      DRONE_SUITS_SCROLL_TOP[1],
                                      duration=0.32, settle=0.45):
                    break
                grabbed = self._grab_checked(0.3)
                if grabbed is None:
                    break
                frame = grabbed
                current = self._recognizer.read_drone_suits_equipped(frame)
            want_set = set(want)
            cur_set = set(current)
            diag.trace_event("step", stage="drone_suits", label=label,
                             want=want, current=sorted(cur_set))
            if cur_set == want_set:
                diag.trace_event("result", stage="drone_suits", label=label,
                                 ok=True, changed=False, want=want)
                self._log("%s 无人机 Suits 已与目标一致，无需切换" % label)
                return True

            def toggle(suit, expect_set):
                pt = drone_suit_center(suit)
                if pt is None:
                    return False
                self._af_click(pt)
                hit, _f = self._poll_frame(
                    lambda f: set(self._recognizer.read_drone_suits_equipped(f)) == expect_set,
                    1.2)
                return bool(hit)

            def grab_or_frame(wait, fallback):
                grabbed = self._grab_checked(wait)
                return fallback if grabbed is None else grabbed

            # 先卸多余
            for suit in [s for s in current if s not in want_set]:
                expect = set(self._recognizer.read_drone_suits_equipped(
                    grab_or_frame(0.2, frame)))
                expect.discard(suit)
                if not toggle(suit, expect):
                    frame = grab_or_frame(0.25, frame)
            # 再装缺少
            for suit in [s for s in want if s not in cur_set]:
                expect = set(self._recognizer.read_drone_suits_equipped(
                    grab_or_frame(0.2, frame)))
                expect.add(suit)
                if not toggle(suit, expect):
                    frame = grab_or_frame(0.25, frame)
            check = self._grab_checked(0.35)
            after_set = set(self._recognizer.read_drone_suits_equipped(check)) if check is not None else set()
            if after_set != want_set:
                # 一轮补点后复核
                for suit in [s for s in after_set if s not in want_set]:
                    toggle(suit, after_set - {suit})
                    after_set.discard(suit)
                for suit in [s for s in want if s not in after_set]:
                    toggle(suit, after_set | {suit})
                    after_set.add(suit)
                check = self._grab_checked(0.35)
                after_set = set(self._recognizer.read_drone_suits_equipped(check)) if check is not None else set()
            if after_set != want_set:
                fid = diag.trace_frame(check, "无人机套装不一致")
                diag.trace_event("result", stage="drone_suits", label=label,
                                 ok=False, reason="mismatch", want=want,
                                 actual=sorted(after_set), frame=fid)
                shot = self._recognizer.save_shot(check, "AutoFarm drone suits mismatch", force=True)
                self._log("%s 无人机配置复核不一致（目标 %s / 实际 %s）%s"
                          % (label, "、".join(want), "、".join(sorted(after_set)) or "空",
                             (" ｜ 截图：" + shot) if shot else ""))
                return False
            diag.trace_event("result", stage="drone_suits", label=label,
                             ok=True, changed=True, want=want,
                             actual=sorted(after_set))
            self._log("%s 无人机配置已切换：%s" % (label, "、".join(want)))
            return True
        finally:
            if entered and not self._stop_flag.is_set() and not self._round_invalid:
                self._back_to_main(quiet=True)

    # ---------- 顶栏钻石 / 雕像条件

    def _read_top_gems(self, frame=None) -> tuple[float | None, str]:
        if frame is None:
            frame = self._grab_checked(0.35)
        if frame is None:
            return None, ""
        val, raw = self._recognizer.read_top_gems(frame)
        if val is None and self._sleep(0.25):
            retry = self._grab_checked(0.35)
            if retry is not None:
                val, raw = self._recognizer.read_top_gems(retry)
        return val, raw

    def _af_read_statue_conditions(self, log_prefix="AutoFarm") -> tuple[list[dict] | None, str]:
        """主界面 → Construct → Statues，整块 OCR 6 格条件后回主界面。"""
        if self._stop_flag.is_set() or self._round_invalid:
            return None, "已中止"
        if not self._ensure_main(log_prefix):
            return None, "不在主界面"
        entered = False
        try:
            self._af_click(CONSTRUCT_MENU_POS)
            if not self._sleep(0.35):
                return None, "已中止"
            self._af_click(CONSTRUCT_ENTRY_POS, press_ms=40)
            if not self._sleep(0.4):
                return None, "已中止"
            self._af_click(CONSTRUCT_STATUES_POS, press_ms=40)
            if not self._sleep(0.45):
                return None, "已中止"
            entered = True
            conds, err = None, ""
            last = None
            for _ in range(3):
                frame = self._grab_checked(0.35)
                if frame is None:
                    continue
                last = frame
                conds, err = self._recognizer.read_statue_conditions(frame)
                if conds is not None:
                    diag.trace_event("read", stage="statue_conditions", ok=True,
                                     conds=conds)
                    return conds, ""
                if not self._sleep(0.3):
                    return None, "已中止"
            fid = diag.trace_frame(last, "雕像条件区未读出")
            diag.trace_event("read", stage="statue_conditions", ok=False,
                             error=err or "ocr_fail", frame=fid)
            shot = self._recognizer.save_shot(last, "AutoFarm statue conditions miss", force=True)
            return None, ("%s%s" % (err or "条件区 OCR 失败",
                                    (" ｜ 截图：" + shot) if shot else ""))
        finally:
            if entered and not self._stop_flag.is_set() and not self._round_invalid:
                self._back_to_main(quiet=True)

    # ---------- 观星：进入/退出、隐藏满级、定位、跟随、Wish、购买

    def _stargazing_enter(self, tab: str = "stars", log_prefix: str = "AutoFarm") -> bool:
        if self._stop_flag.is_set() or self._round_invalid:
            return False
        if not self._ensure_main(log_prefix):
            diag.trace_event("page", stage="stargazing_enter", ok=False,
                             reason="not_main", tab=tab)
            return False
        self._af_click(STARGAZING_MENU_POS)
        if not self._sleep(0.35):
            return False
        self._af_click(STARGAZING_ENTRY_POS, press_ms=40)
        if not self._sleep(0.45):
            return False
        tab_pt = STARGAZING_TAB_POS.get(tab)
        if tab_pt is not None:
            self._af_click(tab_pt, press_ms=40)
            if not self._sleep(0.35):
                return False
        diag.trace_event("page", stage="stargazing_enter", ok=True, tab=tab)
        return True

    def _stargazing_exit(self):
        if not self._stop_flag.is_set() and not self._round_invalid:
            self._back_to_main(quiet=True)

    def _af_scroll_stars_to_top(self, max_swipes: int = 14) -> bool:
        """反向上滑到顶并校验顶部第一张星卡 Aries；未确认到顶返回 False。"""
        for _ in range(max_swipes):
            if self._stop_flag.is_set() or self._round_invalid:
                return False
            if not self._af_swipe(STARGAZING_SCROLL_UP[0], STARGAZING_SCROLL_UP[1],
                                  duration=0.32, settle=0.45):
                return False
            frame = self._grab_checked(0.25)
            if frame is None or not self._af_stars_top_visible(frame):
                continue
            frame2 = self._grab_checked(0.18)
            if frame2 is not None and self._af_stars_top_visible(frame2):
                return True
        self._log("AutoFarm 星卡列表：反滑 %d 次仍未校验到顶部 Aries" % max_swipes)
        return False

    def _af_stars_top_visible(self, frame) -> bool:
        """隐藏满级关闭时，顶部可见完全露出的 Aries（index=0）。"""
        cards = self._recognizer.read_visible_star_cards(frame) or []
        return any(c.get("index") == 0 and c.get("fully_visible", False) for c in cards)

    def _af_read_star_hide_menu(self):
        """点左上菜单并读复选框（保持菜单展开）；失败返回 None。"""
        for _ in range(2):
            self._af_click(STAR_HIDE_MENU_POS)
            hit, frame = self._poll_frame(
                lambda f: self._recognizer.read_star_hide_checked(f) is not None, 1.0)
            if hit and frame is not None:
                return bool(self._recognizer.read_star_hide_checked(frame)), frame
        return None

    def _af_close_star_hide_menu(self):
        self._af_click(STAR_HIDE_MENU_POS)
        self._sleep(0.25)

    def _af_toggle_star_hide(self, target: bool, menu_open: bool = True) -> bool:
        """菜单已展开时切换复选框到 target，并复核白像素态。"""
        if not menu_open:
            res = self._af_read_star_hide_menu()
            if res is None:
                return False
            if res[0] == target:
                self._af_close_star_hide_menu()
                return True
        for attempt in (1, 2):
            self._af_click(STAR_HIDE_CHECK_POS)
            hit, _f = self._poll_frame(
                lambda f: self._recognizer.read_star_hide_checked(f) is bool(target), 1.1)
            if hit:
                return True
        return False

    def _af_enable_star_hide_from_top(self) -> bool:
        """列表已在顶部：展开菜单并确保勾选 Hidden Maxed，随后收起菜单。"""
        res = self._af_read_star_hide_menu()
        if res is None:
            return False
        checked, _frame = res
        if not checked:
            if not self._af_toggle_star_hide(True, menu_open=True):
                self._af_close_star_hide_menu()
                return False
        self._af_close_star_hide_menu()
        return True

    def _stargazing_enable_hide_verified_top(self) -> tuple[str, object]:
        """确保隐藏满级关闭→校验回顶→顶部开启→轮询可见星卡。"""
        res = self._af_read_star_hide_menu()
        if res is None:
            self._log("AutoFarm 观星：隐藏满级菜单或复选框不可读")
            return "failed", self._grab_checked(0.25)
        checked, _frame = res
        if checked and not self._af_toggle_star_hide(False, menu_open=True):
            self._af_close_star_hide_menu()
            self._log("AutoFarm 观星：关闭隐藏满级失败")
            return "failed", self._grab_checked(0.25)
        self._af_close_star_hide_menu()
        if not self._af_scroll_stars_to_top():
            self._log("AutoFarm 观星：关闭隐藏满级后回顶校验失败")
            return "failed", self._grab_checked(0.25)
        if not self._af_enable_star_hide_from_top():
            self._log("AutoFarm 观星：顶部开启隐藏满级失败")
            return "failed", self._grab_checked(0.25)
        hit, frame = self._poll_frame(
            lambda f: bool(self._recognizer.read_visible_star_cards(f)), 1.5)
        if hit and frame is not None:
            return "ok", frame
        return "all_maxed", frame if frame is not None else self._grab_checked(0.25)

    def _stargazing_read_top_unmaxed_card(self, timeout: float = 3.0):
        """隐藏满级已在顶部开启后读顶部槽位未满级星卡，返回 (card, frame, cards)。

        只接受标题 y 位于顶部槽位带且完全露出的首卡；连续两次读到同一星名、
        y 差不超过 6px 才确认，避免过渡帧/漏识别把下一张卡当成顶部第一张。
        """
        deadline = time.monotonic() + max(0.0, float(timeout))
        prev = None
        last_frame = None
        last_cards = []
        while not self._stop_flag.is_set() and not self._round_invalid:
            frame = self._grab_checked(0.1)
            if frame is not None:
                last_frame = frame
                cards = self._recognizer.read_visible_star_cards(frame) or []
                last_cards = cards
                top = cards[0] if cards else None
                if (top is not None
                        and top.get("fully_visible", False)
                        and STAR_TOP_TITLE_BAND[0] <= top["y_title"] <= STAR_TOP_TITLE_BAND[1]):
                    if (prev is not None and prev[0] == top["name"]
                            and abs(prev[1] - top["y_title"]) <= 6):
                        return top, frame, cards
                    prev = (top["name"], top["y_title"])
                else:
                    prev = None
            if time.monotonic() >= deadline:
                break
            if not self._sleep(0.12):
                break
        return None, last_frame, last_cards

    def _stargazing_ensure_hide_maxed(self) -> tuple[str, object]:
        """返回状态+帧：ok 可见星卡 / all_maxed 顶部开启并重试后仍无卡 / failed 操作失败。"""
        status, frame = self._stargazing_enable_hide_verified_top()
        if status != "all_maxed":
            return status, frame
        self._log("AutoFarm 观星：顶部开启隐藏满级后无可见星卡，执行「关→校验回顶→开」恢复重试")
        status, frame2 = self._stargazing_enable_hide_verified_top()
        if status == "ok":
            return "ok", frame2
        if status == "failed":
            return "failed", frame2
        return "all_maxed", frame2 if frame2 is not None else frame

    def _stargazing_disable_hide_maxed(self) -> bool:
        """Stars 页取消隐藏满级并复核未勾（已未勾时只收起菜单）。"""
        res = self._af_read_star_hide_menu()
        if res is None:
            self._log("AutoFarm 星卡列表：取消隐藏满级失败（菜单或复选框不可读）")
            return False
        checked, _frame = res
        if checked and not self._af_toggle_star_hide(False, menu_open=True):
            self._af_close_star_hide_menu()
            self._log("AutoFarm 星卡列表：取消隐藏满级失败（未复核到未勾）")
            return False
        self._af_close_star_hide_menu()
        return True

    def _af_star_scroll(self, direction: str, content_px: float) -> bool:
        start, end, dur = star_scroll_gesture(direction, content_px)
        return self._af_swipe(start, end, duration=dur, settle=0.42)

    def _stargazing_locate_star_card(self, star_name: str, *,
                                      max_scrolls: int = 24):
        """Stars 页从当前屏按索引双向定位目标星卡（返回 (card, frame)）。"""
        want_idx = STAR_INDEX.get(star_name)
        if want_idx is None:
            diag.trace_event("result", stage="locate_star", ok=False,
                             star=star_name, reason="unknown_star")
            return None, None
        last = None
        prev_sig = None
        blank_recovery = 0
        diag.trace_event("step", stage="locate_star", star=star_name,
                         target_idx=want_idx)

        def _miss(reason):
            diag.trace_event("result", stage="locate_star", ok=False,
                             star=star_name, reason=reason)
            return None, last

        for _ in range(max_scrolls):
            if self._stop_flag.is_set() or self._round_invalid:
                return None, last
            frame = self._grab_checked(0.3)
            if frame is None:
                return None, last
            last = frame
            cards = self._recognizer.read_visible_star_cards(frame) or []
            if not cards:
                # 先不移动，连续取帧排除过渡动画 / 单帧 OCR 漏读
                for _retry in range(3):
                    if self._stop_flag.is_set() or self._round_invalid:
                        return None, last
                    if not self._sleep(0.12):
                        return None, last
                    frame2 = self._grab_checked(0.2)
                    if frame2 is None:
                        continue
                    frame = frame2
                    last = frame2
                    cards = self._recognizer.read_visible_star_cards(frame2) or []
                    if cards:
                        break
                if not cards:
                    # 持续空白：按列表越界到底空白区反向滑回（最多 4 次）
                    if blank_recovery >= 4:
                        return _miss("blank_exhausted")
                    blank_recovery += 1
                    if not self._af_star_scroll("up", 9999.0):
                        return None, last
                    prev_sig = None
                    continue
            blank_recovery = 0
            sig = tuple((c["name"], c["y_title"]) for c in cards)
            if prev_sig == sig:
                return _miss("list_stuck")
            prev_sig = sig
            target = next((c for c in cards if c["name"] == star_name), None)
            if target is not None and target.get("fully_visible"):
                diag.trace_event("result", stage="locate_star", ok=True,
                                 star=star_name, target_idx=want_idx)
                return target, frame
            direction, content_px = plan_star_scroll(want_idx, cards)
            if direction is None:
                # 目标索引落在可见区间内但 OCR 漏读：补帧重读，不盲目滚动
                for _retry in range(2):
                    if self._stop_flag.is_set() or self._round_invalid:
                        return None, last
                    if not self._sleep(0.12):
                        return None, last
                    frame2 = self._grab_checked(0.2)
                    if frame2 is None:
                        continue
                    last = frame2
                    for c in self._recognizer.read_visible_star_cards(frame2) or []:
                        if c["name"] == star_name and c.get("fully_visible"):
                            diag.trace_event("result", stage="locate_star", ok=True,
                                             star=star_name, target_idx=want_idx,
                                             retry=True)
                            return c, frame2
                return _miss("visible_index_miss")
            if not self._af_star_scroll(direction, content_px):
                return None, last
        return _miss("max_scrolls")

    def _stargazing_follow_located_card(self, card: dict, star_name: str) -> bool:
        """已定位星卡：先判跟随按钮红/绿，仅红底点一次，绿底不再点。"""
        state = card.get("follow_state")
        if state == "green":
            diag.trace_event("decision", stage="follow_star", ok=True,
                             star=star_name, action="no_click",
                             reason="already_following")
            self._log("AutoFarm %s 已在跟随中（绿底），不再点击跟随" % star_name)
            return True
        if state != "red":
            diag.trace_event("decision", stage="follow_star", ok=False,
                             star=star_name, action="no_click",
                             reason="state_unknown", state=state)
            self._log("AutoFarm %s 跟随按钮状态未知（%s），不点击" % (star_name, state))
            return False
        self._af_click(card["follow_pos"], press_ms=40)
        # 跟随成功横幅会遮挡星名，直接按已定位星卡的标题 y 复核按钮是否变绿
        y_title = int(card["y_title"])
        hit, frame = self._poll_frame(
            lambda f: self._recognizer.star_follow_state(f, y_title) == "green", 1.5)
        if not hit:
            fid = diag.trace_frame(frame, "跟随按钮未变绿")
            diag.trace_event("result", stage="follow_star", ok=False,
                             star=star_name, reason="not_green", frame=fid)
            shot = self._recognizer.save_shot(frame, "AutoFarm follow star fail", force=True)
            self._log("AutoFarm 点击跟随 %s 后未复核到绿底%s"
                      % (star_name, (" ｜ 截图：" + shot) if shot else ""))
            return False
        diag.trace_event("result", stage="follow_star", ok=True,
                         star=star_name, action="clicked")
        self._log("AutoFarm 已跟随 %s" % star_name)
        return True

    def _stargazing_apply_wish(self, star_name: str, data: dict) -> str | None:
        """打开 Wish → 按最优列锁定（不点当前绿色激活列）→ 再点 Wish 图标关闭。"""
        rot, floor, neg = best_wish_rotation(star_name, data)
        diag.trace_event("step", stage="wish", star=star_name,
                         rotation=rot, floor=floor, neg=neg)
        if not rot:
            diag.trace_event("result", stage="wish", ok=False, star=star_name,
                             reason="no_rotation_data")
            self._log("AutoFarm Wish：数据表没有 %s 的轮换楼层，跳过" % star_name)
            return None
        frame = self._grab_checked(0.3)
        if frame is None:
            return None
        if not self._recognizer.stargazing_wish_visible(frame):
            hit, waited = self._poll_frame(
                lambda f: self._recognizer.stargazing_wish_visible(f), 1.2)
            if not hit or waited is None:
                fid = diag.trace_frame(waited if waited is not None else frame,
                                       "Wish 入口持续不可见")
                diag.trace_event("page", stage="wish", ok=False,
                                 reason="entry_missing", star=star_name,
                                 frame=fid)
                shot = self._recognizer.save_shot(
                    waited if waited is not None else frame,
                    "AutoFarm wish entry missing", force=True)
                self._log("AutoFarm Wish 入口持续不可见（1.2s），跳过选列%s"
                          % ((" ｜ 截图：" + shot) if shot else ""))
                return None
            frame = waited
        if not self._recognizer.wish_popup_open(frame):
            self._af_click(STARGAZING_WISH_POS, press_ms=40)
            hit, frame = self._poll_frame(
                lambda f: self._recognizer.wish_popup_open(f), 1.3)
            if not hit:
                self._af_click(STARGAZING_WISH_POS, press_ms=40)
                hit, frame = self._poll_frame(
                    lambda f: self._recognizer.wish_popup_open(f), 1.0)
            if not hit or frame is None:
                fid = diag.trace_frame(frame, "Wish 弹窗未打开")
                diag.trace_event("page", stage="wish", ok=False,
                                 reason="popup_open_fail", star=star_name,
                                 frame=fid)
                self._log("AutoFarm Wish 弹窗未打开，跳过选列")
                return None
        active = self._recognizer.wish_active_column(frame)
        locked = active == rot
        if locked:
            diag.trace_event("decision", stage="wish", ok=True,
                             star=star_name, action="already_locked",
                             active=active, rotation=rot)
            self._log("AutoFarm Wish 已锁定且当前列=%s（%s 第 %d 层），不点列按钮"
                      % (active, star_name, floor))
        else:
            self._af_click(STARGAZING_WISH_ROTATION_POS[rot], press_ms=40)
            hit, after = self._poll_frame(
                lambda f: self._recognizer.wish_active_column(f) == rot, 1.6)
            if hit:
                locked = True
                diag.trace_event("decision", stage="wish", ok=True,
                                 star=star_name, action="set_column",
                                 active=active, rotation=rot)
                self._log("AutoFarm Wish 已锁定列 %s（%s 第 %d 层，负面标志 %d 个）"
                          % (rot, star_name, floor, neg))
            else:
                fid = diag.trace_frame(after, "Wish 列未变绿")
                diag.trace_event("result", stage="wish", ok=False,
                                 star=star_name, reason="lock_not_verified",
                                 rotation=rot, frame=fid)
                shot = self._recognizer.save_shot(after, "AutoFarm wish lock fail", force=True)
                self._log("AutoFarm Wish 点列 %s 未复核到绿底%s"
                          % (rot, (" ｜ 截图：" + shot) if shot else ""))
        # 只能用 Wish 图标关闭弹窗
        self._af_click(STARGAZING_WISH_POS, press_ms=40)
        hit, _after = self._poll_frame(
            lambda f: not self._recognizer.wish_popup_open(f), 1.2)
        if not hit:
            self._af_click(STARGAZING_WISH_POS, press_ms=40)
            self._sleep(0.35)
        return rot if locked else None

    def _af_buy_located_star(self, card: dict, star_name: str, max_clicks: int = 50) -> int:
        """星卡已定位：购买按钮亮红时连续点击，每次点击等级 +1（无二次确认）。"""
        if card.get("buy_state") == "green":
            diag.trace_event("decision", stage="buy_star", ok=False,
                             star=star_name, action="no_buy",
                             reason="already_maxed")
            self._log("AutoFarm %s 已满级（Maxed），不点击购买" % star_name)
            return 0
        if card.get("buy_state") != "red":
            diag.trace_event("decision", stage="buy_star", ok=False,
                             star=star_name, action="no_buy",
                             reason="not_red", state=card.get("buy_state"))
            self._log("AutoFarm %s 购买按钮非亮红（%s），不点击" % (star_name, card.get("buy_state")))
            return 0
        bought = 0
        buy_pt = card["buy_pos"]
        for _ in range(max(1, int(max_clicks or 1))):
            if self._stop_flag.is_set() or self._round_invalid:
                break
            self._af_click(buy_pt, press_ms=40)
            bought += 1
            if not self._sleep(0.32):
                break
            frame = self._grab_checked(0.25)
            if frame is None:
                break
            cur = next((c for c in self._recognizer.read_visible_star_cards(frame)
                        if c["name"] == star_name), None)
            if cur is None or cur.get("buy_state") != "red":
                break
        diag.trace_event("result", stage="buy_star", ok=True, star=star_name,
                         bought=bought)
        self._log("AutoFarm 已升级 %s 共 %d 级（点击即 +1，无二次确认）" % (star_name, bought))
        return bought

    def _stargazing_buy_star_levels(self, star_name: str, max_clicks: int = 50) -> int:
        """独立入口：进 Stars 页（含隐藏满级处理）定位并升级后回主界面。"""
        if not self._stargazing_enter("stars", "AutoFarm"):
            return 0
        bought = 0
        try:
            ok, _frame = self._stargazing_ensure_hide_maxed()
            if not ok:
                return 0
            card, last = self._stargazing_locate_star_card(star_name)
            if card is None:
                shot = self._recognizer.save_shot(last, "AutoFarm star card miss", force=True)
                self._log("AutoFarm 未定位到星卡 %s%s"
                          % (star_name, (" ｜ 截图：" + shot) if shot else ""))
                return 0
            bought = self._af_buy_located_star(card, star_name, max_clicks)
            return bought
        finally:
            self._stargazing_exit()

    # ---------- 黑洞与 Currencies 数值反查

    def _af_open_currencies(self) -> bool:
        self._af_click(MINECART_ENTRY_POS)
        hit, frame = self._poll_frame(
            lambda f: self._recognizer.currencies_panel_open(f), 1.5)
        if not hit:
            self._af_click(MINECART_ENTRY_POS)
            hit, frame = self._poll_frame(
                lambda f: self._recognizer.currencies_panel_open(f), 1.2)
        if not hit:
            fid = diag.trace_frame(frame, "Currencies 弹窗未打开")
            diag.trace_event("page", stage="currencies_open", ok=False,
                             reason="open_failed", frame=fid)
            shot = self._recognizer.save_shot(frame, "AutoFarm currencies open fail", force=True)
            self._log("AutoFarm 顶栏矿车 Currencies 弹窗未打开%s"
                      % ((" ｜ 截图：" + shot) if shot else ""))
            return False
        diag.trace_event("page", stage="currencies_open", ok=True)
        return True

    def _af_close_currencies(self):
        self._af_click(MINECART_CLOSE_POS)
        hit, _f = self._poll_frame(
            lambda f: not self._recognizer.currencies_panel_open(f), 1.2)
        if not hit:
            self._af_click(MINECART_CLOSE_POS)
            self._poll_frame(lambda f: not self._recognizer.currencies_panel_open(f), 1.0)

    def _af_select_currencies_tab(self, tab_idx: int) -> bool:
        frame = self._grab_checked(0.25)
        if frame is not None and self._recognizer.currencies_tab_selected(frame, tab_idx):
            return True
        self._af_click((356 + 100 * int(tab_idx), 200), press_ms=40)
        hit, _f = self._poll_frame(
            lambda f: self._recognizer.currencies_tab_selected(f, tab_idx), 1.2)
        return bool(hit)

    def _af_read_currencies_stars(self) -> tuple[list[dict] | None, str]:
        """主界面顶栏矿车 → 只切 Stars 页签逐行 OCR 23 颗星（末尾空白行按未解锁占位）。"""
        if self._stop_flag.is_set() or self._round_invalid:
            return None, "已中止"
        if not self._ensure_main("AutoFarm"):
            return None, "不在主界面"
        opened = False
        try:
            if not self._af_open_currencies():
                diag.trace_event("result", stage="currencies_stars", ok=False,
                                 reason="panel_open_failed")
                return None, "Currencies 弹窗未打开"
            opened = True
            if not self._af_select_currencies_tab(5):
                diag.trace_event("page", stage="currencies_tab", ok=False,
                                 tab=5, reason="select_failed")
                return None, "Currencies 页签 6 切换失败"
            rows = []
            for _ in range(3):
                frame = self._grab_checked(0.3)
                cur = (self._recognizer.read_currencies_rows(frame, 5)
                       if frame is not None else [])
                if len(cur) > len(rows):
                    rows = cur
                elif cur:
                    for idx, row in enumerate(cur):
                        if (idx < len(rows) and rows[idx].get("value") is None
                                and row.get("value") is not None):
                            rows[idx] = row
                need_retry = not rows or len(rows) != len(STAR_NAMES)
                if not need_retry:
                    last_val_idx = max(
                        (idx for idx, row in enumerate(rows)
                         if row.get("value") is not None), default=-1)
                    if last_val_idx < 0:
                        need_retry = True
                    else:
                        for idx, row in enumerate(rows):
                            if idx <= last_val_idx:
                                if row.get("value") is None:
                                    need_retry = True
                                    break
                            elif str(row.get("raw") or "").strip():
                                need_retry = True
                                break
                if not need_retry:
                    break
            if not rows:
                diag.trace_event("read", stage="currencies_stars", ok=False,
                                 reason="no_rows")
                return None, "Stars 页 OCR 无数据"
            diag.trace_event("read", stage="currencies_stars", ok=True,
                             rows=len(rows), expected=len(STAR_NAMES),
                             unlocked=sum(1 for r in rows
                                          if r.get("value") is not None))
            return rows, ""
        finally:
            if opened and not self._stop_flag.is_set() and not self._round_invalid:
                self._af_close_currencies()
                if self._page_state() != "main":
                    self._back_to_main(quiet=True)

    def _af_read_currencies_lists(self) -> tuple[list[dict] | None, list[dict] | None, str]:
        """主界面顶栏矿车 → 页签 1 Veins / 页签 6 Stars 逐行 OCR 数量。

        两者都按「最后一个有值行前的连续有值段 = 已解锁前缀，其后空白行 = 未解锁占位」
        校验，最多补读 3 帧；校验不通过时返回失败，不拿半截数据反查。
        """
        if self._stop_flag.is_set() or self._round_invalid:
            return None, None, "已中止"
        if not self._ensure_main("AutoFarm"):
            return None, None, "不在主界面"
        opened = False

        def _read_checked(tab: int, expected: int, label: str):
            rows: list[dict] = []
            for _ in range(3):
                frame = self._grab_checked(0.3)
                cur = self._recognizer.read_currencies_rows(frame, tab) if frame is not None else []
                if len(cur) > len(rows):
                    rows = cur
                elif cur:
                    for idx, row in enumerate(cur):
                        if (idx < len(rows) and rows[idx].get("value") is None
                                and row.get("value") is not None):
                            rows[idx] = row
                if rows and not currency_unlock_rows_error(rows, expected):
                    return rows, ""
            if not rows:
                return None, "%s 页 OCR 无数据" % label
            return None, currency_unlock_rows_error(rows, expected) or ("%s 页 OCR 异常" % label)

        try:
            if not self._af_open_currencies():
                diag.trace_event("result", stage="currencies_lists", ok=False,
                                 reason="panel_open_failed")
                return None, None, "Currencies 弹窗未打开"
            opened = True
            if not self._af_select_currencies_tab(0):
                diag.trace_event("page", stage="currencies_tab", ok=False,
                                 tab=0, reason="select_failed")
                return None, None, "Currencies 页签 1 切换失败"
            veins, verr = _read_checked(0, len(CURRENCIES_VEIN_NAMES), "Veins")
            if veins is None:
                diag.trace_event("read", stage="currencies_lists", ok=False,
                                 tab="veins", error=verr)
                return None, None, "Veins 页 %s" % verr
            if not self._af_select_currencies_tab(5):
                diag.trace_event("page", stage="currencies_tab", ok=False,
                                 tab=5, reason="select_failed")
                return None, None, "Currencies 页签 6 切换失败"
            stars, serr = _read_checked(5, len(STAR_NAMES), "Stars")
            if stars is None:
                diag.trace_event("read", stage="currencies_lists", ok=False,
                                 tab="stars", error=serr)
                return None, None, "Stars 页 %s" % serr
            diag.trace_event("read", stage="currencies_lists", ok=True,
                             veins=len(veins), stars=len(stars))
            return veins, stars, ""
        finally:
            if opened and not self._stop_flag.is_set() and not self._round_invalid:
                self._af_close_currencies()
                if self._page_state() != "main":
                    self._back_to_main(quiet=True)

    def _af_read_blackhole_requirements(self):
        """进 Stargazing → Black Hole 读三槽（读后回主界面）。"""
        diag.trace_event("step", stage="blackhole_read")
        if not self._stargazing_enter("black_hole", "AutoFarm"):
            diag.trace_event("result", stage="blackhole_read", ok=False,
                             reason="enter_blackhole_failed")
            return None, "无法进入 Black Hole 页面"
        last = None
        try:
            for _ in range(3):
                frame = self._grab_checked(0.3)
                if frame is None:
                    continue
                last = frame
                reqs, err = self._recognizer.read_black_hole_requirements(frame)
                if reqs is not None:
                    diag.trace_event("read", stage="blackhole_read", ok=True,
                                     slots=reqs)
                    return reqs, ""
                if not self._sleep(0.25):
                    diag.trace_event("read", stage="blackhole_read", ok=False,
                                     reason="stopped")
                    return None, "已中止"
            fid = diag.trace_frame(last, "黑洞槽位未读出")
            diag.trace_event("read", stage="blackhole_read", ok=False,
                             reason="unreadable", error=err or "",
                             frame=fid)
            shot = self._recognizer.save_shot(last, "AutoFarm blackhole unread", force=True)
            return None, ("%s%s" % (err or "黑洞槽位 OCR 失败",
                                    (" ｜ 截图：" + shot) if shot else ""))
        finally:
            self._stargazing_exit()

    def _stargazing_feed_black_hole(self) -> str:
        """三槽达标且 Feed 亮起时对 Feed 双连点一次（0.10 秒批内两击）。"""
        diag.trace_event("step", stage="blackhole_feed")
        if not self._stargazing_enter("black_hole", "AutoFarm"):
            diag.trace_event("result", stage="blackhole_feed", ok=False,
                             reason="enter_blackhole_failed")
            return "error"
        try:
            frame = self._grab_checked(0.3)
            reqs, err = (self._recognizer.read_black_hole_requirements(frame)
                         if frame is not None else (None, "截不到图"))
            if reqs is None:
                fid = diag.trace_frame(frame, "Feed 前复核失败")
                diag.trace_event("read", stage="blackhole_feed", ok=False,
                                 reason="requirements_unreadable", error=err,
                                 frame=fid)
                shot = self._recognizer.save_shot(frame, "AutoFarm feed unread", force=True)
                self._log("AutoFarm 黑洞 Feed 前复核失败：%s%s"
                          % (err, (" ｜ 截图：" + shot) if shot else ""))
                return "error"
            if not all(r["cur"] >= r["need"] for r in reqs):
                diag.trace_event("decision", stage="blackhole_feed", ok=False,
                                 action="no_feed", reason="shortage",
                                 slots=reqs)
                self._log("AutoFarm 黑洞三槽尚有缺口，不点 Feed")
                return "not_ready"
            state = self._recognizer.black_hole_feed_state(frame)
            if state != "ready":
                fid = diag.trace_frame(frame, "Feed 按钮未亮起")
                diag.trace_event("decision", stage="blackhole_feed", ok=False,
                                 action="skip", reason="feed_state",
                                 state=state, frame=fid)
                shot = self._recognizer.save_shot(frame, "AutoFarm feed state", force=True)
                self._log("AutoFarm 黑洞三槽已达标，但 Feed 按钮状态=%s（未亮起/未实测），安全跳过不点击%s"
                          % (state, (" ｜ 截图：" + shot) if shot else ""))
                return "skipped"
            if not self._tap_pair(STARGAZING_BLACK_HOLE_FEED_POS):
                if self._stop_flag.is_set() or self._round_invalid:
                    return "aborted"
                diag.trace_event("result", stage="blackhole_feed", ok=False,
                                 reason="tap_failed")
                shot = self._recognizer.save_shot(frame, "AutoFarm feed fail", force=True)
                self._log("AutoFarm 黑洞 Feed 双连点下发失败%s"
                          % ((" ｜ 截图：" + shot) if shot else ""))
                return "error"
            if not self._sleep(0.35):
                return "aborted"
            diag.trace_event("result", stage="blackhole_feed", ok=True,
                             action="double_tap")
            self._log("AutoFarm 黑洞 Feed 已双连点一次（自动完成二次确认）")
            return "ok"
        finally:
            if not self._stop_flag.is_set() and not self._round_invalid:
                self._stargazing_exit()