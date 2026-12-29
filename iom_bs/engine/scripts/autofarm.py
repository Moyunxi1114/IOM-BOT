# -*- coding: utf-8 -*-
"""AutoFarm 主脚本：state 读写、雕像 / 观星 / 黑洞三模式与 Contract 预设执行。"""

from __future__ import annotations

import json
import os
import re
import time

from ... import diag
from ...best_floor import recommend_for_target
from ...config import AUTOFARM_MODES, AUTOFARM_STATE_PATH, BOMB_CELLS
from ...game_json import DRONE_SUIT_NAMES, format_game_number, parse_game_number
from ...stargazing import load_stargazing_data, read_stargazing_progress
from ...statues import StatueStep, load_statue_costs, plan_remaining_steps
from ...vision import (
    AUTO_BOMB_BUTTON_POS, AUTO_BOMB_PANEL_TEMPLATE, AUTO_BOMB_PANEL_THRESHOLD,
    AUTO_BOMB_PANEL_TOGGLE, CONTRACT_AUTO_POS, CONTRACT_ENTRY_POS,
    CONTRACT_MENU_POS, CONTRACT_MULT_POS, CONTRACT_OPTIONS_POS, CONTRACT_SCROLL_UP,
)
from ..recognizers.stargazing import resolve_blackhole_slots

AUTOFARM_STATE_SCHEMA = 1

DRONE_TEMPLATE_INDICES = {
    "bar": (1, 6, 7, 9, 10),
    "star": (1, 2, 5, 6, 10),
    "vein": (1, 4, 6, 7, 10),
}
AUTOFARM_FIXED_AUTO_BOMBS = {
    "vein": "Veinmorpher (G)",
    "star": "Veinmorpher (G)",
}
AUTO_BOMB_CELLS = {name: tuple(pos) for name, pos in BOMB_CELLS}

PRESET_COMMON = (
    "Pickaxe Damage Per Contract Complete",
    "Bomb Damage Per Contract Complete",
    "Pickaxe & Bomb Damage",
    "Base Game Speed",
    "Pickaxe & Bomb Omega Crit Chance",
    "Pickaxe Super Crit Chance",
    "Pickaxe Crit Damage",
    "Pickaxe Damage",
    "Pickaxe and Bomb Ultra Crit Chance",
    "Bomb Recharge Rate",
)
PRESET_BAR = PRESET_COMMON + (
    "10x Craft Chance",
    "Triple Craft Chance",
    "Golden Floor Multiplier",
    "Rainbow Floor Multi",
    "Rainbow Floor Chance",
    "Golden Ore Chance",
    "Prismatic Floor Multi",
    "Golden Void Portal Chance",
    "All Portal Multi",
)
PRESET_STAR = PRESET_COMMON + (
    "Super Star Spawn Rate",
    "Super Star Supernova Chance",
    "Star Supergiant Chance",
    "Super Star Supergiant Chance",
    "All Star Multiplier",
    "All Radiant Multis",
)
PRESET_VEIN = PRESET_COMMON + (
    "Vein Income Multiplier",
    "Golden Vein Chance",
    "Rainbow Vein Multiplier",
    "Golden Void Portal Chance",
    "All Portal Multi",
)
PRESET_CONTRACT_NAMES = {
    "bar": PRESET_BAR,
    "star": PRESET_STAR,
    "vein": PRESET_VEIN,
}

# UI 元素表 19-Contracts 的 34 项实机 OCR 名称（按 World 1..4）
ALL_CONTRACT_NAMES = (
    # World 1
    "Pickaxe Damage Per Contract Complete", "Triple Craft Chance",
    "Pickaxe Super Crit Chance", "Bomb Recharge Rate", "Exp Gain",
    "Pickaxe Crit Damage", "Pickaxe Damage", "Upgrade Bar Costs",
    "Prestige Point Gain", "10x Craft Chance",
    # World 2
    "Bomb Damage Per Contract Complete", "Ore Sell Price",
    "Vein Income Multiplier", "Pickaxe and Bomb Ultra Crit Chance",
    "Golden Floor Multiplier", "Golden Vein Chance", "Super Star Spawn Rate",
    "Base Game Speed", "Rainbow Floor Multi", "Super Star Supernova Chance",
    # World 3
    "Rainbow Floor Chance", "Golden Ore Chance",
    "Pickaxe & Bomb Omega Crit Chance", "Pickaxe & Bomb Damage",
    "Star Supergiant Chance", "Super Star Supergiant Chance",
    # World 4
    "Rainbow Vein Multiplier", "Prismatic Floor Multi", "All Star Multiplier",
    "Lootfrog Triple Spawn Chance", "Golden Void Portal Chance",
    "All Radiant Multis", "Rune Craft Multi", "All Portal Multi",
)


def _norm_text(text: str) -> str:
    s = str(text or "").lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]", "", s)


def _name_tokens(name: str) -> tuple[str, ...]:
    s = str(name or "").lower().replace("&", " and ")
    toks = re.findall(r"[a-z0-9]+", s)
    return tuple(t for t in toks if t != "and")


_CANON_TOKENS = tuple((name, _name_tokens(name)) for name in ALL_CONTRACT_NAMES)


def match_contract_name(raw_text: str) -> str | None:
    """把一行 OCR 文本归一到 34 个官方升级名之一；全 token 命中取最具体者。

    主匹配按独立词 token（避免 Super 命中 Supergiant）；OCR 吞空格时再降级为
    去分隔符拼接串匹配，同样取最具体（最长）名称。
    """
    text = str(raw_text or "").lower().replace("&", " and ")
    row_tokens = set(re.findall(r"[a-z0-9]+", text))
    row_tokens.discard("and")
    if not row_tokens:
        return None
    best = None
    best_score = -1
    for name, tokens in _CANON_TOKENS:
        if not tokens:
            continue
        if all(tok in row_tokens for tok in tokens):
            score = sum(len(tok) for tok in tokens)
            if score > best_score:
                best = name
                best_score = score
    if best is not None:
        return best
    concat_raw = re.sub(r"[^a-z0-9]", "", text)
    for name in ALL_CONTRACT_NAMES:
        concat_name = re.sub(r"[^a-z0-9]", "", name.lower().replace("&", " and "))
        if concat_name and concat_name in concat_raw and len(concat_name) > best_score:
            best = name
            best_score = len(concat_name)
    return best


# ---------------------------------------------------------------- state 文件


def autofarm_default_state() -> dict:
    return {
        "schema": AUTOFARM_STATE_SCHEMA,
        "contract_preset": "",
        "contract_preset_applied_at": 0.0,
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
    cp = raw.get("contract_preset")
    if cp in ("bar", "vein", "star"):
        state["contract_preset"] = cp
    try:
        state["contract_preset_applied_at"] = float(raw.get("contract_preset_applied_at") or 0.0)
    except (TypeError, ValueError):
        state["contract_preset_applied_at"] = 0.0
    state["statue_wait"] = _sanitize_statue_wait(raw.get("statue_wait"))
    return state


def save_autofarm_state(state: dict, path: str = AUTOFARM_STATE_PATH) -> bool:
    """临时文件 + fsync + os.replace 原子写入 state。"""
    clean = autofarm_default_state()
    if isinstance(state, dict):
        cp = state.get("contract_preset")
        if cp in ("bar", "vein", "star"):
            clean["contract_preset"] = cp
        try:
            clean["contract_preset_applied_at"] = float(state.get("contract_preset_applied_at") or 0.0)
        except (TypeError, ValueError):
            clean["contract_preset_applied_at"] = 0.0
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
    """清空 contract_preset + statue_wait（保留 schema），并落盘。"""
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


_STAGE_CN = {"bar": "Bar", "vein": "Vein", "star": "Star", "gilded": "镀金"}


def _world_step_label(world: int, stage: str, step: int) -> str:
    return "W%d %s #%d" % (int(world), _STAGE_CN.get(stage, stage), int(step))


class AutoFarmScriptMixin:
    """AutoFarm 主脚本流程（依赖 GameActionsMixin 的动作原语）。"""

    def _af_read_mode(self, name: str = "AutoFarm") -> str:
        item = self._item_cfg(name)
        mode = str(item.get("mode") or "statue")
        return mode if mode in AUTOFARM_MODES else "statue"

    def _run_autofarm_action(self, name, item, last_run, done):
        last_run[name] = time.monotonic()
        mode = self._af_read_mode(name)
        self._log("AutoFarm 本轮开始（模式：%s）" % mode)
        if not self._ensure_main("AutoFarm"):
            self._note_skip(name, "不在主界面")
            return self._finish_action(name, done)
        try:
            self._maybe_sync_game_json_before_round()
        except Exception as exc:
            self._log("AutoFarm Game JSON 同步异常（继续本轮）：%s" % exc)
        state = load_autofarm_state()
        # 模式自动纠偏：仅 waiting_gems 时雕像 ↔ 黑洞互换
        wait = state.get("statue_wait") or {}
        if wait.get("status") == "waiting_gems" and mode in ("statue", "blackhole"):
            frame = self._grab_checked(0.3)
            gems, raw = self._read_top_gems(frame)
            try:
                need = float(wait.get("gems_need") or 0.0)
            except (TypeError, ValueError):
                need = 0.0
            if gems is None:
                self._log("AutoFarm 模式纠偏：顶栏钻石读取失败（%r），不切换" % raw)
            elif need > 0 and mode == "statue" and gems < need:
                self._set_item_param(name, "mode", "blackhole")
                mode = "blackhole"
                self._log("AutoFarm 模式纠偏：顶栏钻石 %s < 需求 %s，已切到黑洞模式"
                          % (format_game_number(gems), format_game_number(need)))
            elif need > 0 and mode == "blackhole" and gems >= need:
                self._set_item_param(name, "mode", "statue")
                mode = "statue"
                self._log("AutoFarm 模式纠偏：顶栏钻石 %s ≥ 需求 %s，已切回雕像模式"
                          % (format_game_number(gems), format_game_number(need)))
        if mode == "statue":
            self._autofarm_statue(name, state)
        elif mode == "stargaze":
            self._autofarm_stargaze(name, state)
        else:
            self._autofarm_blackhole(name, state)
        return self._finish_action(name, done)

    # ---------- Auto 炸弹切换

    def _af_auto_bomb_fail(self, frame, target: str, stage_label: str, reason: str):
        shot = self._recognizer.save_shot(
            frame, "AutoFarm auto bomb fail", force=True,
            detail={"stage": stage_label, "target": target, "reason": reason})
        self._log("AutoFarm %s 自动炸弹切换失败（目标 %s）：%s%s"
                  % (stage_label, target, reason, diag.shot_suffix(shot)))

    def _af_close_auto_bomb_panel(self, is_open) -> bool:
        for _ in range(2):
            self._af_click(AUTO_BOMB_PANEL_TOGGLE)
            hit, _frame = self._poll_frame(lambda f: not is_open(f), 1.0)
            if hit:
                return True
        return False

    def _af_ensure_auto_bomb(self, target: str, stage_label: str) -> bool:
        """资源阶段最后一步：打开 Bomb 面板，把左上角 Auto 切到目标炸弹并确认绿底 Stop。"""
        pos = AUTO_BOMB_CELLS.get(target)
        if pos is None:
            self._log("AutoFarm %s 自动炸弹：未知炸弹 %s，跳过" % (stage_label, target))
            return False
        if self._stop_flag.is_set() or self._round_invalid:
            return False
        if not self._ensure_main("AutoFarm"):
            self._log("AutoFarm %s 自动炸弹：不在主界面，跳过" % stage_label)
            return False
        tpl = self._template_for_match(AUTO_BOMB_PANEL_TEMPLATE)
        if tpl is None:
            self._log("AutoFarm %s 自动炸弹：缺少 %s 模板，跳过"
                      % (stage_label, AUTO_BOMB_PANEL_TEMPLATE))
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
                self._af_auto_bomb_fail(frame, target, stage_label, "打不开炸弹面板")
                return False
            panel_open = True

        last_frame = frame
        try:
            state = self._recognizer.read_auto_bomb_state(frame)
            if state not in ("running", "stopped"):
                self._af_auto_bomb_fail(
                    frame, target, stage_label, "Stop/Auto 按钮状态未知（%s）" % state)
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

            self._af_click(pos)
            if state == "running":
                ok, last_frame = toggle_to("stopped")
                if not ok:
                    self._af_auto_bomb_fail(
                        last_frame, target, stage_label, "点 Stop 后未变为红底 Auto")
                    return False
            ok, last_frame = toggle_to("running")
            if not ok:
                self._af_auto_bomb_fail(
                    last_frame, target, stage_label, "点 Auto 后未变为绿底 Stop")
                return False
            if not self._af_close_auto_bomb_panel(is_open):
                self._af_auto_bomb_fail(
                    last_frame, target, stage_label, "切换成功但关闭炸弹面板失败")
                return False
            panel_open = False
            self._log("AutoFarm %s 自动炸弹：已切到 %s（Auto 运行中）"
                      % (stage_label, target))
            return True
        finally:
            if panel_open and not self._stop_flag.is_set() and not self._round_invalid:
                if not self._af_close_auto_bomb_panel(is_open):
                    self._log("AutoFarm %s 自动炸弹：失败后炸弹面板未能关闭" % stage_label)

    # ---------- 无人机模板

    def _af_apply_drone_template(self, key: str) -> bool:
        indices = DRONE_TEMPLATE_INDICES.get(key)
        if not indices:
            return False
        names = [DRONE_SUIT_NAMES[i] for i in indices if 0 <= i < len(DRONE_SUIT_NAMES)]
        return self._switch_drone_suits(names)

    # ---------- Contract 预设

    def _af_contract_scroll_to_top(self):
        frame = self._grab_checked(0.2)
        prev_fp = self._device.fingerprint(frame) if frame is not None else None
        for _ in range(4):
            if self._stop_flag.is_set() or self._round_invalid:
                return
            self._af_swipe((540, 650), (540, 1500), duration=0.32, settle=0.45)
            frame = self._grab_checked(0.2)
            if frame is None:
                continue
            fp = self._device.fingerprint(frame)
            if prev_fp is not None and not self._device.frames_differ(prev_fp, fp):
                return
            prev_fp = fp

    def _af_contract_rows(self, frame) -> list[dict]:
        rows = self._recognizer.read_contract_rows(frame) if frame is not None else []
        for row in rows:
            row["official"] = match_contract_name(row.get("raw", ""))
        return rows

    def _af_contract_read_hide_maxed(self) -> str:
        """只读隐藏满级开关（打开菜单读取后收起），不切换勾选状态。"""
        self._af_click(CONTRACT_OPTIONS_POS)
        hit, frame = self._poll_frame(
            lambda f: self._recognizer.contract_menu_open(f), 0.9)
        if not hit or frame is None:
            return "unknown"
        state = self._recognizer.read_contract_hide_maxed(frame)
        self._af_click(CONTRACT_OPTIONS_POS)
        self._poll_frame(
            lambda f: not self._recognizer.contract_menu_open(f), 0.9)
        return state

    def _af_contract_row_fp(self, frame, y_row: int):
        """取 Contract 行文字区域指纹，用于判断购买点击后的行刷新（不写死等待）。"""
        try:
            h, w = frame.shape[:2]
            sx, sy = w / 1080.0, h / 1920.0
            x1, x2 = max(0, int(190 * sx)), min(w, int(710 * sx))
            y1 = max(0, int((int(y_row) - 62) * sy))
            y2 = min(h, int((int(y_row) + 58) * sy))
            if x2 <= x1 or y2 <= y1:
                return None
            return self._device.fingerprint(frame[y1:y2, x1:x2])
        except Exception:
            return None

    def _apply_contract_preset(self, target: str, state: dict) -> bool:
        """按 preset 清单优先级购买；固定 Buy 1；正常/异常退出都取消 Auto Complete。"""
        target = str(target or "").lower()
        preset = PRESET_CONTRACT_NAMES.get(target)
        if not preset:
            return False
        if state.get("contract_preset") == target:
            self._log("AutoFarm Contract 预设已是 %s，跳过 Contracts 页" % target)
            return True
        if self._stop_flag.is_set() or self._round_invalid:
            return False
        if not self._ensure_main("AutoFarm"):
            return False
        entered = False
        ok = True
        try:
            self._af_click(CONTRACT_MENU_POS)
            if not self._sleep(0.35):
                return False
            self._af_click(CONTRACT_ENTRY_POS, press_ms=150)
            if not self._sleep(0.45):
                return False
            frame = None
            auto_state = "unknown"
            for _ in range(4):
                frame = self._grab_checked(0.3)
                if frame is not None:
                    auto_state = self._recognizer.read_contract_auto_complete(frame)
                    if auto_state != "unknown":
                        break
                if not self._sleep(0.25):
                    return False
            if frame is None or auto_state == "unknown":
                shot = self._recognizer.save_shot(frame, "AutoFarm contracts open fail", force=True)
                self._log("AutoFarm Contract 预设 %s：未识别到 Contracts 页面 Auto Complete 勾选框%s"
                          % (target, (" ｜ 截图：" + shot) if shot else ""))
                return False
            entered = True
            hide_state = self._af_contract_read_hide_maxed()
            if hide_state == "on":
                self._log("AutoFarm Contract 预设：隐藏满级已开启（Hide Maxed Contract Upgrades=on，只扫未满级项）")
            elif hide_state == "off":
                self._log("AutoFarm Contract 预设：隐藏满级未开启（Hide Maxed Contract Upgrades=off，扫描时跳过绿色 Maxed 行）")
            else:
                self._log("AutoFarm Contract 预设：隐藏满级状态未识别（按当前列表继续）")
            # 进入先勾上 Auto Complete；离开前统一取消
            if auto_state == "off":
                self._af_click(CONTRACT_AUTO_POS)
                hit, _f = self._poll_frame(
                    lambda f: self._recognizer.read_contract_auto_complete(f) == "on", 1.2)
                if not hit:
                    self._af_click(CONTRACT_AUTO_POS)
                    hit, _f = self._poll_frame(
                        lambda f: self._recognizer.read_contract_auto_complete(f) == "on", 1.0)
                if not hit:
                    self._log("AutoFarm Contract 预设：Auto Complete 未能勾上，取消本轮")
                    return False
            # 固定 Buy 1
            frame = self._grab_checked(0.3)
            if frame is None or self._recognizer.contract_multiplier_state(frame, 0) != "green":
                self._af_click(CONTRACT_MULT_POS[0], press_ms=130)
                hit, frame = self._poll_frame(
                    lambda f: self._recognizer.contract_multiplier_state(f, 0) == "green", 1.2)
                if not hit:
                    self._af_click(CONTRACT_MULT_POS[0], press_ms=130)
                    hit, frame = self._poll_frame(
                        lambda f: self._recognizer.contract_multiplier_state(f, 0) == "green", 1.0)
                if not hit:
                    shot = self._recognizer.save_shot(frame, "AutoFarm buy1 fail", force=True)
                    self._log("AutoFarm Contract 预设：底部 Buy 1 未切到绿色选中态%s"
                              % ((" ｜ 截图：" + shot) if shot else ""))
                    return False
            self._log("AutoFarm Contract 预设开始：%s（清单 %d 项，优先级高→低）"
                      % (target, len(preset)))
            total_clicks = 0
            self._af_contract_scroll_to_top()
            prev_sig = None
            blank = 0
            for _step in range(30):
                if self._stop_flag.is_set() or self._round_invalid:
                    ok = False
                    break
                frame = self._grab_checked(0.25)
                rows_now = self._af_contract_rows(frame)
                if not rows_now:
                    blank += 1
                    if blank >= 2:
                        break
                    self._af_swipe(CONTRACT_SCROLL_UP[0], CONTRACT_SCROLL_UP[1],
                                   duration=CONTRACT_SCROLL_UP[2], settle=0.5)
                    continue
                blank = 0
                candidate = None
                for prio, item_name in enumerate(preset):
                    row = next((r for r in rows_now if r.get("official") == item_name), None)
                    if row is None:
                        continue
                    st = row.get("state")
                    if st == "green":
                        continue
                    candidate = (prio, item_name, st, row)
                    break
                if candidate is None:
                    sig = tuple((r.get("official") or r.get("norm"), r.get("y_row"), r.get("state"))
                                for r in rows_now)
                    if prev_sig is not None and sig == prev_sig:
                        break
                    prev_sig = sig
                    self._af_swipe(CONTRACT_SCROLL_UP[0], CONTRACT_SCROLL_UP[1],
                                   duration=CONTRACT_SCROLL_UP[2], settle=0.5)
                    continue
                _prio, item_name, st, row = candidate
                if st == "dark":
                    ok = False
                    self._log("AutoFarm Contract 预设 %s：%s 点数不足（暗红），停止本轮购买，"
                              "不写入 Contract 预设记录" % (target, item_name))
                    break
                if st != "red":
                    shot = self._recognizer.save_shot(
                        frame, "AutoFarm contract unknown", force=True,
                        detail={"target": target, "item": item_name, "state": st},
                        marks=[{"pt": [930, int(row.get("y_row") or 0)],
                                "label": item_name}])
                    self._log("AutoFarm Contract 预设：%s 按钮态未知（%s），本轮停止不写记录%s"
                              % (item_name, st, diag.shot_suffix(shot)))
                    ok = False
                    break
                per_row = 0
                last_frame = frame
                while total_clicks < 120 and per_row < 60:
                    if self._stop_flag.is_set() or self._round_invalid:
                        ok = False
                        break
                    if last_frame is None:
                        last_frame = self._grab_checked(0.25)
                        if last_frame is None:
                            ok = False
                            break
                    rows_now = self._af_contract_rows(last_frame)
                    cur = next((r for r in rows_now if r.get("official") == item_name), None)
                    if cur is None:
                        break
                    cst = cur.get("state")
                    if cst == "green":
                        break
                    if cst == "dark":
                        ok = False
                        self._log("AutoFarm Contract 预设 %s：%s 点数不足（暗红），停止本轮购买，"
                                  "不写入 Contract 预设记录" % (target, item_name))
                        break
                    if cst != "red":
                        shot = self._recognizer.save_shot(
                            last_frame, "AutoFarm contract unknown", force=True,
                            detail={"target": target, "item": item_name,
                                    "state": cst},
                            marks=[{"pt": [930, int(cur.get("y_row") or 0)],
                                    "label": item_name}])
                        self._log("AutoFarm Contract 预设：%s 按钮态未知（%s），本轮停止不写记录%s"
                                  % (item_name, cst, diag.shot_suffix(shot)))
                        ok = False
                        break
                    y_row = int(cur["y_row"])
                    before_fp = self._af_contract_row_fp(last_frame, y_row)
                    self._af_click((930, y_row), press_ms=120)
                    total_clicks += 1
                    per_row += 1

                    def _row_changed(f):
                        st, _box = self._recognizer._contract_row_state(f, y_row)
                        if st == "green":
                            return ("green", None)
                        if st == "dark":
                            return ("dark", None)
                        if st != "red":
                            return ("unknown", None)
                        if before_fp is None:
                            return None
                        fp = self._af_contract_row_fp(f, y_row)
                        if fp is not None and self._device.frames_differ(before_fp, fp):
                            return ("red", None)
                        return None

                    hit, last_frame = self._poll_frame(_row_changed, 1.5)
                    if not hit:
                        ok = False
                        shot = self._recognizer.save_shot(
                            last_frame, "AutoFarm contract refresh timeout", force=True,
                            detail={"target": target, "item": item_name,
                                    "y_row": y_row},
                            marks=[{"pt": [930, y_row], "label": item_name}])
                        self._log("AutoFarm Contract 预设：%s 点击购买后行刷新超时，停止本轮不写记录%s"
                                  % (item_name, diag.shot_suffix(shot)))
                        break
                    kind = hit[0]
                    if kind == "green":
                        break
                    if kind == "dark":
                        ok = False
                        self._log("AutoFarm Contract 预设 %s：%s 买完一次后点数不足（暗红），"
                                  "停止本轮购买，不写入预设记录" % (target, item_name))
                        break
                    if kind != "red":
                        ok = False
                        shot = self._recognizer.save_shot(
                            last_frame, "AutoFarm contract unknown", force=True,
                            detail={"target": target, "item": item_name,
                                    "state": kind, "after_click": True},
                            marks=[{"pt": [930, y_row], "label": item_name}])
                        self._log("AutoFarm Contract 预设：%s 点击购买后按钮态未知，本轮停止不写记录%s"
                                  % (item_name, diag.shot_suffix(shot)))
                        break
                    # kind == "red"：行已刷新且仍亮红，继续下一级单次购买
                if not ok:
                    break
                if total_clicks >= 120:
                    shot = self._recognizer.save_shot(
                        last_frame, "AutoFarm contract click limit", force=True,
                        detail={"target": target, "total_clicks": total_clicks,
                                "per_row": per_row})
                    self._log("AutoFarm Contract 预设：点击次数达到安全上限 120，停止本轮%s"
                              % diag.shot_suffix(shot))
                    ok = False
                    break
                if per_row:
                    self._record_hits("AutoFarm", 1)
                prev_sig = None
                blank = 0
            if ok:
                state["contract_preset"] = target
                state["contract_preset_applied_at"] = time.time()
                if not save_autofarm_state(state):
                    self._log("AutoFarm Contract 预设：state 写入失败")
                    ok = False
                else:
                    self._log("AutoFarm Contract 预设已处理完成并记录：%s" % target)
            return ok
        finally:
            if entered and not self._stop_flag.is_set() and not self._round_invalid:
                # 无论正常完成、点数不足还是异常退出，都取消 Auto Complete 并复核
                frame = self._grab_checked(0.3)
                cur = (self._recognizer.read_contract_auto_complete(frame)
                       if frame is not None else "unknown")
                if cur != "off":
                    self._af_click(CONTRACT_AUTO_POS)
                    hit, _f = self._poll_frame(
                        lambda f: self._recognizer.read_contract_auto_complete(f) == "off", 1.2)
                    if not hit:
                        self._af_click(CONTRACT_AUTO_POS)
                        hit, _f = self._poll_frame(
                            lambda f: self._recognizer.read_contract_auto_complete(f) == "off", 1.0)
                    final = self._grab_checked(0.2)
                    fs = (self._recognizer.read_contract_auto_complete(final)
                          if final is not None else "unknown")
                    if fs != "off":
                        shot = self._recognizer.save_shot(final, "AutoFarm auto complete off fail", force=True)
                        self._log("AutoFarm Contract 预设：Auto Complete 未能复核为未勾选%s"
                                  % diag.shot_suffix(shot))
                    else:
                        self._log("AutoFarm Contract 预设：Auto Complete 已取消勾选并复核")
                self._back_to_main(quiet=True)

    # ---------- 雕像模式

    def _autofarm_statue(self, name: str, state: dict):
        costs, _source = load_statue_costs()
        stats = self._af_game_stats()
        steps = None
        if stats:
            _prog, steps, warn = plan_remaining_steps(stats, "gilded", 9, costs)
            if warn:
                self._log("AutoFarm 雕像：%s" % warn)
            if not steps:
                self._log("AutoFarm 雕像：W4 9 座镀金已完成，自动关闭 AutoFarm 开关")
                self._disable_item(name)
                return
        else:
            self._log("AutoFarm 雕像：缺少 Game JSON 缓存，降级按 Construct 条件区读取")
        conds, err = self._af_read_statue_conditions()
        if conds is None:
            self._log("AutoFarm 雕像：Construct 条件区读取失败：%s" % err)
            self._note_skip(name, "条件区不可读")
            return
        step = steps[0] if steps else None
        wait = state.get("statue_wait")
        if wait and wait.get("status") == "ready_notified":
            rec_raw = find_raw_statue_row(costs, wait.get("set"), wait.get("stage"), wait.get("step"))
            if rec_raw is not None and statue_row_matches_conditions(conds, rec_raw):
                self._log("AutoFarm 雕像：仍在等待用户手动点 Gild Statue（W4 镀金 #%d），本轮跳过"
                          % int(wait.get("step") or 0))
                return
            state["statue_wait"] = None
            save_autofarm_state(state)
            self._log("AutoFarm 雕像：检测到用户已手动 Gild（条件区需求推进），清除达标记录继续下一座")
            # 缓存可能还没刷新：优先用界面条件重新匹配成本表当前步骤
            row = find_statue_row_for_conditions(conds, 3, "gilded", costs)
            if row is not None:
                step = statue_step_from_raw(3, "gilded", row)
        if step is None:
            row = find_statue_row_for_conditions(conds, 3, "gilded", costs)
            if row is not None:
                step = statue_step_from_raw(3, "gilded", row)
        if step is None:
            self._log("AutoFarm 雕像：界面条件与成本表无法匹配，本轮跳过")
            return
        raw_row = find_raw_statue_row(costs, step.set_id, step.stage, step.step)
        if raw_row is not None and not statue_row_matches_conditions(conds, raw_row):
            match_row = find_statue_row_for_conditions(conds, step.set_id, step.stage, costs)
            if match_row is not None:
                self._log("AutoFarm 雕像：界面需求与缓存步骤不一致，按界面匹配到 #%d"
                          % int(match_row.get("step") or 0))
                step = statue_step_from_raw(step.set_id, step.stage, match_row)
            else:
                self._log("AutoFarm 雕像：界面需求与成本表不一致，以界面读数为准继续")
        label = _world_step_label(step.world, step.stage, step.step)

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
            self._log("AutoFarm 雕像 %s：Bar %s 未达标（缺口 %.1f%%），进入刷 Bar 流程"
                      % (label, bar_name, gap * 100.0))
            if self._af_apply_resource_stage("bar", bar_name, label, state):
                self._record_hits(name, 1)
            return
        # 2) Vein 阶段
        if len(step.veins) and not satisfied(conds[4]):
            vein_name = step.veins[0][0]
            self._log("AutoFarm 雕像 %s：Vein %s 未达标，进入刷 Vein 流程" % (label, vein_name))
            if self._af_apply_resource_stage("vein", vein_name, label, state):
                self._record_hits(name, 1)
            return
        # 3) Star 阶段
        if len(step.stars) and not satisfied(conds[3]):
            star_name = step.stars[0][0]
            self._log("AutoFarm 雕像 %s：Star %s 未达标，进入星星资源公共流程" % (label, star_name))
            if self._af_star_resource_flow(star_name, state=state, config=True):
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
            self._log("AutoFarm 雕像 %s：Bar/Vein/Star 已齐但钻石不足（顶栏 %s / 需求 %s），"
                      "记录 waiting_gems 并切到黑洞模式"
                      % (label, format_game_number(top_gems), format_game_number(gems_need)))
            self._set_item_param(name, "mode", "blackhole")
            return
        state["statue_wait"] = {
            "set": step.set_id, "stage": step.stage, "step": step.step,
            "gems_need": gems_need, "status": "ready_notified",
            "recorded_at": time.time(),
        }
        save_autofarm_state(state)
        self._log("AutoFarm 雕像 %s 六项条件已齐（顶栏钻石 %s）：请手动点 Gild Statue！"
                  "脚本不代点、不切模式、不关 AutoFarm"
                  % (label, format_game_number(top_gems)))

    def _af_apply_resource_stage(self, stage: str, resource_name: str,
                                 step_label: str, state: dict) -> bool:
        stats = self._af_game_stats()
        if not stats:
            self._log("AutoFarm %s：缺少 Game JSON 缓存，无法计算 %s 推荐楼层，本轮跳过"
                      % (step_label, resource_name))
            return False
        kind = "ore" if stage == "bar" else "vein"
        try:
            rec = recommend_for_target(stats, kind, resource_name, show_w4=True)
        except Exception as exc:
            self._log("AutoFarm %s：best floor 计算异常（%s）：%s"
                      % (step_label, resource_name, exc))
            return False
        floor = rec.best_floor
        if floor is None:
            self._log("AutoFarm %s：%s 无推荐楼层（%s）"
                      % (step_label, resource_name, rec.warning or "可能未解锁"))
            return False
        self._log("AutoFarm %s：%s 推荐第 %d 层（%s）"
                  % (step_label, resource_name, int(floor), rec.recommended_bomb))
        drone_ok = self._af_apply_drone_template(stage)
        contract_ok = self._apply_contract_preset(stage, state)
        floor_ok = self._switch_floor(int(floor))
        if floor_ok:
            bomb = (rec.recommended_bomb if stage == "bar"
                    else AUTOFARM_FIXED_AUTO_BOMBS.get(stage, ""))
            self._af_ensure_auto_bomb(bomb, stage)
        if drone_ok and contract_ok and floor_ok:
            return True
        return bool(floor_ok)

    # ---------- 星星资源公共流程 / 观星模式

    def _af_star_resource_flow(self, star_name: str, *, state: dict,
                               config: bool = True) -> bool:
        data, _src = load_stargazing_data()
        if not data or not data.get("star_floors"):
            self._log("AutoFarm 星星流程：stargazing_data 缺少 star_floors，无法选 Wish 列")
            return False
        if not self._stargazing_enter("stars", "AutoFarm"):
            return False
        follow_ok = False
        rot = None
        try:
            if not self._stargazing_disable_hide_maxed():
                self._log("AutoFarm 星星流程：关闭隐藏满级失败，跳过")
                return False
            if not self._af_scroll_stars_to_top():
                self._log("AutoFarm 星星流程：关闭隐藏满级后回顶校验失败，跳过")
                return False
            card, last = self._stargazing_locate_star_card(star_name)
            if card is None:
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
        if config:
            drone_ok = self._af_apply_drone_template("star")
            contract_ok = self._apply_contract_preset("star", state)
            self._af_ensure_auto_bomb(AUTOFARM_FIXED_AUTO_BOMBS["star"], "star")
            return bool((follow_ok or rot) and (drone_ok or contract_ok))
        return bool(follow_ok or rot)

    def _autofarm_stargaze(self, name: str, state: dict):
        data, _src = load_stargazing_data()
        if not self._stargazing_enter("stars", "AutoFarm"):
            self._note_skip(name, "无法进入 Stargazing")
            return
        card = None
        target_label = None
        try:
            status, frame = self._stargazing_ensure_hide_maxed()
            if status == "failed":
                self._log("AutoFarm 观星：隐藏满级回顶/开关处理失败，跳过本轮")
                self._note_skip(name, "隐藏满级开关失败")
                return
            if status == "all_maxed":
                if not self._stargazing_disable_hide_maxed():
                    self._log("AutoFarm 观星：全满级判定后取消隐藏满级失败，未能恢复完整列表")
                frame = self._grab_checked(0.3) or frame
                shot = self._recognizer.save_shot(frame, "AutoFarm stargaze all maxed", force=True)
                self._log("AutoFarm 观星：已确认顶部且开启隐藏满级，恢复重试后仍无可见星卡，"
                          "判定 20 颗已满级/无可升级，自动关闭 AutoFarm 开关%s"
                          % ((" ｜ 截图：" + shot) if shot else ""))
                self._disable_item(name)
                return
            if frame is None:
                frame = self._grab_checked(0.3)
            cards = self._recognizer.read_visible_star_cards(frame) if frame is not None else []
            if not cards:
                shot = self._recognizer.save_shot(
                    frame, "AutoFarm stargaze empty cards", force=True)
                self._log("AutoFarm 观星：隐藏满级处理后未读到可见星卡，跳过本轮不关闭开关%s"
                          % ((" ｜ 截图：" + shot) if shot else ""))
                self._note_skip(name, "星卡列表不可读")
                return
            top_card, frame, cards = self._stargazing_read_top_unmaxed_card()
            if top_card is None:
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
            self._log("AutoFarm 观星：按隐藏满级后顶部第一张星卡选择 %s（y=%d）"
                      % (target_label, top_card["y_title"]))
            card, last = self._stargazing_locate_star_card(target_label)
            if card is None:
                frame = self._grab_checked(0.25)
                cards = self._recognizer.read_visible_star_cards(frame) if frame is not None else []
                if not cards:
                    shot = self._recognizer.save_shot(
                        last if last is not None else frame,
                        "AutoFarm stargaze list vanished", force=True)
                    self._log("AutoFarm 观星：定位目标 %s 时星卡列表异常不可见，"
                              "跳过本轮不关闭开关%s"
                              % (target_label, (" ｜ 截图：" + shot) if shot else ""))
                    self._note_skip(name, "星卡列表异常")
                    return
                shot = self._recognizer.save_shot(last, "AutoFarm stargaze card miss", force=True)
                self._log("AutoFarm 观星：未定位到目标星卡 %s%s"
                          % (target_label, (" ｜ 截图：" + shot) if shot else ""))
                return
            if card.get("buy_state") == "red":
                bought = self._af_buy_located_star(card, target_label, 50)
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
        contract_ok = self._apply_contract_preset("star", state)
        self._af_ensure_auto_bomb(AUTOFARM_FIXED_AUTO_BOMBS["star"], "star")
        if follow_ok or rot or drone_ok or contract_ok:
            self._record_hits(name, 1)

    # ---------- 黑洞模式

    def _autofarm_blackhole(self, name: str, state: dict):
        reqs, err = self._af_read_blackhole_requirements()
        if reqs is None:
            self._log("AutoFarm 黑洞：三槽读取失败：%s" % err)
            self._note_skip(name, "黑洞槽位不可读")
            return
        veins, stars, err = self._af_read_currencies_lists()
        if veins is None or stars is None:
            self._log("AutoFarm 黑洞：Currencies 列表读取失败：%s" % err)
            self._note_skip(name, "Currencies 列表不可读")
            return
        resolved, rerr = resolve_blackhole_slots(reqs, veins, stars)
        if resolved is None:
            raw_vals = ["槽%d=%s/%s" % (r["slot"], format_game_number(r["cur"]),
                                       format_game_number(r["need"])) for r in reqs]
            self._log("AutoFarm 黑洞：三槽数值反查失败（%s；%s），本轮跳过不误切/不误点"
                      % (" / ".join(raw_vals), rerr))
            return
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
                self._log("AutoFarm 黑洞：黑洞已满级（%d/%d），自动关闭 AutoFarm 开关"
                          % (prog.black_hole_level, max_lv))
                self._disable_item(name)
                return
        if all(r["cur"] >= r["need"] for r in resolved):
            self._log("AutoFarm 黑洞：三槽全部达标，准备 Feed")
            status = self._stargazing_feed_black_hole()
            if status == "confirm_pending":
                self._log("AutoFarm 黑洞：Feed 二次确认待手动确认/实测，本轮结束")
            elif status != "error":
                self._note_skip(name, "Feed 状态=%s" % status)
            return
        # 缺口槽位必须唯一识别（已达标槽位允许歧义，不需要名字）
        unresolved = [r["slot"] for r in resolved
                      if r["cur"] < r["need"] and not r.get("name")]
        if unresolved:
            self._log("AutoFarm 黑洞：缺口槽位 %s 无法唯一识别资源名，本轮跳过不误切"
                      % "、".join(str(x) for x in unresolved))
            return
        # 缺口顺序 star → vein；两星按槽 2、槽 3 顺序
        for slot in resolved[1:3]:
            if slot["cur"] < slot["need"]:
                star_name = slot["name"]
                self._log("AutoFarm 黑洞：槽 %d 星 %s 未达标（%s/%s），走星星资源公共流程"
                          % (slot["slot"], star_name, format_game_number(slot["cur"]),
                             format_game_number(slot["need"])))
                if self._af_star_resource_flow(star_name, state=state, config=True):
                    self._record_hits(name, 1)
                return
        vein = resolved[0]
        if vein["cur"] < vein["need"]:
            self._log("AutoFarm 黑洞：槽 1 矿脉 %s 未达标（%s/%s），进入刷 Vein 流程"
                      % (vein["name"], format_game_number(vein["cur"]),
                         format_game_number(vein["need"])))
            if self._af_apply_resource_stage("vein", vein["name"], "黑洞槽1", state):
                self._record_hits(name, 1)