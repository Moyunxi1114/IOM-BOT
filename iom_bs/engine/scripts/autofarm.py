# -*- coding: utf-8 -*-
"""AutoFarm 主脚本：state 读写、雕像 / 观星 / 黑洞三模式。"""

from __future__ import annotations

import json
import math
import os
import time

from ... import diag
from ...best_floor import recommend_for_target
from ...config import (
    AUTOFARM_BLACKHOLE_FEED_MODES, AUTOFARM_BLACKHOLE_FILL_ORDERS,
    AUTOFARM_MODES, AUTOFARM_STARGAZE_SUBMODES,
    AUTOFARM_STATE_PATH, AUTOFARM_STATUE_GEMS_FALLBACKS, BOMB_CELLS,
    STARGAZE_THRESHOLD_DEFAULT_UNIT, STARGAZE_THRESHOLD_DEFAULT_VALUE,
    STATUE_STAGES,
)
from ...game_json import (
    DRONE_SUIT_NAMES, format_game_number, game_unit_multiplier, parse_game_number,
)
from ...stargazing import load_stargazing_data, read_stargazing_progress
from ...statues import (
    STAR_NAMES, STAGE_TO_LEVEL, STATUE_SETS, STATUE_STAGE_WORDS, StatueStep,
    detect_active_statue_set, load_statue_costs, plan_remaining_steps,
    read_all_statue_progress, statue_progress_view,
)
from ...vision import (
    AUTO_BOMB_BUTTON_POS, AUTO_BOMB_PANEL_TEMPLATE, AUTO_BOMB_PANEL_THRESHOLD,
    AUTO_BOMB_PANEL_TOGGLE,
)
from ..recognizers.stargazing import resolve_blackhole_slots

AUTOFARM_STATE_SCHEMA = 1
# 主循环轮次冷却：AutoFarm 运行轮之后跳过的轮数（含运行轮每 4 轮跑 1 次）
AUTOFARM_ROUND_COOLDOWN = 3

DRONE_TEMPLATE_INDICES = {
    "bar": (1, 6, 7, 9, 10),
    "star": (0, 2, 5, 6, 10),
    "vein": (0, 4, 6, 7, 10),
}
AUTOFARM_FIXED_AUTO_BOMBS = {
    "vein": "Veinmorpher (G)",
    "star": "Veinmorpher (G)",
}
AUTO_BOMB_CELLS = {name: tuple(pos) for name, pos in BOMB_CELLS}

# ---------------------------------------------------------------- state 文件


def autofarm_default_state() -> dict:
    return {
        "schema": AUTOFARM_STATE_SCHEMA,
        "statue_wait": None,
    }


def _sanitize_statue_wait(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    status = str(raw.get("status") or "")
    if status not in ("waiting_gems", "ready_notified"):
        return None
    try:
        step = int(raw.get("step") or 0)
        set_id = int(raw.get("set") or 0)
    except (TypeError, ValueError):
        return None
    if step <= 0 or set_id <= 0:
        return None
    try:
        gems_need = float(raw.get("gems_need") or 0.0)
        recorded_at = float(raw.get("recorded_at") or 0.0)
    except (TypeError, ValueError):
        gems_need, recorded_at = 0.0, 0.0
    return {
        "set": set_id,
        "stage": str(raw.get("stage") or "gilded"),
        "step": step,
        "gems_need": gems_need,
        "status": status,
        "recorded_at": recorded_at,
    }


def load_autofarm_state(path: str = AUTOFARM_STATE_PATH) -> dict:
    """容错读取 AutoFarm state；缺失/损坏/字段非法按空记录。"""
    state = autofarm_default_state()
    if not path or not os.path.isfile(path):
        return state
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return state
    if not isinstance(raw, dict):
        return state
    state["statue_wait"] = _sanitize_statue_wait(raw.get("statue_wait"))
    return state


def save_autofarm_state(state: dict, path: str = AUTOFARM_STATE_PATH) -> bool:
    """临时文件 + fsync + os.replace 原子写入 state。"""
    clean = autofarm_default_state()
    if isinstance(state, dict):
        clean["statue_wait"] = _sanitize_statue_wait(state.get("statue_wait"))
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(clean, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


def clear_autofarm_records(path: str = AUTOFARM_STATE_PATH) -> dict:
    """清空 statue_wait 记录（保留 schema），并落盘。"""
    state = autofarm_default_state()
    save_autofarm_state(state, path)
    return state


# ---------------------------------------------------------------- 雕像成本表对照


def _approx_equal(a: float, b: float) -> bool:
    if a is None or b is None:
        return False
    scale = max(abs(float(a)), abs(float(b)), 1.0)
    return abs(float(a) - float(b)) <= 0.02 * scale


def find_raw_statue_row(costs: dict, set_id: int, stage: str, step_num: int) -> dict | None:
    rows = (((costs or {}).get("sets") or {}).get(str(int(set_id))) or {}).get(str(stage)) or []
    for row in rows:
        if int(row.get("step") or 0) == int(step_num):
            return row
    return None


def _raw_row_amounts(row: dict) -> tuple[list[float], float | None, float | None, float | None]:
    bars = []
    for item in row.get("bars") or []:
        val = parse_game_number(item.get("amount"))
        if val is not None:
            bars.append(float(val))
    veins = [parse_game_number(x.get("amount")) for x in (row.get("veins") or [])]
    stars = [parse_game_number(x.get("amount")) for x in (row.get("stars") or [])]
    vein = float(veins[0]) if veins and veins[0] is not None else None
    star = float(stars[0]) if stars and stars[0] is not None else None
    gems = float(row.get("gems") or 0.0)
    return sorted(bars), vein, star, gems


def statue_row_matches_conditions(conditions: list[dict], raw_row: dict) -> bool:
    """界面 6 格需求（3 Bar / Star / Vein / Gems）是否与成本表某行一致。"""
    if not conditions or len(conditions) < 6 or not raw_row:
        return False
    ui_bars = sorted(float(conditions[i]["need"]) for i in range(3))
    ui_star = float(conditions[3]["need"])
    ui_vein = float(conditions[4]["need"])
    ui_gems = float(conditions[5]["need"])
    bars, vein, star, gems = _raw_row_amounts(raw_row)
    if len(bars) != 3 or vein is None or star is None:
        return False
    return (all(_approx_equal(a, b) for a, b in zip(ui_bars, bars))
            and _approx_equal(ui_star, star)
            and _approx_equal(ui_vein, vein)
            and _approx_equal(ui_gems, gems))


def find_statue_row_for_conditions(conditions: list[dict], set_id: int,
                                   stage: str, costs: dict) -> dict | None:
    rows = (((costs or {}).get("sets") or {}).get(str(int(set_id))) or {}).get(str(stage)) or []
    for row in rows:
        if statue_row_matches_conditions(conditions, row):
            return row
    return None


def statue_step_from_raw(set_id: int, stage: str, raw_row: dict) -> StatueStep:
    bars, veins, stars = [], [], []
    for item in raw_row.get("bars") or []:
        val = parse_game_number(item.get("amount"))
        if val is not None and val > 0:
            bars.append((str(item["name"]), float(val), str(item["amount"])))
    for item in raw_row.get("veins") or []:
        val = parse_game_number(item.get("amount"))
        if val is not None and val > 0:
            veins.append((str(item["name"]), float(val), str(item["amount"])))
    for item in raw_row.get("stars") or []:
        val = parse_game_number(item.get("amount"))
        if val is not None and val > 0:
            stars.append((str(item["name"]), float(val), str(item["amount"])))
    world = {1: 1, 2: 3, 3: 4}.get(int(set_id), 1)
    return StatueStep(
        set_id=int(set_id), world=world, stage=str(stage),
        step=int(raw_row.get("step") or 0), bars=tuple(bars),
        veins=tuple(veins), stars=tuple(stars),
        gems=int(raw_row.get("gems") or 0),
    )


def find_statue_step_for_conditions(conditions: list[dict], costs: dict,
                                    stats: dict | None = None) -> StatueStep | None:
    """按界面 6 格需求在当前已解锁雕像组内匹配步骤（W1→W3→W4，normal→gilded→platinized）。"""
    if isinstance(stats, dict) and stats:
        worlds = int(float(stats.get("worlds_unlocked", 1) or 1))
        candidates = [
            (p.set_id, STAGE_TO_LEVEL.get(p.max_stage, 3))
            for p in read_all_statue_progress(stats, costs) if p.world <= worlds
        ]
    else:
        candidates = [(sid, len(STATUE_STAGES)) for sid, _w, _label in STATUE_SETS]
    for set_id, max_lv in candidates:
        for stage in STATUE_STAGES[:max_lv]:
            row = find_statue_row_for_conditions(conditions, set_id, stage, costs)
            if row is not None:
                return statue_step_from_raw(set_id, stage, row)
    return None


_STAGE_CN = {"bar": "Bar", "vein": "Vein", "star": "Star", "gilded": "镀金"}
_STAGE_CN = {
    "bar": "Bar", "vein": "Vein", "star": "Star",
    "normal": "建造", "gilded": "镀金", "platinized": "白金化",
}


def select_stargaze_target(rows: list[dict], threshold: float):
    """按 Currencies Stars 顺序选第一颗当前持有量 < 阈值的已解锁星。

    返回 (target_row_or_None, all_reached, err)。
    已解锁星是列表连续前缀：最后一个有值行之后空白行视为未解锁占位跳过；
    该行之前缺值/非空但解析失败、末尾行非空但解析失败、整表无数值都算读取失败。
    """
    if not isinstance(rows, list) or len(rows) != len(STAR_NAMES):
        return None, False, "星星行数异常（%s，应为 %d）" % (
            len(rows) if isinstance(rows, list) else "非列表", len(STAR_NAMES))
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            return None, False, "第 %d 行星数据异常" % (idx + 1)
    last_val_idx = max(
        (idx for idx, row in enumerate(rows) if row.get("value") is not None),
        default=-1)
    if last_val_idx < 0:
        return None, False, "未读到任何已解锁星星数值"
    target = None
    for idx, row in enumerate(rows):
        name = str(row.get("name") or STAR_NAMES[idx])
        value = row.get("value")
        raw = str(row.get("raw") or "").strip()
        if idx > last_val_idx:
            if raw:
                return None, False, "第 %d 行 %s 数值解析失败（%r）" % (idx + 1, name, raw)
            continue
        if value is None:
            if raw:
                return None, False, "第 %d 行 %s 数值解析失败（%r）" % (idx + 1, name, raw)
            return None, False, "第 %d 行 %s 未读到数值" % (idx + 1, name)
        if isinstance(value, bool):
            return None, False, "第 %d 行 %s 数值类型异常" % (idx + 1, name)
        try:
            num = float(value)
        except (TypeError, ValueError):
            return None, False, "第 %d 行 %s 数值类型异常" % (idx + 1, name)
        if not math.isfinite(num) or num < 0:
            return None, False, "第 %d 行 %s 数值非法" % (idx + 1, name)
        if target is None and num < float(threshold):
            target = dict(row, name=name)
    if target is not None:
        return target, False, ""
    return None, True, ""


def currency_unlock_rows_error(rows: list[dict], expected_count: int) -> str:
    """校验 Currencies 数值行：已解锁行是连续有值前缀，其后空白为未解锁占位。

    返回空串表示通过，否则为错误原因；行数必须等于 expected_count。
    """
    if not isinstance(rows, list) or len(rows) != int(expected_count):
        return "行数异常（%s，应为 %d）" % (
            len(rows) if isinstance(rows, list) else "非列表", int(expected_count))
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            return "第 %d 行数据异常" % (idx + 1)
    last_val_idx = max(
        (idx for idx, row in enumerate(rows) if row.get("value") is not None),
        default=-1)
    if last_val_idx < 0:
        return "未读到任何已解锁数值"
    for idx, row in enumerate(rows):
        name = str(row.get("name") or ("第 %d 行" % (idx + 1)))
        value = row.get("value")
        raw = str(row.get("raw") or "").strip()
        if idx > last_val_idx:
            if raw:
                return "第 %d 行 %s 数值解析失败（%r）" % (idx + 1, name, raw)
            continue
        if value is None:
            if raw:
                return "第 %d 行 %s 数值解析失败（%r）" % (idx + 1, name, raw)
            return "第 %d 行 %s 未读到数值" % (idx + 1, name)
        if isinstance(value, bool):
            return "第 %d 行 %s 数值类型异常" % (idx + 1, name)
        try:
            num = float(value)
        except (TypeError, ValueError):
            return "第 %d 行 %s 数值类型异常" % (idx + 1, name)
        if not math.isfinite(num) or num < 0:
            return "第 %d 行 %s 数值非法" % (idx + 1, name)
    return ""


def _world_step_label(world: int, stage: str, step: int) -> str:
    return "W%d %s第 %d 座" % (
        int(world), _STAGE_CN.get(stage, stage), int(step))


class AutoFarmScriptMixin:
    """AutoFarm 主脚本流程（依赖 GameActionsMixin 的动作原语）。"""

    def _af_read_mode(self, name: str = "AutoFarm") -> str:
        item = self._item_cfg(name)
        mode = str(item.get("mode") or "statue")
        return mode if mode in AUTOFARM_MODES else "statue"

    def _af_cfg_choice(self, name: str, key: str, choices, default: str) -> str:
        value = str(self._item_cfg(name).get(key) or "")
        return value if value in choices else default

    def _run_autofarm_action(self, name, item, last_run, done):
        last_run[name] = time.monotonic()
        mode = self._af_read_mode(name)
        diag.trace_event("step", stage="autofarm", mode=mode)
        self._log("AutoFarm 本轮开始（模式：%s）" % mode)
        if not self._ensure_main("AutoFarm"):
            diag.trace_event("result", stage="autofarm", ok=False,
                             reason="not_main", mode=mode)
            self._note_skip(name, "不在主界面")
            return self._finish_action(name, done)
        # 真正开跑的这一轮起算轮次冷却：接下来 AUTOFARM_ROUND_COOLDOWN 轮跳过 AutoFarm
        self._autofarm_ran_round_no = int(self._state.get("rounds_completed", 0) or 0)
        self._autofarm_cd_left = AUTOFARM_ROUND_COOLDOWN
        try:
            self._maybe_sync_game_json_before_round()
        except Exception as exc:
            diag.trace_event("result", stage="game_json_sync", ok=False,
                             reason="exception", error=str(exc)[:120])
            self._log("AutoFarm Game JSON 同步异常（继续本轮）：%s" % exc)
        state = load_autofarm_state()
        wait = state.get("statue_wait") or {}
        force_farm_for_wait = False
        if wait.get("status") == "waiting_gems":
            stats = self._af_game_stats()
            if not stats:
                self._log("AutoFarm 模式纠偏：缺少 Game JSON 缓存，无法校验雕像等待记录，本轮不切换")
            else:
                costs, _source = load_statue_costs()
                view = statue_progress_view(stats, costs, wait)
                valid_wait = view.wait if view is not None else None
                if valid_wait is None:
                    state["statue_wait"] = None
                    save_autofarm_state(state)
                    self._log("AutoFarm 模式纠偏：雕像等待记录与当前进度不一致，已清除旧记录并不切换")
                else:
                    force_farm_for_wait = True
                    frame = self._grab_checked(0.3)
                    gems, raw = self._read_top_gems(frame)
                    try:
                        need = float(valid_wait.get("gems_need") or 0.0)
                    except (TypeError, ValueError):
                        need = 0.0
                    fallback = self._af_cfg_choice(
                        name, "statue_gems_fallback",
                        AUTOFARM_STATUE_GEMS_FALLBACKS, "blackhole")
                    fallback_label = "黑洞模式" if fallback == "blackhole" else "观星模式"
                    if gems is None:
                        self._log("AutoFarm 模式纠偏：顶栏钻石读取失败（%r），不切换" % raw)
                    elif need > 0 and mode == "statue" and gems < need:
                        self._set_item_param(name, "mode", fallback)
                        mode = fallback
                        diag.trace_event("decision", stage="autofarm_mode",
                                         action="switch_mode", new_mode=mode,
                                         reason="gems_below_need",
                                         gems=format_game_number(gems),
                                         need=format_game_number(need))
                        self._log("AutoFarm 模式纠偏：顶栏钻石 %s < 需求 %s，已切到%s"
                                  % (format_game_number(gems), format_game_number(need),
                                     fallback_label))
                    elif need > 0 and mode in ("blackhole", "stargaze") and gems >= need:
                        self._set_item_param(name, "mode", "statue")
                        mode = "statue"
                        diag.trace_event("decision", stage="autofarm_mode",
                                         action="switch_mode", new_mode=mode,
                                         reason="gems_reached_need",
                                         gems=format_game_number(gems),
                                         need=format_game_number(need))
                        self._log("AutoFarm 模式纠偏：顶栏钻石 %s ≥ 需求 %s，已切回雕像模式"
                                  % (format_game_number(gems), format_game_number(need)))
        if mode == "statue":
            self._autofarm_statue(name, state)
        elif mode == "stargaze":
            self._autofarm_stargaze(name, forced_farm=force_farm_for_wait)
        else:
            self._autofarm_blackhole(name)
        diag.trace_event("result", stage="autofarm", ok=True, mode=mode)
        return self._finish_action(name, done)

    # ---------- Auto 炸弹切换

    def _af_auto_bomb_fail(self, frame, target: str, stage_label: str, reason: str,
                           prefix: str = "AutoFarm"):
        tag = ("%s %s" % (prefix, stage_label)).strip()
        fid = diag.trace_frame(frame, "自动炸弹切换失败")
        diag.trace_event("result", stage="auto_bomb", ok=False, target=target,
                         stage_label=stage_label, reason=reason,
                         prefix=prefix, frame=fid)
        shot = self._recognizer.save_shot(
            frame, "AutoFarm auto bomb fail", force=True,
            detail={"stage": stage_label, "target": target, "reason": reason})
        self._log("%s 自动炸弹切换失败（目标 %s）：%s%s"
                  % (tag, target, reason, diag.shot_suffix(shot)))

    def _af_close_auto_bomb_panel(self, is_open) -> bool:
        for _ in range(2):
            self._af_click(AUTO_BOMB_PANEL_TOGGLE)
            hit, _frame = self._poll_frame(lambda f: not is_open(f), 1.0)
            if hit:
                return True
        return False

    def _af_ensure_auto_bomb(self, target: str, stage_label: str,
                             prefix: str = "AutoFarm") -> bool:
        """资源阶段最后一步：打开 Bomb 面板，把左上角 Auto 切到目标炸弹并确认绿底 Stop。"""
        tag = ("%s %s" % (prefix, stage_label)).strip()
        diag.trace_event("step", stage="auto_bomb", target=target,
                         stage_label=stage_label, prefix=prefix)
        pos = AUTO_BOMB_CELLS.get(target)
        if pos is None:
            diag.trace_event("result", stage="auto_bomb", ok=False,
                             target=target, reason="unknown_bomb")
            self._log("%s 自动炸弹：未知炸弹 %s，跳过" % (tag, target))
            return False
        if self._stop_flag.is_set() or self._round_invalid:
            return False
        if not self._ensure_main(prefix):
            diag.trace_event("result", stage="auto_bomb", ok=False,
                             target=target, reason="not_main")
            self._log("%s 自动炸弹：不在主界面，跳过" % tag)
            return False
        tpl = self._template_for_match(AUTO_BOMB_PANEL_TEMPLATE)
        if tpl is None:
            diag.trace_event("result", stage="auto_bomb", ok=False,
                             target=target, reason="template_missing")
            self._log("%s 自动炸弹：缺少 %s 模板，跳过"
                      % (tag, AUTO_BOMB_PANEL_TEMPLATE))
            return False

        def is_open(f):
            return (f is not None
                    and self._recognizer.panel_open(f, tpl, AUTO_BOMB_PANEL_THRESHOLD))

        frame = self._grab_checked(0.2)
        panel_open = is_open(frame)
        if not panel_open:
            before_fp = self._device.fingerprint(frame) if frame is not None else None
            self._af_click(AUTO_BOMB_PANEL_TOGGLE)
            hit, frame = self._poll_frame(is_open, 1.0)
            if not hit:
                if before_fp is not None and frame is not None:
                    self._recovery.note_frozen(
                        before_fp, self._device.fingerprint(frame), "打开自动炸弹面板")
                self._af_auto_bomb_fail(frame, target, stage_label, "打不开炸弹面板",
                                        prefix=prefix)
                return False
            panel_open = True

        last_frame = frame
        try:
            state = self._recognizer.read_auto_bomb_state(frame)
            selected = False
            if state not in ("running", "stopped"):
                # 面板刚打开且尚未选炸弹时左上角 Stop/Auto 不显示（如游戏进程重开后首次打开面板）：
                # 先点目标炸弹格选中，等按钮出现后再按红/绿态继续
                self._af_click(pos)
                selected = True
                hit, frame = self._poll_frame(
                    lambda f: self._recognizer.read_auto_bomb_state(f) in ("running", "stopped"),
                    1.2)
                last_frame = frame
                state = self._recognizer.read_auto_bomb_state(frame)
                if not hit:
                    self._af_auto_bomb_fail(
                        frame, target, stage_label,
                        "选中目标炸弹后 Stop/Auto 按钮状态未知（%s）" % state,
                        prefix=prefix)
                    return False

            def toggle_to(expect: str):
                last = frame
                for _ in range(2):
                    self._af_click(AUTO_BOMB_BUTTON_POS)
                    hit, last = self._poll_frame(
                        lambda f: self._recognizer.read_auto_bomb_state(f) == expect, 1.2)
                    if hit:
                        return True, last
                return False, last

            if not selected:
                self._af_click(pos)
            if state == "running":
                ok, last_frame = toggle_to("stopped")
                if not ok:
                    self._af_auto_bomb_fail(
                        last_frame, target, stage_label, "点 Stop 后未变为红底 Auto",
                        prefix=prefix)
                    return False
            ok, last_frame = toggle_to("running")
            if not ok:
                self._af_auto_bomb_fail(
                    last_frame, target, stage_label, "点 Auto 后未变为绿底 Stop",
                    prefix=prefix)
                return False
            if not self._af_close_auto_bomb_panel(is_open):
                self._af_auto_bomb_fail(
                    last_frame, target, stage_label, "切换成功但关闭炸弹面板失败",
                    prefix=prefix)
                return False
            panel_open = False
            diag.trace_event("result", stage="auto_bomb", ok=True,
                             target=target, stage_label=stage_label)
            self._log("%s 自动炸弹：已切到 %s（Auto 运行中）" % (tag, target))
            return True
        finally:
            if panel_open and not self._stop_flag.is_set() and not self._round_invalid:
                if not self._af_close_auto_bomb_panel(is_open):
                    self._log("%s 自动炸弹：失败后炸弹面板未能关闭" % tag)

    # ---------- 无人机模板

    def _af_apply_drone_template(self, key: str) -> bool:
        indices = DRONE_TEMPLATE_INDICES.get(key)
        if not indices:
            return False
        names = [DRONE_SUIT_NAMES[i] for i in indices if 0 <= i < len(DRONE_SUIT_NAMES)]
        return self._switch_drone_suits(names)

    # ---------- 雕像模式

    def _autofarm_statue(self, name: str, state: dict):
        costs, _source = load_statue_costs()
        stats = self._af_game_stats()
        if stats and state.get("statue_wait"):
            view = statue_progress_view(stats, costs, state.get("statue_wait"))
            if view is not None and view.wait is None:
                state["statue_wait"] = None
                save_autofarm_state(state)
                self._log("AutoFarm 雕像：旧等待记录与当前 Game JSON 进度不一致，已清除")
        steps = None
        active_prog = None
        if stats:
            active_prog = detect_active_statue_set(stats, costs)
            _prog, steps, warn = plan_remaining_steps(
                stats, active_prog.max_stage, 9, costs)
            if warn:
                self._log("AutoFarm 雕像：%s" % warn)
            if not steps:
                diag.trace_event("decision", stage="statue", action="disable",
                                 reason="all_complete", set_id=active_prog.set_id,
                                 world=active_prog.world,
                                 statue_stage=active_prog.max_stage)
                self._log("AutoFarm 雕像：W%d 9 座%s已完成，自动关闭 AutoFarm 开关"
                          % (active_prog.world,
                             STATUE_STAGE_WORDS.get(active_prog.max_stage,
                                                    active_prog.max_stage)))
                self._disable_item(name)
                return
        else:
            self._log("AutoFarm 雕像：缺少 Game JSON 缓存，降级按 Construct 条件区读取")
        conds, err = self._af_read_statue_conditions()
        if conds is None:
            diag.trace_event("read", stage="statue", ok=False,
                             reason="conditions_unreadable",
                             error=err or "")
            self._log("AutoFarm 雕像：Construct 条件区读取失败：%s" % err)
            self._note_skip(name, "条件区不可读")
            return
        step = steps[0] if steps else None
        wait = state.get("statue_wait")
        if wait and wait.get("status") == "ready_notified":
            rec_raw = find_raw_statue_row(costs, wait.get("set"), wait.get("stage"), wait.get("step"))
            if rec_raw is not None and statue_row_matches_conditions(conds, rec_raw):
                wait_world = {sid: w for sid, w, _label in STATUE_SETS}.get(
                    int(wait.get("set") or 0), step.world if step else 0)
                self._log("AutoFarm 雕像：仍在等待用户手动点 Gild Statue（%s），本轮跳过"
                          % _world_step_label(wait_world, str(wait.get("stage") or "gilded"),
                                              int(wait.get("step") or 0)))
                return
            state["statue_wait"] = None
            save_autofarm_state(state)
            self._log("AutoFarm 雕像：检测到用户已手动 Gild（条件区需求推进），清除达标记录继续下一座")
            # 缓存可能还没刷新：优先用界面条件重新匹配成本表当前步骤（可跨阶段/跨组）
            step = find_statue_step_for_conditions(conds, costs, stats) or step
        if step is None:
            step = find_statue_step_for_conditions(conds, costs, stats)
        if step is None:
            diag.trace_event("read", stage="statue", ok=False,
                             reason="step_unmatched")
            self._log("AutoFarm 雕像：界面条件与成本表无法匹配，本轮跳过")
            return
        raw_row = find_raw_statue_row(costs, step.set_id, step.stage, step.step)
        if raw_row is not None and not statue_row_matches_conditions(conds, raw_row):
            match_step = find_statue_step_for_conditions(conds, costs, stats)
            if match_step is not None:
                self._log("AutoFarm 雕像：界面需求与缓存步骤不一致，按界面匹配到 %s"
                          % match_step.label)
                step = match_step
            else:
                self._log("AutoFarm 雕像：界面需求与成本表不一致，以界面读数为准继续")
        label = _world_step_label(step.world, step.stage, step.step)
        diag.trace_event("step", stage="statue_step", set_id=step.set_id,
                         world=step.world, statue_stage=step.stage,
                         step=step.step, label=label)

        def satisfied(cond):
            cur, need = float(cond["cur"]), float(cond["need"])
            return cur >= need - max(1e-9, abs(need) * 1e-9)

        # 1) Bar 阶段：按界面 3 格需求金额匹配成本表 Bar 名（不假设顺序一致）
        bar_missing = []
        for idx in range(3):
            cond = conds[idx]
            if not satisfied(cond):
                need = float(cond["need"])
                hits = [b for b in step.bars if _approx_equal(b[1], need)]
                if len(hits) == 1:
                    bar_name = hits[0][0]
                else:
                    idx_fallback = idx if idx < len(step.bars) else None
                    bar_name = step.bars[idx_fallback][0] if idx_fallback is not None else None
                if not bar_name:
                    self._log("AutoFarm 雕像 %s：第 %d 格 Bar 需求 %s 无法对应成本表 Bar 名，本轮跳过"
                              % (label, idx + 1, format_game_number(need)))
                    return
                gap = (need - float(cond["cur"])) / max(1e-9, need)
                bar_missing.append((gap, idx, bar_name))
        if bar_missing:
            gap, idx, bar_name = max(bar_missing, key=lambda x: (x[0], -x[1]))
            diag.trace_event("decision", stage="statue_resource",
                             resource="bar", name=bar_name, stage_label=label,
                             gap=round(float(gap), 3))
            self._log("AutoFarm 雕像 %s：Bar %s 未达标（缺口 %.1f%%），进入刷 Bar 流程"
                      % (label, bar_name, gap * 100.0))
            ok = self._af_apply_resource_stage("bar", bar_name, label)
            diag.trace_event("result", stage="statue_resource", ok=bool(ok),
                             resource="bar", name=bar_name, stage_label=label)
            if ok:
                self._record_hits(name, 1)
            return
        # 2) Vein 阶段
        if len(step.veins) and not satisfied(conds[4]):
            vein_name = step.veins[0][0]
            diag.trace_event("decision", stage="statue_resource",
                             resource="vein", name=vein_name,
                             stage_label=label)
            self._log("AutoFarm 雕像 %s：Vein %s 未达标，进入刷 Vein 流程" % (label, vein_name))
            ok = self._af_apply_resource_stage("vein", vein_name, label)
            diag.trace_event("result", stage="statue_resource", ok=bool(ok),
                             resource="vein", name=vein_name,
                             stage_label=label)
            if ok:
                self._record_hits(name, 1)
            return
        # 3) Star 阶段
        if len(step.stars) and not satisfied(conds[3]):
            star_name = step.stars[0][0]
            diag.trace_event("decision", stage="statue_resource",
                             resource="star", name=star_name,
                             stage_label=label)
            self._log("AutoFarm 雕像 %s：Star %s 未达标，进入星星资源公共流程" % (label, star_name))
            ok = self._af_star_resource_flow(star_name, config=True)
            diag.trace_event("result", stage="statue_resource", ok=bool(ok),
                             resource="star", name=star_name,
                             stage_label=label)
            if ok:
                self._record_hits(name, 1)
            return
        # 4) Bar / Vein / Star 全齐 → 钻石判断
        gems_cond = conds[5]
        gems_need = float(step.gems or gems_cond["need"])
        if not _approx_equal(gems_need, float(gems_cond["need"])):
            self._log("AutoFarm 雕像 %s：成本表钻石 %s 与界面 Gems 格 %s 不一致，以界面/成本表为准"
                      % (label, format_game_number(gems_need),
                         format_game_number(float(gems_cond["need"]))))
        ui_gems_ok = satisfied(gems_cond)
        frame = self._grab_checked(0.3)
        top_gems, _raw = self._read_top_gems(frame)
        top_ok = True
        if top_gems is not None and top_gems < gems_need:
            top_ok = False
        if not ui_gems_ok or not top_ok:
            if top_gems is not None and ui_gems_ok and not top_ok:
                self._log("AutoFarm 雕像 %s：顶栏钻石 %s 与 Gems 格不一致，按未满足处理"
                          % (label, format_game_number(top_gems)))
            state["statue_wait"] = {
                "set": step.set_id, "stage": step.stage, "step": step.step,
                "gems_need": gems_need, "status": "waiting_gems",
                "recorded_at": time.time(),
            }
            save_autofarm_state(state)
            fallback = self._af_cfg_choice(
                name, "statue_gems_fallback",
                AUTOFARM_STATUE_GEMS_FALLBACKS, "blackhole")
            fallback_label = "黑洞模式" if fallback == "blackhole" else "观星模式"
            diag.trace_event("decision", stage="statue_gems",
                             action="fallback", stage_label=label,
                             top_gems=format_game_number(top_gems)
                             if top_gems is not None else "",
                             need=format_game_number(gems_need),
                             fallback=fallback)
            self._log("AutoFarm 雕像 %s：Bar/Vein/Star 已齐但钻石不足（顶栏 %s / 需求 %s），"
                      "记录 waiting_gems 并切到%s"
                      % (label, format_game_number(top_gems),
                         format_game_number(gems_need), fallback_label))
            self._set_item_param(name, "mode", fallback)
            return
        state["statue_wait"] = {
            "set": step.set_id, "stage": step.stage, "step": step.step,
            "gems_need": gems_need, "status": "ready_notified",
            "recorded_at": time.time(),
        }
        save_autofarm_state(state)
        diag.trace_event("result", stage="statue_gems", ok=True,
                         action="ready_notified", stage_label=label,
                         top_gems=format_game_number(top_gems)
                         if top_gems is not None else "",
                         need=format_game_number(gems_need))
        self._log("AutoFarm 雕像 %s 六项条件已齐（顶栏钻石 %s）：请手动点 Gild Statue！"
                  "脚本不代点、不切模式、不关 AutoFarm"
                  % (label, format_game_number(top_gems)))

    def _af_apply_resource_stage(self, stage: str, resource_name: str,
                                 step_label: str) -> bool:
        diag.trace_event("step", stage="resource_stage", kind=stage,
                         resource=resource_name, step_label=step_label)
        stats = self._af_game_stats()
        if not stats:
            diag.trace_event("result", stage="resource_stage", ok=False,
                             kind=stage, resource=resource_name,
                             reason="no_game_json")
            self._log("AutoFarm %s：缺少 Game JSON 缓存，无法计算 %s 推荐楼层，本轮跳过"
                      % (step_label, resource_name))
            return False
        kind = "ore" if stage == "bar" else "vein"
        try:
            rec = recommend_for_target(stats, kind, resource_name, show_w4=True)
        except Exception as exc:
            diag.trace_event("result", stage="resource_stage", ok=False,
                             kind=stage, resource=resource_name,
                             reason="best_floor_error", error=str(exc)[:120])
            self._log("AutoFarm %s：best floor 计算异常（%s）：%s"
                      % (step_label, resource_name, exc))
            return False
        floor = rec.best_floor
        if floor is None:
            diag.trace_event("result", stage="resource_stage", ok=False,
                             kind=stage, resource=resource_name,
                             reason="no_floor", warning=rec.warning or "")
            self._log("AutoFarm %s：%s 无推荐楼层（%s）"
                      % (step_label, resource_name, rec.warning or "可能未解锁"))
            return False
        self._log("AutoFarm %s：%s 推荐第 %d 层（%s）"
                  % (step_label, resource_name, int(floor), rec.recommended_bomb))
        self._af_apply_drone_template(stage)
        floor_ok = self._switch_floor(int(floor))
        bomb = ((rec.recommended_bomb if stage == "bar"
                 else AUTOFARM_FIXED_AUTO_BOMBS.get(stage, ""))
                if floor_ok else "")
        bomb_ok = self._af_ensure_auto_bomb(bomb, stage) if floor_ok else False
        diag.trace_event("result", stage="resource_stage", ok=bool(floor_ok),
                         kind=stage, resource=resource_name,
                         step_label=step_label, floor=int(floor),
                         bomb=bomb, bomb_ok=bool(bomb_ok))
        return bool(floor_ok)

    # ---------- 星星资源公共流程 / 观星模式

    def _af_star_resource_flow(self, star_name: str, *,
                               config: bool = True) -> bool:
        diag.trace_event("step", stage="star_resource", star=star_name,
                         config=config)
        data, _src = load_stargazing_data()
        if not data or not data.get("star_floors"):
            diag.trace_event("result", stage="star_resource", ok=False,
                             star=star_name, reason="no_star_floors")
            self._log("AutoFarm 星星流程：stargazing_data 缺少 star_floors，无法选 Wish 列")
            return False
        if not self._stargazing_enter("stars", "AutoFarm"):
            diag.trace_event("result", stage="star_resource", ok=False,
                             star=star_name, reason="enter_failed")
            return False
        follow_ok = False
        rot = None
        try:
            if not self._stargazing_disable_hide_maxed():
                diag.trace_event("result", stage="star_resource", ok=False,
                                 star=star_name, reason="hide_off_failed")
                self._log("AutoFarm 星星流程：关闭隐藏满级失败，跳过")
                return False
            card, last = self._stargazing_locate_star_card(star_name)
            if card is None:
                fid = diag.trace_frame(last, "星卡定位失败")
                diag.trace_event("result", stage="star_resource", ok=False,
                                 star=star_name, reason="locate_failed",
                                 frame=fid)
                shot = self._recognizer.save_shot(
                    last, "AutoFarm star locate fail", force=True,
                    detail={"star": star_name})
                self._log("AutoFarm 星星流程：未定位到星卡 %s%s"
                          % (star_name, diag.shot_suffix(shot)))
                return False
            follow_ok = self._stargazing_follow_located_card(card, star_name)
            rot = self._stargazing_apply_wish(star_name, data)
        finally:
            self._stargazing_exit()
        drone_ok = False
        if config:
            drone_ok = self._af_apply_drone_template("star")
            self._af_ensure_auto_bomb(AUTOFARM_FIXED_AUTO_BOMBS["star"], "star")
            ok = bool((follow_ok or rot) and drone_ok)
        else:
            ok = bool(follow_ok or rot)
        diag.trace_event("result", stage="star_resource", ok=ok,
                         star=star_name, follow_ok=bool(follow_ok),
                         wish=rot, drone_ok=bool(drone_ok), config=config)
        return ok

    def _autofarm_stargaze(self, name: str, *, forced_farm: bool = False):
        submode = self._af_cfg_choice(
            name, "stargaze_submode", AUTOFARM_STARGAZE_SUBMODES, "farm")
        diag.trace_event("step", stage="stargaze", submode=submode,
                         forced_farm=bool(forced_farm))
        if forced_farm:
            if submode != "farm":
                self._log("AutoFarm 观星：雕像等待钻石期间强制走刷取资源（忽略升级星星子模式）")
            self._autofarm_stargaze_farm(name, waiting_guard=True)
            return
        if submode == "upgrade":
            self._autofarm_stargaze_upgrade(name)
        else:
            self._autofarm_stargaze_farm(name, waiting_guard=False)

    def _autofarm_stargaze_farm(self, name: str, *, waiting_guard: bool = False):
        cfg = self._item_cfg(name)
        diag.trace_event("step", stage="stargaze_farm", name=name,
                         waiting_guard=bool(waiting_guard))
        if waiting_guard:
            self._log("AutoFarm 观星：正在为雕像等待钻石，本轮强制走刷取资源"
                      "（不购买升级、不自动关闭）")
        try:
            threshold_value = float(cfg.get(
                "stargaze_threshold_value", STARGAZE_THRESHOLD_DEFAULT_VALUE))
        except (TypeError, ValueError):
            threshold_value = STARGAZE_THRESHOLD_DEFAULT_VALUE
        threshold_unit = str(cfg.get(
            "stargaze_threshold_unit", STARGAZE_THRESHOLD_DEFAULT_UNIT) or
            STARGAZE_THRESHOLD_DEFAULT_UNIT).strip().lower()
        mult = game_unit_multiplier(threshold_unit)
        if not math.isfinite(threshold_value) or threshold_value <= 0 or mult is None:
            diag.trace_event("result", stage="stargaze_farm", ok=False,
                             reason="bad_threshold",
                             threshold_value=str(threshold_value),
                             threshold_unit=threshold_unit)
            self._log("AutoFarm 观星：阈值配置非法（%s %s），跳过本轮不关闭开关"
                      % (threshold_value, threshold_unit))
            self._note_skip(name, "观星阈值配置非法")
            return
        threshold = threshold_value * mult
        threshold_label = "%.2f %s" % (threshold_value, threshold_unit)
        rows, err = self._af_read_currencies_stars()
        if rows is None:
            diag.trace_event("result", stage="stargaze_farm", ok=False,
                             reason="currencies_unreadable", error=err)
            self._log("AutoFarm 观星：Currencies Stars 列表读取失败：%s" % err)
            self._note_skip(name, "Currencies 列表不可读")
            return
        target, all_reached, err = select_stargaze_target(rows, threshold)
        if err:
            diag.trace_event("read", stage="stargaze_target", ok=False,
                             error=err)
            self._log("AutoFarm 观星：Currencies Stars 列表数值异常：%s" % err)
            self._note_skip(name, "Currencies 数值不可用")
            return
        if all_reached:
            unlocked = sum(1 for r in rows if r.get("value") is not None)
            diag.trace_event("result", stage="stargaze_farm",
                             ok=bool(waiting_guard),
                             action="waiting" if waiting_guard else "disable",
                             reason="all_reached",
                             threshold=threshold_label, unlocked=unlocked)
            if waiting_guard:
                self._log("AutoFarm 观星：全部已解锁星星达到阈值（阈值=%s，已解锁 %d 颗），"
                          "但仍在等雕像钻石，保持 AutoFarm 开启等待切回雕像"
                          % (threshold_label, unlocked))
                return
            self._log("AutoFarm 观星：全部已解锁星星达到阈值（阈值=%s，已解锁 %d 颗），"
                      "自动关闭 AutoFarm 开关" % (threshold_label, unlocked))
            self._disable_item(name)
            return
        target_label = str(target.get("name") or "")
        try:
            held = float(target.get("value"))
        except (TypeError, ValueError):
            held = 0.0
        diag.trace_event("read", stage="stargaze_target", ok=True,
                         star=target_label, held=format_game_number(held),
                         threshold=threshold_label, unlocked=sum(
                             1 for r in rows if r.get("value") is not None))
        self._log("AutoFarm 观星：Currencies 选出目标 %s（持有 %s < 阈值 %s），"
                  "只做跟随 + Wish，不点购买升级"
                  % (target_label, format_game_number(held), threshold_label))
        data, _src = load_stargazing_data()
        if not isinstance(data, dict):
            data = {}
        if not data.get("star_floors"):
            self._log("AutoFarm 观星：stargazing_data 缺少 star_floors，Wish 将跳过选列")
        if not self._stargazing_enter("stars", "AutoFarm"):
            diag.trace_event("result", stage="stargaze_farm", ok=False,
                             reason="enter_failed", star=target_label)
            self._note_skip(name, "无法进入 Stargazing")
            return
        follow_ok = False
        rot = None
        try:
            if not self._stargazing_disable_hide_maxed():
                diag.trace_event("result", stage="stargaze_farm", ok=False,
                                 reason="hide_off_failed", star=target_label)
                self._log("AutoFarm 观星：关闭隐藏满级失败，跳过本轮不关闭开关")
                self._note_skip(name, "隐藏满级开关失败")
                return
            card, last = self._stargazing_locate_star_card(target_label)
            if card is None:
                fid = diag.trace_frame(last, "观星目标星卡定位失败")
                diag.trace_event("result", stage="stargaze_farm", ok=False,
                                 reason="card_locate_failed",
                                 star=target_label, frame=fid)
                shot = self._recognizer.save_shot(
                    last, "AutoFarm stargaze card miss", force=True,
                    detail={"star": target_label})
                self._log("AutoFarm 观星：未定位到目标星卡 %s%s"
                          % (target_label, diag.shot_suffix(shot)))
                self._note_skip(name, "目标星卡未定位")
                return
            self._log("AutoFarm 观星：%s 购买按钮=%s，不点购买，转入跟随 + Wish"
                      % (target_label, card.get("buy_state")))
            follow_ok = self._stargazing_follow_located_card(card, target_label)
            rot = self._stargazing_apply_wish(target_label, data)
        finally:
            self._stargazing_exit()
        drone_ok = self._af_apply_drone_template("star")
        self._af_ensure_auto_bomb(AUTOFARM_FIXED_AUTO_BOMBS["star"], "star")
        ok = bool(follow_ok or rot or drone_ok)
        diag.trace_event("result", stage="stargaze_farm", ok=ok,
                         star=target_label, follow_ok=bool(follow_ok),
                         wish=rot, drone_ok=bool(drone_ok))
        if ok:
            self._record_hits(name, 1)

    def _autofarm_stargaze_upgrade(self, name: str):
        data, _src = load_stargazing_data()
        diag.trace_event("step", stage="stargaze_upgrade", name=name)
        if not self._stargazing_enter("stars", "AutoFarm"):
            diag.trace_event("result", stage="stargaze_upgrade", ok=False,
                             reason="enter_failed")
            self._note_skip(name, "无法进入 Stargazing")
            return
        follow_ok = False
        rot = None
        try:
            status, frame = self._stargazing_ensure_hide_maxed()
            if status == "failed":
                diag.trace_event("result", stage="stargaze_upgrade", ok=False,
                                 reason="hide_failed")
                self._log("AutoFarm 观星：隐藏满级回顶/开关处理失败，跳过本轮")
                self._note_skip(name, "隐藏满级开关失败")
                return
            if status == "all_maxed":
                if not self._stargazing_disable_hide_maxed():
                    self._log("AutoFarm 观星：全满级判定后取消隐藏满级失败，未能恢复完整列表")
                frame = self._grab_checked(0.3) or frame
                fid = diag.trace_frame(frame, "观星无可升级星卡")
                diag.trace_event("result", stage="stargaze_upgrade", ok=True,
                                 action="disable", reason="all_maxed",
                                 frame=fid)
                shot = self._recognizer.save_shot(
                    frame, "AutoFarm stargaze all maxed", force=True)
                self._log("AutoFarm 观星：已确认顶部且开启隐藏满级，恢复重试后仍无可见星卡，"
                          "判定已无未满级星卡/无可升级，自动关闭 AutoFarm 开关%s"
                          % ((" ｜ 截图：" + shot) if shot else ""))
                self._disable_item(name)
                return
            if frame is None:
                frame = self._grab_checked(0.3)
            cards = self._recognizer.read_visible_star_cards(frame) if frame is not None else []
            if not cards:
                fid = diag.trace_frame(frame, "观星星卡列表为空")
                diag.trace_event("result", stage="stargaze_upgrade", ok=False,
                                 reason="empty_cards", frame=fid)
                shot = self._recognizer.save_shot(
                    frame, "AutoFarm stargaze empty cards", force=True)
                self._log("AutoFarm 观星：隐藏满级处理后未读到可见星卡，跳过本轮不关闭开关%s"
                          % ((" ｜ 截图：" + shot) if shot else ""))
                self._note_skip(name, "星卡列表不可读")
                return
            top_card, frame, cards = self._stargazing_read_top_unmaxed_card()
            if top_card is None:
                fid = diag.trace_frame(frame, "顶部星卡不稳定")
                diag.trace_event("result", stage="stargaze_upgrade", ok=False,
                                 reason="top_unstable", frame=fid)
                shot = self._recognizer.save_shot(
                    frame, "AutoFarm stargaze top slot unstable", force=True)
                seen = "、".join("%s(y=%d)" % (c["name"], c["y_title"])
                                 for c in (cards or [])) or "无"
                self._log("AutoFarm 观星：隐藏满级后顶部槽位无稳定星卡（读到：%s），"
                          "跳过本轮不改跟随/Wish%s"
                          % (seen, (" ｜ 截图：" + shot) if shot else ""))
                self._note_skip(name, "顶部星卡读取不稳定")
                return
            target_label = top_card["name"]
            diag.trace_event("read", stage="stargaze_upgrade_target", ok=True,
                             star=target_label, y=top_card["y_title"])
            self._log("AutoFarm 观星：按隐藏满级后顶部第一张星卡选择 %s（y=%d）"
                      % (target_label, top_card["y_title"]))
            card, last = self._stargazing_locate_star_card(target_label)
            if card is None:
                frame = self._grab_checked(0.25)
                cards = self._recognizer.read_visible_star_cards(frame) if frame is not None else []
                if not cards:
                    fid = diag.trace_frame(last if last is not None else frame,
                                           "目标星卡列表异常")
                    diag.trace_event("result", stage="stargaze_upgrade",
                                     ok=False, reason="list_vanished",
                                     star=target_label, frame=fid)
                    shot = self._recognizer.save_shot(
                        last if last is not None else frame,
                        "AutoFarm stargaze list vanished", force=True)
                    self._log("AutoFarm 观星：定位目标 %s 时星卡列表异常不可见，"
                              "跳过本轮不关闭开关%s"
                              % (target_label, (" ｜ 截图：" + shot) if shot else ""))
                    self._note_skip(name, "星卡列表异常")
                    return
                fid = diag.trace_frame(last, "目标星卡未定位")
                diag.trace_event("result", stage="stargaze_upgrade", ok=False,
                                 reason="card_miss", star=target_label,
                                 frame=fid)
                shot = self._recognizer.save_shot(
                    last, "AutoFarm stargaze card miss", force=True)
                self._log("AutoFarm 观星：未定位到目标星卡 %s%s"
                          % (target_label, (" ｜ 截图：" + shot) if shot else ""))
                return
            if card.get("buy_state") == "red":
                bought = self._af_buy_located_star(card, target_label, 50)
                diag.trace_event("result", stage="stargaze_upgrade", ok=True,
                                 action="buy", star=target_label, bought=bought)
                if bought > 0:
                    self._record_hits(name, 1)
                return
            self._log("AutoFarm 观星：%s 购买按钮=%s，转入刷星配置（跟随 + Wish）"
                      % (target_label, card.get("buy_state")))
            follow_ok = self._stargazing_follow_located_card(card, target_label)
            rot = self._stargazing_apply_wish(target_label, data)
            if self._stargazing_disable_hide_maxed():
                self._log("AutoFarm 观星：跟随完成，已取消隐藏满级")
            else:
                self._log("AutoFarm 观星：跟随完成，取消隐藏满级失败")
        finally:
            self._stargazing_exit()
        drone_ok = self._af_apply_drone_template("star")
        self._af_ensure_auto_bomb(AUTOFARM_FIXED_AUTO_BOMBS["star"], "star")
        ok = bool(follow_ok or rot or drone_ok)
        diag.trace_event("result", stage="stargaze_upgrade", ok=ok,
                         action="follow_wish", star=target_label,
                         follow_ok=bool(follow_ok), wish=rot,
                         drone_ok=bool(drone_ok))
        if ok:
            self._record_hits(name, 1)

    # ---------- 黑洞模式

    def _autofarm_blackhole(self, name: str):
        diag.trace_event("step", stage="blackhole", name=name)
        reqs, err = self._af_read_blackhole_requirements()
        if reqs is None:
            diag.trace_event("result", stage="blackhole", ok=False,
                             reason="requirements_unreadable", error=err)
            self._log("AutoFarm 黑洞：三槽读取失败：%s" % err)
            self._note_skip(name, "黑洞槽位不可读")
            return
        veins, stars, err = self._af_read_currencies_lists()
        if veins is None or stars is None:
            diag.trace_event("result", stage="blackhole", ok=False,
                             reason="currencies_unreadable", error=err)
            self._log("AutoFarm 黑洞：Currencies 列表读取失败：%s" % err)
            self._note_skip(name, "Currencies 列表不可读")
            return
        resolved, rerr = resolve_blackhole_slots(reqs, veins, stars)
        if resolved is None:
            raw_vals = ["槽%d=%s/%s" % (r["slot"], format_game_number(r["cur"]),
                                       format_game_number(r["need"])) for r in reqs]
            diag.trace_event("result", stage="blackhole", ok=False,
                             reason="resolve_failed", raw=raw_vals,
                             error=rerr or "")
            self._log("AutoFarm 黑洞：三槽数值反查失败（%s；%s），本轮跳过不误切/不误点"
                      % (" / ".join(raw_vals), rerr))
            return
        diag.trace_event("read", stage="blackhole_slots", ok=True,
                         slots=resolved, warning=rerr or "")
        if rerr:
            self._log("AutoFarm 黑洞数值反查提示：%s" % rerr)
        self._log("AutoFarm 黑洞三槽识别：%s"
                  % "；".join("%s=%s(%s)" % ("槽%d" % r["slot"], r["name"] or "未唯一识别",
                                             format_game_number(r["cur"]))
                              for r in resolved))
        stats = self._af_game_stats()
        if stats:
            data, _src = load_stargazing_data()
            prog = read_stargazing_progress(stats)
            levels = [int(e.get("level", 0) or 0) for e in (data.get("black_hole") or [])
                      if isinstance(e, dict)]
            max_lv = max(levels) if levels else 0
            if max_lv and prog.black_hole_level >= max_lv:
                diag.trace_event("decision", stage="blackhole", action="disable",
                                 reason="max_level", level=prog.black_hole_level,
                                 max_level=max_lv)
                self._log("AutoFarm 黑洞：黑洞已满级（%d/%d），自动关闭 AutoFarm 开关"
                          % (prog.black_hole_level, max_lv))
                self._disable_item(name)
                return
        if all(r["cur"] >= r["need"] for r in resolved):
            feed_mode = self._af_cfg_choice(
                name, "blackhole_feed_mode", AUTOFARM_BLACKHOLE_FEED_MODES, "auto")
            if feed_mode == "manual":
                diag.trace_event("decision", stage="blackhole",
                                 action="wait_manual_feed",
                                 reason="manual_mode")
                self._log("AutoFarm 黑洞：三槽全部达标，手动 Feed 模式等待你手动点 Feed"
                          "（不点击、不关闭 AutoFarm）")
                return
            diag.trace_event("decision", stage="blackhole", action="feed")
            self._log("AutoFarm 黑洞：三槽全部达标，准备 Feed")
            status = self._stargazing_feed_black_hole()
            diag.trace_event("result", stage="blackhole",
                             ok=(status == "ok"), action="feed",
                             status=status)
            if status in ("ok", "aborted"):
                return
            if status != "error":
                self._note_skip(name, "Feed 状态=%s" % status)
            return
        # 缺口槽位必须唯一识别（已达标槽位允许歧义，不需要名字）
        unresolved = [r["slot"] for r in resolved
                      if r["cur"] < r["need"] and not r.get("name")]
        if unresolved:
            diag.trace_event("result", stage="blackhole", ok=False,
                             reason="unresolved_shortage",
                             slots=unresolved)
            self._log("AutoFarm 黑洞：缺口槽位 %s 无法唯一识别资源名，本轮跳过不误切"
                      % "、".join(str(x) for x in unresolved))
            return
        fill_order = self._af_cfg_choice(
            name, "blackhole_fill_order", AUTOFARM_BLACKHOLE_FILL_ORDERS, "star_vein")
        by_slot = {int(r["slot"]): r for r in resolved}
        slot_order = (1, 2, 3) if fill_order == "vein_star" else (2, 3, 1)
        for slot_num in slot_order:
            slot = by_slot.get(slot_num)
            if slot is None or slot["cur"] >= slot["need"]:
                continue
            if slot_num == 1:
                diag.trace_event("decision", stage="blackhole_fill",
                                 slot=1, resource=slot["name"],
                                 cur=format_game_number(slot["cur"]),
                                 need=format_game_number(slot["need"]))
                self._log("AutoFarm 黑洞：槽 1 矿脉 %s 未达标（%s/%s），进入刷 Vein 流程"
                          % (slot["name"], format_game_number(slot["cur"]),
                             format_game_number(slot["need"])))
                ok = self._af_apply_resource_stage("vein", slot["name"], "黑洞槽1")
            else:
                star_name = slot["name"]
                diag.trace_event("decision", stage="blackhole_fill",
                                 slot=slot_num, resource=star_name,
                                 cur=format_game_number(slot["cur"]),
                                 need=format_game_number(slot["need"]))
                self._log("AutoFarm 黑洞：槽 %d 星 %s 未达标（%s/%s），走星星资源公共流程"
                          % (slot["slot"], star_name, format_game_number(slot["cur"]),
                             format_game_number(slot["need"])))
                ok = self._af_star_resource_flow(star_name, config=True)
            diag.trace_event("result", stage="blackhole", ok=bool(ok),
                             action="fill", slot=slot_num,
                             resource=slot["name"])
            if ok:
                self._record_hits(name, 1)
            return