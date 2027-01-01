# -*- coding: utf-8 -*-
"""脚本 / 工具 / 设置可调项 schema（唯一来源）。

参数窗（ui/widgets/param_dialog.py）与控制通道（control.py）共用这里的
范围与枚举；新增或修改参数只改这一份，启动时由 param_schema_issues()
对照 script_registry 与 default_config 检查是否漏登记。
"""

from __future__ import annotations

from dataclasses import dataclass

import math

from .config import (
    AUTOFARM_BLACKHOLE_FEED_MODES, AUTOFARM_BLACKHOLE_FILL_ORDERS,
    AUTOFARM_MODES, AUTOFARM_STARGAZE_SUBMODES,
    AUTOFARM_STATUE_GEMS_FALLBACKS, BOMB_NAMES, CODES_INTERVAL_MAX_HOURS,
    CODES_INTERVAL_MIN_HOURS, EVENT_MODES,
    PAUSE_MINUTES_MAX, REBIRTH_TARGET_WORLDS, RELICS_AVG_MAX, RELICS_AVG_MIN,
    STARGAZE_THRESHOLD_DECIMALS,
    STARGAZE_THRESHOLD_MAX, STARGAZE_THRESHOLD_MIN, STARGAZE_THRESHOLD_UNITS,
    TOOL_RELICS, TOOL_REBIRTH, TOOL_CARD_COMPENDIUM, default_config,
)
from .script_registry import (
    GAP_ONLY_ITEMS, ITEM_NAMES, MAIN_ONLY_ITEMS, PARAM_SCRIPTS,
)


@dataclass(frozen=True)
class BoolField:
    pass


@dataclass(frozen=True)
class IntField:
    lo: int
    hi: int
    step: int = 1


@dataclass(frozen=True)
class FloatField:
    lo: float
    hi: float
    decimals: int = 2


@dataclass(frozen=True)
class ChoiceField:
    choices: tuple


@dataclass(frozen=True)
class BombQueueField:
    max_items: int


@dataclass(frozen=True)
class TextField:
    pass


BOMB_QUEUE_MAX = 30
INTERVAL_MIN_SECONDS = 5
INTERVAL_MAX_MINUTES = 720
INTERVAL_MAX_SECONDS = 59

PARAM_SPECS = {
    "AutoFarm": {
        "mode": ChoiceField(tuple(AUTOFARM_MODES)),
        "stargaze_threshold_value": FloatField(
            STARGAZE_THRESHOLD_MIN, STARGAZE_THRESHOLD_MAX, STARGAZE_THRESHOLD_DECIMALS),
        "stargaze_threshold_unit": ChoiceField(tuple(STARGAZE_THRESHOLD_UNITS)),
        "statue_gems_fallback": ChoiceField(tuple(AUTOFARM_STATUE_GEMS_FALLBACKS)),
        "stargaze_submode": ChoiceField(tuple(AUTOFARM_STARGAZE_SUBMODES)),
        "blackhole_feed_mode": ChoiceField(tuple(AUTOFARM_BLACKHOLE_FEED_MODES)),
        "blackhole_fill_order": ChoiceField(tuple(AUTOFARM_BLACKHOLE_FILL_ORDERS)),
    },
    "Drone": {
        "upgrade": BoolField(),
        "buy_oil": BoolField(),
        "refuel": BoolField(),
    },
    "Lootbug": {"drift_threshold": IntField(20, 600, 5)},
    "Bomb": {
        "queue": BombQueueField(BOMB_QUEUE_MAX),
        "close_panel": BoolField(),
    },
    "Event": {
        "pick_mode": ChoiceField(tuple(EVENT_MODES)),
    },
    "Codes": {
        "interval_hours": IntField(CODES_INTERVAL_MIN_HOURS, CODES_INTERVAL_MAX_HOURS),
    },
}

TOOL_PARAM_SPECS = {
    TOOL_RELICS: {
        "enabled": BoolField(),
        "average_denominator": IntField(RELICS_AVG_MIN, RELICS_AVG_MAX),
    },
    TOOL_REBIRTH: {
        "enabled": BoolField(),
        "target_world": IntField(min(REBIRTH_TARGET_WORLDS), max(REBIRTH_TARGET_WORLDS)),
    },
    TOOL_CARD_COMPENDIUM: {
        "enabled": BoolField(),
    },
}

SETTINGS_SPECS = {
    "auto_start": BoolField(),
    "adb_path": TextField(),
    "adb_serial": TextField(),
    "interval_ms": IntField(100, 3000, 50),
    "item_timeout": IntField(5, 600),
    "run_once_timeout": IntField(10, 900),
    "card_shot": BoolField(),
    "card_shot_keep_days": IntField(1, 90),
    "autostart": BoolField(),
    "pause_remind_minutes": IntField(0, PAUSE_MINUTES_MAX),
    "pause_resume_minutes": IntField(0, PAUSE_MINUTES_MAX),
}

_TRUE_WORDS = ("on", "true", "1", "yes")
_FALSE_WORDS = ("off", "false", "0", "no")


class ParamFormatError(ValueError):
    """命令参数格式错误（缺少 key=value、重复键等），控制通道回 code 2。"""


def parse_bool(raw) -> bool:
    low = str(raw).strip().lower()
    if low in _TRUE_WORDS:
        return True
    if low in _FALSE_WORDS:
        return False
    raise ValueError("布尔值只能是 on/off：%r" % (raw,))


def parse_pairs(tokens) -> dict:
    """把 key=value 形式的命令行 token 解析成字典（重复键 / 缺 = 报错）。"""
    out = {}
    for tok in tokens:
        if "=" not in str(tok):
            raise ParamFormatError("参数必须写成 key=value：%r" % (tok,))
        key, _, raw = str(tok).partition("=")
        key = key.strip()
        if not key:
            raise ParamFormatError("参数名不能为空：%r" % (tok,))
        if key in out:
            raise ParamFormatError("参数 %s 重复" % key)
        out[key] = raw
    if not out:
        raise ParamFormatError("缺少 key=value 参数")
    return out


def _parse_field(label: str, field, raw):
    if isinstance(field, BoolField):
        try:
            return parse_bool(raw)
        except ValueError:
            raise ValueError("%s 必须是 on/off：%r" % (label, raw))
    if isinstance(field, IntField):
        try:
            value = int(str(raw).strip())
        except ValueError:
            raise ValueError("%s 必须是整数：%r" % (label, raw))
        if not (field.lo <= value <= field.hi):
            raise ValueError("%s 超出范围 %d–%d：%s"
                             % (label, field.lo, field.hi, raw))
        return value
    if isinstance(field, FloatField):
        try:
            value = float(str(raw).strip())
        except ValueError:
            raise ValueError("%s 必须是数字：%r" % (label, raw))
        if not math.isfinite(value):
            raise ValueError("%s 必须是有限数字：%r" % (label, raw))
        if not (field.lo <= value <= field.hi):
            raise ValueError("%s 超出范围 %.2f–%.2f：%s"
                             % (label, field.lo, field.hi, raw))
        return round(value, field.decimals)
    if isinstance(field, ChoiceField):
        value = str(raw).strip()
        if value not in field.choices:
            raise ValueError("%s 只能是 %s：%r"
                             % (label, " / ".join(field.choices), raw))
        return value
    if isinstance(field, BombQueueField):
        text = str(raw).strip()
        if not text:
            return []
        names = [part.strip() for part in text.split(",")]
        if any(not name for name in names):
            raise ValueError("%s 队列里有空项：%r" % (label, raw))
        unknown = [name for name in names if name not in BOMB_NAMES]
        if unknown:
            raise ValueError("%s 含未知炸弹：%s" % (label, "、".join(unknown)))
        if len(names) > field.max_items:
            raise ValueError("%s 最多 %d 发，当前 %d 发"
                             % (label, field.max_items, len(names)))
        return names
    if isinstance(field, TextField):
        return str(raw).strip()
    raise ValueError("%s 的字段类型未知" % label)


def parse_script_params(name: str, tokens) -> dict:
    """校验并解析 scripts set 的参数；返回可写回配置的字典。"""
    if name not in ITEM_NAMES:
        raise ValueError("未知脚本：%s（可选：%s）"
                         % (name, "、".join(ITEM_NAMES)))
    specs = PARAM_SPECS.get(name)
    if specs is None:
        raise ValueError("脚本 %s 没有可改的参数" % name)
    pairs = parse_pairs(tokens)
    out = {}
    for key, raw in pairs.items():
        field = specs.get(key)
        if field is None:
            raise ValueError("%s 没有参数 %s（可选：%s）"
                             % (name, key, "、".join(specs)))
        out[key] = _parse_field("%s.%s" % (name, key), field, raw)
    return out


def parse_tool_params(tool_id: str, tokens) -> dict:
    specs = TOOL_PARAM_SPECS.get(tool_id)
    if specs is None:
        raise ValueError("未知工具：%s（可选：%s）"
                         % (tool_id, "、".join(TOOL_PARAM_SPECS)))
    pairs = parse_pairs(tokens)
    out = {}
    for key, raw in pairs.items():
        field = specs.get(key)
        if field is None:
            raise ValueError("%s 没有参数 %s（可选：%s）"
                             % (tool_id, key, "、".join(specs)))
        out[key] = _parse_field("%s.%s" % (tool_id, key), field, raw)
    return out


def parse_settings(tokens) -> dict:
    pairs = parse_pairs(tokens)
    out = {}
    for key, raw in pairs.items():
        field = SETTINGS_SPECS.get(key)
        if field is None:
            raise ValueError("未知设置项：%s（可选：%s）"
                             % (key, "、".join(SETTINGS_SPECS)))
        out[key] = _parse_field("settings.%s" % key, field, raw)
    return out


def parse_interval(minutes_raw, seconds_raw) -> tuple:
    try:
        minutes = int(str(minutes_raw).strip())
        seconds = int(str(seconds_raw).strip())
    except ValueError:
        raise ValueError("执行间隔必须是整数分钟和秒")
    if not (0 <= minutes <= INTERVAL_MAX_MINUTES):
        raise ValueError("分钟必须在 0–%d 之间：%s"
                         % (INTERVAL_MAX_MINUTES, minutes_raw))
    if not (0 <= seconds <= INTERVAL_MAX_SECONDS):
        raise ValueError("秒必须在 0–%d 之间：%s"
                         % (INTERVAL_MAX_SECONDS, seconds_raw))
    if minutes * 60 + seconds < INTERVAL_MIN_SECONDS:
        raise ValueError("执行间隔至少 %d 秒" % INTERVAL_MIN_SECONDS)
    return minutes, seconds


def parse_script_order(branch: str, names_text: str) -> list:
    if branch not in ("main", "gap"):
        raise ValueError("分支只能是 main 或 gap：%r" % (branch,))
    expect = MAIN_ONLY_ITEMS if branch == "main" else GAP_ONLY_ITEMS
    names = [part.strip() for part in str(names_text).split(",") if part.strip()]
    if len(names) != len(set(names)):
        raise ValueError("排序名单有重复项")
    missing = [name for name in ITEM_NAMES if name in expect and name not in names]
    extra = [name for name in names if name not in expect]
    if missing or extra:
        parts = []
        if missing:
            parts.append("缺少 " + "、".join(missing))
        if extra:
            parts.append("多出 " + "、".join(extra))
        raise ValueError("%s 分支名单不完整（%s）" % (branch, "；".join(parts)))
    return names


def param_schema_issues() -> list:
    """检查 schema 与注册表 / 默认配置是否一致；空列表表示通过。"""
    issues = []
    d = default_config()
    for name in PARAM_SCRIPTS:
        specs = PARAM_SPECS.get(name)
        if specs is None:
            issues.append("参数 schema 缺少脚本 %s" % name)
            continue
        want = set(d["scripts"]["items"][name]) - {"enabled"}
        got = set(specs)
        if got != want:
            issues.append("脚本 %s 参数 schema 与默认项不一致：多 %s，缺 %s"
                          % (name, sorted(got - want), sorted(want - got)))
    for name in PARAM_SPECS:
        if name not in PARAM_SCRIPTS:
            issues.append("参数 schema 登记了未启用参数窗的脚本 %s" % name)
    for tool_id in sorted(set(TOOL_PARAM_SPECS) | set(d["tools"])):
        specs = set(TOOL_PARAM_SPECS.get(tool_id, {}))
        want = set(d["tools"].get(tool_id, {}))
        if specs != want:
            issues.append("工具 %s schema 与默认项不一致：多 %s，缺 %s"
                          % (tool_id, sorted(specs - want), sorted(want - specs)))
    setting_keys = set(SETTINGS_SPECS)
    want_setting_keys = {"auto_start", "adb_path", "adb_serial", "interval_ms",
                         "item_timeout", "run_once_timeout", "card_shot",
                         "card_shot_keep_days", "autostart",
                         "pause_remind_minutes", "pause_resume_minutes"}
    if setting_keys != want_setting_keys:
        issues.append("设置 schema 字段与默认配置不一致：多 %s，缺 %s"
                      % (sorted(setting_keys - want_setting_keys),
                         sorted(want_setting_keys - setting_keys)))
    return issues
