# -*- coding: utf-8 -*-
"""配置：路径常量、脚本归属常量、默认值、加载校验、保存（损坏备份 + 原子写）。

配置边界（方案 1A）：config.json 只保留常用可调项；坐标、区域、等待秒数、
内部阈值固定在 vision.py / 脚本常量。配置结构版本 CONFIG_VERSION = 2，
不读取旧版 v1.31 的键；旧文件在首次保存前按 2A 备份到 logs\\config-backup\\。
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass

from . import CONFIG_VERSION
from .game_json import GAME_NUMBER_UNIT_CHOICES
from .script_registry import (
    GAP_ONLY_ITEMS, ITEM_NAMES, MAIN_ONLY_ITEMS, SCRIPT_SPECS,
)

# ---------------------------------------------------------------- 路径常量

if getattr(sys, "frozen", False):
    # 打包版（onedir）：配置、模板、模型和日志都放在 exe 旁边，可随时替换
    BASE_DIR = os.path.dirname(sys.executable)
    # 图标与界面小资源由 --add-data 打进 _internal\（sys._MEIPASS），与 exe 同级目录无关
    ASSETS_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
else:
    # 源码版：iom_bs 包的上一级是项目根目录（有 templates/ 或 config.json）
    _pkg_dir = os.path.dirname(os.path.abspath(__file__))
    _parent = os.path.dirname(_pkg_dir)
    if (os.path.isfile(os.path.join(_parent, "config.json"))
            or os.path.isdir(os.path.join(_parent, "templates"))):
        BASE_DIR = _parent
    else:
        BASE_DIR = _pkg_dir
    ASSETS_DIR = os.path.join(_pkg_dir, "assets")

ICON_PATH = os.path.join(ASSETS_DIR, "app.ico")

CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
TEMPLATE_DIR = os.path.join(BASE_DIR, "templates")
DATA_DIR = os.path.join(getattr(sys, "_MEIPASS", BASE_DIR), "data")
MODELS_DIR = os.path.join(BASE_DIR, "models", "rapidocr")
LOGS_DIR = os.path.join(BASE_DIR, "logs")
CARD_SHOT_DIR = os.path.join(LOGS_DIR, "card-shots")
CONFIG_BACKUP_DIR = os.path.join(LOGS_DIR, "config-backup")
# config-backup 只保留最近 N 份（备份成功后自动清理，无配置项）
CONFIG_BACKUP_KEEP = 5
FREEZE_DUMP_DIR = os.path.join(LOGS_DIR, "freeze-dump")
CODES_STATE_PATH = os.path.join(LOGS_DIR, "codes-state.json")
GAME_JSON_PATH = os.path.join(LOGS_DIR, "game-stats.json")
AUTOFARM_STATE_PATH = os.path.join(LOGS_DIR, "autofarm-state.json")
BEST_FLOOR_DATA_PATH = os.path.join(DATA_DIR, "best_floor_data.json")
STATUE_COSTS_DATA_PATH = os.path.join(DATA_DIR, "statue_costs.json")
STARGAZING_DATA_PATH = os.path.join(DATA_DIR, "stargazing_data.json")
# 卡牌图鉴是运行期数据，放 exe/项目根目录的 data，不随重打包覆盖
CARD_COMPENDIUM_PATH = os.path.join(BASE_DIR, "data", "card_compendium.json")
STATUE_CACHE_PATH = os.path.join(LOGS_DIR, "statue-wiki-cache.json")
STARGAZING_CACHE_PATH = os.path.join(LOGS_DIR, "stargazing-wiki-cache.json")
STATUE_STAGES = ("normal", "gilded", "platinized")
STATUE_STAGE_LABELS = {
    "normal": "建造 (Normal)",
    "gilded": "镀金 (Gilded)",
    "platinized": "白金化 (Platinized)",
}
AUTOFARM_MODES = ("statue", "stargaze", "blackhole")
# 观星达标阈值：数值与游戏单位后缀分开配置；默认 1.00 t（10^12）
STARGAZE_THRESHOLD_DEFAULT_VALUE = 1.00
STARGAZE_THRESHOLD_DEFAULT_UNIT = "t"
STARGAZE_THRESHOLD_MIN = 0.01
STARGAZE_THRESHOLD_MAX = 999.99
STARGAZE_THRESHOLD_DECIMALS = 2
STARGAZE_THRESHOLD_UNITS = tuple(GAME_NUMBER_UNIT_CHOICES)
# AutoFarm 三模式专属设置枚举（默认值保持旧行为）
AUTOFARM_STATUE_GEMS_FALLBACKS = ("blackhole", "stargaze")
AUTOFARM_STARGAZE_SUBMODES = ("farm", "upgrade")
AUTOFARM_BLACKHOLE_FEED_MODES = ("auto", "manual")
AUTOFARM_BLACKHOLE_FILL_ORDERS = ("star_vein", "vein_star")

# ---------------------------------------------------------------- 脚本归属常量

# 脚本清单、分支归属与默认项由 script_registry.py 派生，不在本文件重复维护
EVENT_ITEM = "Event"
ARCANIST_ITEM = "Arcanist"
CODES_ITEM = "Codes"
# Codes 脚本检查间隔（小时，⚙ 可调）；成功后按间隔等下一轮，异常时按 30 分钟重试
CODES_INTERVAL_MIN_HOURS = 1
CODES_INTERVAL_MAX_HOURS = 24
CODES_INTERVAL_DEFAULT_HOURS = 6
# 暂停超时提醒 / 自动继续（分钟，0 = 关闭对应行为；只在 config.json 改）
PAUSE_REMIND_DEFAULT_MINUTES = 10
PAUSE_RESUME_DEFAULT_MINUTES = 10
PAUSE_MINUTES_MAX = 1440

# 炸弹面板 13 种炸弹：名称 -> 面板里的点击坐标（上排 6 个 + 下排 7 个）
BOMB_CELLS = [
    ("Gem Bomb (G)", (163, 1330)),
    ("Cherry Bomb", (273, 1330)),
    ("Battery Bomb", (383, 1330)),
    ("D20 Bomb", (493, 1330)),
    ("Founders Bomb", (603, 1330)),
    ("Veinmorpher (G)", (713, 1330)),
    ("Basic Bomb", (163, 1450)),
    ("Chain Bomb", (273, 1450)),
    ("Bomb Of Plenty (G)", (383, 1450)),
    ("Exp Bomb (G)", (493, 1450)),
    ("MEGABOMB", (603, 1450)),
    ("Infinity Bomb", (713, 1450)),
    ("Transmuter Bomb (G)", (823, 1450)),
]
BOMB_NAMES = [name for name, _ in BOMB_CELLS]

# Event 拾取模式（配置/界面/引擎同一命名）：gift 只捡 gift；雪花模式为占位
EVENT_MODE_SPECS = (
    ("snowflake_resource_gift", "雪花 + 资源 + gift（占位）"),
    ("resource_gift", "资源 + gift"),
    ("gift", "gift"),
)
EVENT_MODES = tuple(mode for mode, _ in EVENT_MODE_SPECS)
EVENT_MODE_LABELS = dict(EVENT_MODE_SPECS)

# 工具页小工具关键词（tools 节）
TOOL_RELICS = "relics_refresh"
RELICS_AVG_DEFAULT = 15000
RELICS_AVG_MIN = 1
RELICS_AVG_MAX = 999999
TOOL_REBIRTH = "rebirth"
REBIRTH_TARGET_WORLDS = (2, 3, 4)
REBIRTH_TARGET_WORLD_DEFAULT = 4
TOOL_CARD_COMPENDIUM = "card_compendium"


def normalize_script_partition(order, gap_order, names=None):
    """把挂机脚本与间隔脚本规范成互斥且覆盖全部已注册脚本的两个列表。

    固定分支的脚本无论配置写在哪只保留在对应分支；重复项保留在主列表，
    缺失项按归属补全（间隔专属脚本补进间隔列表，其余补进主列表）。
    """
    names = list(ITEM_NAMES if names is None else names)
    valid = set(names)
    main, gap, seen = [], [], set()
    sources = ((order, main, GAP_ONLY_ITEMS), (gap_order, gap, MAIN_ONLY_ITEMS))
    for seq, out, blocked in sources:
        if not isinstance(seq, (list, tuple)):
            continue
        for name in seq:
            if name in valid and name not in seen and name not in blocked:
                seen.add(name)
                out.append(name)
    for name in names:
        if name not in seen:
            if name in GAP_ONLY_ITEMS:
                gap.append(name)
            else:
                main.append(name)
            seen.add(name)
    return main, gap


# ---------------------------------------------------------------- 默认配置

def default_config() -> dict:
    """方案 §5 的默认配置（schema version 2）。"""
    return {
        "version": CONFIG_VERSION,
        "engine": {
            "adb_path": r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe",
            "adb_serial": "127.0.0.1:5555",
            "device_base": [1080, 1920],
            "interval_ms": 400,
            "press_ms": 40,
            "run_once_timeout": 120,
            "item_timeout": 30,
            "card_shot": True,
            "card_shot_keep_days": 7,
            "scales": [0.97, 1.0, 1.03],
        },
        "auto_start": False,
        "pause_remind_minutes": PAUSE_REMIND_DEFAULT_MINUTES,
        "pause_resume_minutes": PAUSE_RESUME_DEFAULT_MINUTES,
        "window": {"pos": [439, 30], "size": [1340, 0]},
        "loop": {"gap_minutes": 15, "gap_seconds": 0},
        "scripts": {
            "main_order": [spec.name for spec in SCRIPT_SPECS
                           if spec.branch == "main"],
            "gap_order": [spec.name for spec in SCRIPT_SPECS
                          if spec.branch == "gap"],
            "items": {spec.name: copy.deepcopy(spec.default_item)
                      for spec in SCRIPT_SPECS},
        },
        "tools": {
            "relics_refresh": {"enabled": False,
                               "average_denominator": RELICS_AVG_DEFAULT},
            TOOL_REBIRTH: {"enabled": False,
                           "target_world": REBIRTH_TARGET_WORLD_DEFAULT},
            TOOL_CARD_COMPENDIUM: {"enabled": True},
        },
    }


# ---------------------------------------------------------------- Config 数据模型


@dataclass
class EngineConfig:
    adb_path: str
    adb_serial: str
    device_base: list
    interval_ms: int
    press_ms: int
    run_once_timeout: float
    item_timeout: float
    card_shot: bool
    card_shot_keep_days: int
    scales: list


@dataclass
class WindowConfig:
    pos: list
    size: list


@dataclass
class LoopConfig:
    gap_minutes: int
    gap_seconds: int


@dataclass
class ScriptsConfig:
    main_order: list
    gap_order: list
    items: dict


@dataclass
class ToolsConfig:
    relics_refresh: dict
    rebirth: dict
    card_compendium: dict


@dataclass
class Config:
    version: int = CONFIG_VERSION
    engine: EngineConfig = None
    auto_start: bool = False
    pause_remind_minutes: int = PAUSE_REMIND_DEFAULT_MINUTES
    pause_resume_minutes: int = PAUSE_RESUME_DEFAULT_MINUTES
    window: WindowConfig = None
    loop: LoopConfig = None
    scripts: ScriptsConfig = None
    tools: ToolsConfig = None

    def to_dict(self) -> dict:
        """序列化为 config.json 的结构。"""
        return {
            "version": self.version,
            "engine": {
                "adb_path": self.engine.adb_path,
                "adb_serial": self.engine.adb_serial,
                "device_base": list(self.engine.device_base),
                "interval_ms": self.engine.interval_ms,
                "press_ms": self.engine.press_ms,
                "run_once_timeout": self.engine.run_once_timeout,
                "item_timeout": self.engine.item_timeout,
                "card_shot": bool(self.engine.card_shot),
                "card_shot_keep_days": self.engine.card_shot_keep_days,
                "scales": [float(s) for s in self.engine.scales],
            },
            "auto_start": bool(self.auto_start),
            "pause_remind_minutes": int(self.pause_remind_minutes),
            "pause_resume_minutes": int(self.pause_resume_minutes),
            "window": {"pos": list(self.window.pos), "size": list(self.window.size)},
            "loop": {"gap_minutes": self.loop.gap_minutes,
                     "gap_seconds": self.loop.gap_seconds},
            "scripts": {
                "main_order": list(self.scripts.main_order),
                "gap_order": list(self.scripts.gap_order),
                "items": copy.deepcopy(self.scripts.items),
            },
            "tools": {
                "relics_refresh": copy.deepcopy(self.tools.relics_refresh),
                TOOL_REBIRTH: copy.deepcopy(self.tools.rebirth),
                TOOL_CARD_COMPENDIUM: copy.deepcopy(self.tools.card_compendium),
            },
        }

    def item(self, name: str) -> dict:
        return self.scripts.items.get(name) or {}


# ---------------------------------------------------------------- 校验工具


def _type_ok(value, default) -> bool:
    """宽松类型校验：bool 不能当数字，数字可接受 int/float。"""
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if isinstance(default, str):
        return isinstance(value, str)
    if isinstance(default, list):
        return isinstance(value, list)
    return True


def _take(section: dict, key: str, default, warnings: list, path: str):
    """缺键补默认（不告警）；类型不符回退默认并记日志。"""
    if not isinstance(section, dict) or key not in section:
        return copy.deepcopy(default)
    value = section[key]
    if isinstance(default, list):
        # 数值列表逐项校验
        if (isinstance(value, list) and value
                and all(_type_ok(v, default[0]) for v in value)):
            return [type(default[0])(v) for v in value]
        warnings.append("%s 类型不符，已回退默认值" % path)
        return copy.deepcopy(default)
    if not _type_ok(value, default):
        warnings.append("%s 类型不符，已回退默认值" % path)
        return copy.deepcopy(default)
    if isinstance(default, int) and not isinstance(default, bool):
        return int(value)
    if isinstance(default, float):
        return float(value)
    return value


def _section(data: dict, key: str, warnings: list) -> dict:
    value = data.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        warnings.append("%s 不是对象，已回退默认值" % key)
        return {}
    return value


def _merge_items(raw_items, defaults: dict, warnings: list) -> dict:
    """以默认 items 为底，逐脚本合并用户值；类型不符回退默认并记日志。"""
    raw_items = raw_items if isinstance(raw_items, dict) else {}
    out = {}
    for name in ITEM_NAMES:
        base = copy.deepcopy(defaults[name])
        user = raw_items.get(name)
        if not isinstance(user, dict):
            if user is not None:
                warnings.append("scripts.items.%s 不是对象，已回退默认值" % name)
            out[name] = base
            continue
        out[name] = base
        for key, default in base.items():
            path = "scripts.items.%s.%s" % (name, key)
            if key == "queue":
                value = user.get("queue")
                if (isinstance(value, list)
                        and all(isinstance(v, str) for v in value)
                        and all(v in BOMB_NAMES for v in value)):
                    out[name][key] = list(value)
                else:
                    if value is not None:
                        warnings.append("%s 含未知炸弹名或类型不符，已回退默认值" % path)
                continue
            if key == "pick_mode":
                value = user.get("pick_mode")
                if isinstance(value, str) and value in EVENT_MODES:
                    out[name][key] = value
                elif value is not None:
                    warnings.append("%s 取值未知，已回退默认值" % path)
                continue
            if key == "min_fill":
                value = user.get("min_fill")
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    out[name][key] = max(0.0, min(1.0, float(value)))
                elif value is not None:
                    warnings.append("%s 类型不符，已回退默认值" % path)
                continue
            if key == "drift_threshold":
                value = user.get("drift_threshold")
                if isinstance(value, int) and not isinstance(value, bool):
                    out[name][key] = max(0, value)
                elif value is not None:
                    warnings.append("%s 类型不符，已回退默认值" % path)
                continue
            if key == "interval_hours":
                value = user.get("interval_hours")
                if isinstance(value, int) and not isinstance(value, bool):
                    out[name][key] = max(CODES_INTERVAL_MIN_HOURS,
                                         min(CODES_INTERVAL_MAX_HOURS, value))
                elif value is not None:
                    warnings.append("%s 类型不符，已回退默认值" % path)
                continue
            if key == "mode":
                value = user.get("mode")
                if isinstance(value, str) and value in AUTOFARM_MODES:
                    out[name][key] = value
                elif value is not None:
                    warnings.append("%s 取值未知，已回退默认值" % path)
                continue
            if key == "stargaze_threshold_value":
                value = user.get(key)
                if (isinstance(value, (int, float)) and not isinstance(value, bool)
                        and math.isfinite(float(value))):
                    out[name][key] = round(max(
                        STARGAZE_THRESHOLD_MIN,
                        min(STARGAZE_THRESHOLD_MAX, float(value))),
                        STARGAZE_THRESHOLD_DECIMALS)
                elif value is not None:
                    warnings.append("%s 类型不符，已回退默认值" % path)
                continue
            if key == "stargaze_threshold_unit":
                value = user.get(key)
                if isinstance(value, str) and value in STARGAZE_THRESHOLD_UNITS:
                    out[name][key] = value
                elif value is not None:
                    warnings.append("%s 取值未知，已回退默认值" % path)
                continue
            enum_choices = {
                "statue_gems_fallback": AUTOFARM_STATUE_GEMS_FALLBACKS,
                "stargaze_submode": AUTOFARM_STARGAZE_SUBMODES,
                "blackhole_feed_mode": AUTOFARM_BLACKHOLE_FEED_MODES,
                "blackhole_fill_order": AUTOFARM_BLACKHOLE_FILL_ORDERS,
            }.get(key)
            if enum_choices is not None:
                value = user.get(key)
                if isinstance(value, str) and value in enum_choices:
                    out[name][key] = value
                elif value is not None:
                    warnings.append("%s 取值未知，已回退默认值" % path)
                continue
            out[name][key] = _take(user, key, default, warnings, path)
    return out


def config_from_dict(data, warnings: list | None = None) -> Config:
    """把 dict 校验成 Config：缺键补默认，类型不符回退默认并记日志。"""
    warnings = warnings if warnings is not None else []
    defaults = default_config()
    if not isinstance(data, dict):
        warnings.append("配置根节点不是对象，已临时使用默认配置")
        data = {}
    engine_raw = _section(data, "engine", warnings)
    d_engine = defaults["engine"]
    engine = EngineConfig(
        adb_path=_take(engine_raw, "adb_path", d_engine["adb_path"], warnings, "engine.adb_path"),
        adb_serial=_take(engine_raw, "adb_serial", d_engine["adb_serial"], warnings, "engine.adb_serial"),
        device_base=_take(engine_raw, "device_base", d_engine["device_base"], warnings, "engine.device_base"),
        interval_ms=_take(engine_raw, "interval_ms", d_engine["interval_ms"], warnings, "engine.interval_ms"),
        press_ms=_take(engine_raw, "press_ms", d_engine["press_ms"], warnings, "engine.press_ms"),
        run_once_timeout=_take(engine_raw, "run_once_timeout", d_engine["run_once_timeout"], warnings, "engine.run_once_timeout"),
        item_timeout=_take(engine_raw, "item_timeout", d_engine["item_timeout"], warnings, "engine.item_timeout"),
        card_shot=_take(engine_raw, "card_shot", d_engine["card_shot"], warnings, "engine.card_shot"),
        card_shot_keep_days=_take(engine_raw, "card_shot_keep_days", d_engine["card_shot_keep_days"], warnings, "engine.card_shot_keep_days"),
        scales=_take(engine_raw, "scales", d_engine["scales"], warnings, "engine.scales"),
    )
    window_raw = _section(data, "window", warnings)
    d_window = defaults["window"]
    window = WindowConfig(
        pos=_take(window_raw, "pos", d_window["pos"], warnings, "window.pos"),
        size=_take(window_raw, "size", d_window["size"], warnings, "window.size"),
    )
    loop_raw = _section(data, "loop", warnings)
    d_loop = defaults["loop"]
    loop = LoopConfig(
        gap_minutes=max(0, _take(loop_raw, "gap_minutes", d_loop["gap_minutes"], warnings, "loop.gap_minutes")),
        gap_seconds=max(0, _take(loop_raw, "gap_seconds", d_loop["gap_seconds"], warnings, "loop.gap_seconds")),
    )
    scripts_raw = _section(data, "scripts", warnings)
    d_scripts = defaults["scripts"]
    raw_items = scripts_raw.get("items") if isinstance(scripts_raw.get("items"), dict) else {}
    items = _merge_items(raw_items, d_scripts["items"], warnings)
    main_order, gap_order = normalize_script_partition(
        scripts_raw.get("main_order") if isinstance(scripts_raw.get("main_order"), list) else d_scripts["main_order"],
        scripts_raw.get("gap_order") if isinstance(scripts_raw.get("gap_order"), list) else d_scripts["gap_order"],
    )
    scripts = ScriptsConfig(main_order=main_order, gap_order=gap_order, items=items)
    tools_raw = _section(data, "tools", warnings)
    d_relic = defaults["tools"][TOOL_RELICS]
    relic_raw = tools_raw.get(TOOL_RELICS)
    if not isinstance(relic_raw, dict):
        if relic_raw is not None:
            warnings.append("tools.%s 不是对象，已回退默认值" % TOOL_RELICS)
        relic_raw = {}
    denominator = max(RELICS_AVG_MIN, min(RELICS_AVG_MAX, _take(
        relic_raw, "average_denominator", d_relic["average_denominator"], warnings,
        "tools.relics_refresh.average_denominator")))
    d_rebirth = defaults["tools"][TOOL_REBIRTH]
    rebirth_raw = tools_raw.get(TOOL_REBIRTH)
    if not isinstance(rebirth_raw, dict):
        if rebirth_raw is not None:
            warnings.append("tools.%s 不是对象，已回退默认值" % TOOL_REBIRTH)
        rebirth_raw = {}
    target_world = _take(rebirth_raw, "target_world", d_rebirth["target_world"],
                         warnings, "tools.%s.target_world" % TOOL_REBIRTH)
    if target_world not in REBIRTH_TARGET_WORLDS:
        warnings.append("tools.%s.target_world 只能是 2/3/4，已回退默认值 %d"
                        % (TOOL_REBIRTH, REBIRTH_TARGET_WORLD_DEFAULT))
        target_world = REBIRTH_TARGET_WORLD_DEFAULT
    rebirth = {
        "enabled": _take(rebirth_raw, "enabled", d_rebirth["enabled"], warnings,
                         "tools.%s.enabled" % TOOL_REBIRTH),
        "target_world": int(target_world),
    }
    d_comp = defaults["tools"][TOOL_CARD_COMPENDIUM]
    comp_raw = tools_raw.get(TOOL_CARD_COMPENDIUM)
    if not isinstance(comp_raw, dict):
        if comp_raw is not None:
            warnings.append("tools.%s 不是对象，已回退默认值" % TOOL_CARD_COMPENDIUM)
        comp_raw = {}
    card_compendium = {
        "enabled": _take(comp_raw, "enabled", d_comp["enabled"], warnings,
                         "tools.%s.enabled" % TOOL_CARD_COMPENDIUM),
    }
    tools = ToolsConfig(relics_refresh={
        "enabled": _take(relic_raw, "enabled", d_relic["enabled"], warnings,
                         "tools.relics_refresh.enabled"),
        "average_denominator": int(denominator),
    }, rebirth=rebirth, card_compendium=card_compendium)
    return Config(
        version=CONFIG_VERSION,
        engine=engine,
        auto_start=_take(data, "auto_start", False, warnings, "auto_start"),
        pause_remind_minutes=max(0, min(PAUSE_MINUTES_MAX, _take(
            data, "pause_remind_minutes", defaults["pause_remind_minutes"], warnings,
            "pause_remind_minutes"))),
        pause_resume_minutes=max(0, min(PAUSE_MINUTES_MAX, _take(
            data, "pause_resume_minutes", defaults["pause_resume_minutes"], warnings,
            "pause_resume_minutes"))),
        window=window,
        loop=loop,
        scripts=scripts,
        tools=tools,
    )


# ---------------------------------------------------------------- 加载与保存

@dataclass
class LoadResult:
    """load_config 的结果：配置 + 告警 + 是否需要立即写盘（首次生成/版本不符）。"""
    config: Config
    warnings: list
    corrupt: bool = False          # 文件存在但 JSON 损坏/根节点非对象：不立即覆盖
    needs_write: bool = False      # 文件不存在或 version != 2：用默认值并写盘


def load_config(path: str = CONFIG_PATH) -> LoadResult:
    """读取 config.json。

    - 文件不存在：默认配置，needs_write=True；
    - version 不是 2（如旧版 v1.31 配置）：默认配置，needs_write=True（保存前自动备份原件）；
    - JSON 损坏或根节点不是对象：告警并临时用默认配置，不立即覆盖原文件。
    """
    if not os.path.isfile(path):
        return LoadResult(config_from_dict(default_config()), [], needs_write=True)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError) as exc:
        return LoadResult(
            config_from_dict(default_config()),
            ["config.json 读取失败（%s），临时使用默认配置，原文件未改动" % exc],
            corrupt=True,
        )
    if not isinstance(raw, dict):
        return LoadResult(
            config_from_dict(default_config()),
            ["config.json 根节点不是对象，临时使用默认配置，原文件未改动"],
            corrupt=True,
        )
    if raw.get("version") != CONFIG_VERSION:
        return LoadResult(
            config_from_dict(default_config()),
            ["config.json 版本不是 %d（实际 %r），按新配置重新生成" % (CONFIG_VERSION, raw.get("version"))],
            needs_write=True,
        )
    warnings: list[str] = []
    cfg = config_from_dict(raw, warnings)
    return LoadResult(cfg, warnings)


_BACKUP_NAME_RE = re.compile(r"config-(\d{8}-\d{6})(?:-(\d+))?\.json")


def cleanup_config_backups(backup_dir: str = CONFIG_BACKUP_DIR,
                           keep: int = CONFIG_BACKUP_KEEP) -> None:
    """只保留最近 keep 份 config-*.json 备份，删除更旧的；失败忽略。"""
    try:
        names = os.listdir(backup_dir)
    except OSError:
        return
    items = []
    for name in names:
        m = _BACKUP_NAME_RE.fullmatch(name)
        if m is not None:
            items.append((m.group(1), int(m.group(2) or 0), name))
    items.sort()
    for _, _, name in items[:-max(1, keep)]:
        try:
            os.remove(os.path.join(backup_dir, name))
        except OSError:
            pass


def backup_config(path: str = CONFIG_PATH, backup_dir: str = CONFIG_BACKUP_DIR) -> str | None:
    """把现有 config.json 完整备份到 logs\\config-backup\\，返回备份路径；失败返回 None。"""
    if not os.path.isfile(path):
        return ""
    try:
        os.makedirs(backup_dir, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = os.path.join(backup_dir, "config-%s.json" % stamp)
        n = 1
        while os.path.exists(target):
            target = os.path.join(backup_dir, "config-%s-%d.json" % (stamp, n))
            n += 1
        shutil.copy2(path, target)
        cleanup_config_backups(backup_dir)
        return target
    except OSError:
        return None


# 本进程是否已备份过原件（首次保存前备份一次）
_backed_up_this_session = False


def save_config(cfg: Config, path: str = CONFIG_PATH, *,
                log=None) -> bool:
    """保存配置：首次保存前备份原件（备份失败取消保存），临时文件原子替换写盘。

    返回是否成功；log 是可选的回调 (text) -> None，用于记录失败原因。
    """
    global _backed_up_this_session
    if not _backed_up_this_session:
        backup = backup_config(path)
        if backup is None:
            msg = "配置保存已取消：备份原 config.json 到 logs\\config-backup\\ 失败"
            if log is not None:
                log(msg)
            return False
        _backed_up_this_session = True
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cfg.to_dict(), fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return True
    except OSError as exc:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        if log is not None:
            log("配置保存失败：%s" % exc)
        return False