# -*- coding: utf-8 -*-
"""视觉基础：路径规则、模板加载、数字字模、活动模板与多尺度匹配。

坐标、区域、等待秒数、内部阈值固定写在本文件（build_geometry）；
config.json 只提供常用可调项（启用开关、min_fill、drift_threshold、
炸弹队列、Obelisk 长按/冷却、Event 模式等）。
"""

from __future__ import annotations

import copy
import math
import os

import cv2
import numpy as np

from .config import (
    ARCANIST_ITEM, BOMB_CELLS as CONFIG_BOMB_CELLS, CODES_ITEM, EVENT_MODES,
    ITEM_NAMES, TEMPLATE_DIR,
)
from .script_registry import NO_TEMPLATE_ITEMS

# 数字/计数/活动 UI 常量
SUPPORTED_EXT = (".png", ".jpg", ".jpeg", ".bmp")

# 同按钮二次确认型按钮统一双连点：一条 adb 命令下发两击，批内间隔 0.10 秒
DOUBLE_CONFIRM_TAP_GAP = 0.10

# ---------------------------------------------------------------- 固定几何（v1 config.items 同形）


def _fixed_geometry():
    """所有写死在代码里的运行期几何（基准 1080×1920）。"""
    return {
        "Card": {"action": "clear_card_popups", "cooldown": 0.0},
        "Store": {
            "action": "sequence", "trigger": "Store",
            "trigger_pos": [907, 1811], "threshold": 0.85, "cooldown": 0.0,
            "ready_if_fill": {
                "bands": [[863, 1778, 14, 70], [963, 1778, 14, 70]],
                "row_min": 0.35, "min_fill": 0.5,
            },
            "sequence": [
                {"desc": "点开右下角 Store（固定坐标）", "wait": 0, "pos": [907, 1811]},
                {"desc": "点 Freebie Pack 的 Claim", "template": "FreebieClaim",
                 "threshold": 0.88, "timeout": 1.5, "wait": 0,
                 "scroll": {"from": [1022, 1400], "to": [1022, 780], "tries": 6,
                            "wait": 1.0, "duration": 0.35, "rewind": 4, "axis_x": 1022}},
                {"desc": "等 Claim 按钮消失", "kind": "wait_ready",
                 "signal": "template_absent", "template": "FreebieClaim",
                 "threshold": 0.88, "timeout": 1.5},
                {"desc": "按返回按钮回主界面", "wait": 0, "pos": [659, 1812]},
            ],
        },
        "Lootbug": {
            "action": "sequence", "trigger": "Lootbug",
            "trigger_pos": [575, 983], "drift_threshold": 150,
            "threshold": 0.85, "cooldown": 0.0,
            "sequence": [
                {"desc": "点中间那只 Lootbug", "pos": [575, 983],
                 "skip_if": "BuyChecked", "skip_if_timeout": 0.25},
                {"desc": "点 Buy Checked", "pos": [491, 738], "wait": 0.3},
            ],
        },
        "Founder&Lootfrog": {
            "action": "grid_click", "rect": [158, 372, 816, 515],
            "cols": 8, "rows": 5, "order": "row", "tap_gap": 0.05,
            "press_ms": 40, "batch": 40, "stop_after": False, "cooldown": 0.0,
        },
        "Bomb": {
            "action": "bomb_grid", "panel_toggle": [945, 1605],
            "panel_template": "FireAll", "panel_threshold": 0.8,
            "fire_all": [762, 1690],
            "cells": [[x, y] for _, (x, y) in CONFIG_BOMB_CELLS],
            "close_after": True,
            "queue": [], "cooldown": 0.0,
        },
        "Obelisk": {
            "action": "sequence", "trigger_pos": [1012, 527], "threshold": 0.85,
            "cooldown": 0.0,
            "sequence": [
                {"desc": "点 Obelisk 按钮（固定坐标）", "pos": [1012, 527], "wait": 0},
                {"desc": "同帧识别 Claim Victory / Attack；先领奖，否则亮红就长按，冷却则返回",
                 "kind": "claim_or_attack", "template": "ClaimVictory",
                 "region": [300, 1300, 780, 1620], "threshold": 0.85, "wait": 0,
                 "scan_timeout": 1.5, "attack_region": [380, 1210, 320, 140],
                 "min_area": 6000, "pos": [540, 1277], "else_pos": [659, 1804]},
                {"desc": "读取本场伤害与剩余血量", "kind": "obelisk_result", "wait": 0},
                {"desc": "在战斗中直接点 Exit（固定坐标）", "pos": [1012, 527], "wait": 0.3},
                {"desc": "点 Return To Mines（固定坐标）", "pos": [540, 1277], "wait": 0.5},
            ],
        },
        "Drone": {
            "action": "sequence", "trigger": "Drone", "threshold": 0.85,
            "cooldown": 5.0, "region": [860, 170, 220, 100], "miss_ends": True,
            "parts": {"upgrade": True, "oil": True, "fuel": True},
            "sequence": [
                {"desc": "点底部菜单按钮（固定坐标）", "pos": [539, 1816], "wait": 0},
                {"desc": "点 Drones 按钮（固定坐标）", "pos": [399, 299], "wait": 0},
                {"desc": "等 Drones 页底部导航就位", "kind": "wait_ready",
                 "signal": "drone_page", "timeout": 2.0},
                {"desc": "点 Fuel 分类按钮（固定坐标）", "pos": [798, 1675], "wait": 0},
                {"desc": "等 Fuel 分类顶部标签就位", "kind": "wait_ready",
                 "signal": "drone_fuel_tabs", "timeout": 2.0},
                {"desc": "点 Coal Upgrades 标签（固定坐标）", "pos": [796, 154],
                 "wait": 0, "part": "upgrade"},
                {"desc": "检测是否有亮红按钮", "kind": "detect",
                 "region": [780, 330, 190, 1170], "wait": 0.8, "part": "upgrade"},
                {"desc": "点击可购买按钮", "kind": "click_detect", "wait": 0.2,
                 "part": "upgrade", "taps": 2},
                {"desc": "点 Generator 标签（固定坐标）", "pos": [276, 155],
                 "wait": 0, "part": "oil"},
                {"desc": "等 Generator 页按钮区布局就位", "kind": "wait_ready",
                 "signal": "green_any", "boxes": [[396, 628, 72, 58], [704, 628, 72, 58]],
                 "green_ratio": 0.35, "timeout": 2.5, "part": "oil"},
                {"desc": "点 Max 切换为最大档", "pos": [740, 657],
                 "wait": 0, "part": "oil"},
                {"desc": "点购买按钮（固定坐标）", "pos": [240, 797], "wait": 0,
                 "part": "oil", "taps": 2},
                {"desc": "点 Fuel Drones 标签（固定坐标）", "pos": [536, 154],
                 "wait": 0.8, "part": "fuel"},
                {"desc": "不足2天补100燃料", "kind": "drone_fuel", "max_hours": 48,
                 "slots": [
                     {"label": [130, 415, 170, 58], "pos": [876, 502]},
                     {"label": [130, 695, 170, 58], "pos": [876, 782]},
                     {"label": [130, 975, 170, 58], "pos": [876, 1062]},
                     {"label": [130, 1255, 170, 58], "pos": [876, 1342]},
                     {"label": [130, 1535, 170, 58], "pos": [876, 1622]},
                 ],
                 "wait": 0, "max_clicks": 30, "part": "fuel"},
                {"desc": "点返回按钮回主界面（固定坐标）", "pos": [659, 1819], "wait": 0},
            ],
        },
        "Event": {
            "action": "event_farm", "mode": "resource_gift",
            "threshold": 0.75, "cooldown": 0.0,
            "entry": [1000, 1210], "fight": [140, 1668],
            "bands": [[232, 450, 372, 1512], [710, 450, 848, 1512]],
            "scales": [0.92, 1.0, 1.08], "tap_gap": 0.45,
            "nms_distance": 45,
            "stop_after": False,
        },
        ARCANIST_ITEM: {"action": "essence_balance", "cooldown": 0.0},
        CODES_ITEM: {"action": "codes_redeem", "cooldown": 0.0},
        "AutoFarm": {"action": "autofarm_run", "cooldown": 0.0},
    }


def build_geometry(cfg):
    """固定坐标/阈值（代码常量）+ config 可调项，合成运行期几何（v1 items 同形）。

    每次调用返回全新字典，调用方拿到后可随意改（scaled_geometry 会再深复制）。
    """
    items = _fixed_geometry()
    scripts = cfg.scripts.items
    for name in ITEM_NAMES:
        user = scripts.get(name) or {}
        items[name]["enabled"] = bool(user.get("enabled", False))
    store = scripts.get("Store") or {}
    items["Store"]["ready_if_fill"]["min_fill"] = float(store.get("min_fill", 0.5))
    lootbug = scripts.get("Lootbug") or {}
    items["Lootbug"]["drift_threshold"] = int(lootbug.get("drift_threshold", 150))
    drone = scripts.get("Drone") or {}
    items["Drone"]["parts"] = {
        "upgrade": bool(drone.get("upgrade", True)),
        "oil": bool(drone.get("buy_oil", True)),
        "fuel": bool(drone.get("refuel", True)),
    }
    bomb = scripts.get("Bomb") or {}
    items["Bomb"]["queue"] = list(bomb.get("queue") or [])
    items["Bomb"]["close_after"] = bool(bomb.get("close_panel", True))
    event = scripts.get("Event") or {}
    pick = str(event.get("pick_mode") or "resource_gift")
    items["Event"]["mode"] = pick if pick in EVENT_MODES else "resource_gift"
    codes = scripts.get(CODES_ITEM) or {}
    items[CODES_ITEM]["interval_hours"] = int(
        codes.get("interval_hours", 6) or 6)
    autofarm = scripts.get("AutoFarm") or {}
    items["AutoFarm"]["mode"] = str(autofarm.get("mode") or "statue")
    items["AutoFarm"]["stargaze_threshold_value"] = float(
        autofarm.get("stargaze_threshold_value", 1.0))
    items["AutoFarm"]["stargaze_threshold_unit"] = str(
        autofarm.get("stargaze_threshold_unit") or "t")
    items["AutoFarm"]["statue_gems_fallback"] = str(
        autofarm.get("statue_gems_fallback") or "blackhole")
    items["AutoFarm"]["stargaze_submode"] = str(
        autofarm.get("stargaze_submode") or "farm")
    items["AutoFarm"]["blackhole_feed_mode"] = str(
        autofarm.get("blackhole_feed_mode") or "auto")
    items["AutoFarm"]["blackhole_fill_order"] = str(
        autofarm.get("blackhole_fill_order") or "star_vein")
    return {"items": items}


# ---------------------------------------------------------------- 模板加载

def _load_images_from_dir(folder, filter_fn=None):
    """读取目录里的图片，返回 {文件名去扩展名: BGR 图}。"""
    images = {}
    if not os.path.isdir(folder):
        return images
    for filename in os.listdir(folder):
        stem, ext = os.path.splitext(filename)
        if ext.lower() not in SUPPORTED_EXT:
            continue
        if filter_fn is not None and not filter_fn(stem):
            continue
        image = imread_unicode(os.path.join(folder, filename))
        if image is not None:
            images[stem] = image
    return images


def load_templates():
    """把 templates 里的图片读进内存，键名是文件名（不含扩展名）。"""
    templates = _load_images_from_dir(TEMPLATE_DIR)
    missing = [name for name in ITEM_NAMES
               if name not in NO_TEMPLATE_ITEMS and name not in templates]
    return templates, missing


def imread_unicode(path):
    """cv2.imread 遇到中文路径会静默返回 None，统一用 fromfile + imdecode 读。"""
    try:
        data = np.fromfile(path, dtype=np.uint8)
        if data.size == 0:
            return None
        return cv2.imdecode(data, cv2.IMREAD_COLOR)
    except Exception:
        return None


class PreparedTemplate:
    """一次运行内复用同一模板的缩放结果；原始图始终保留在 source。"""

    __slots__ = ("source", "_scaled")

    def __init__(self, image):
        if image is None:
            raise ValueError("template image is None")
        self.source = image
        self._scaled = {}

    @property
    def shape(self):
        return self.source.shape

    def at_scale(self, scale, near_one=1e-6):
        scale = float(scale)
        if not math.isfinite(scale) or scale <= 0:
            return self.source
        if abs(scale - 1.0) < near_one:
            return self.source
        image = self._scaled.get(scale)
        if image is None:
            image = cv2.resize(self.source, None, fx=scale, fy=scale,
                               interpolation=cv2.INTER_AREA)
            self._scaled[scale] = image
        return image

    def prepare(self, scales):
        for scale in scales:
            self.at_scale(scale)
        return self


def prepare_templates(templates):
    """为每轮运行创建独立缓存，不以 id(image) 做跨轮全局缓存。"""
    return {name: PreparedTemplate(image) for name, image in templates.items()}


def template_at_scale(template, scale, near_one=1e-6):
    """同时兼容 PreparedTemplate 和旧调用方传入的原始 ndarray。"""
    if isinstance(template, PreparedTemplate):
        return template.at_scale(scale, near_one=near_one)
    scale = float(scale)
    if not math.isfinite(scale) or scale <= 0:
        return template
    if abs(scale - 1.0) < near_one:
        return template
    return cv2.resize(template, None, fx=scale, fy=scale,
                      interpolation=cv2.INTER_AREA)


ESSENCE_ICON_DIR = os.path.join(TEMPLATE_DIR, "essence")


def load_essence_icons():
    """读 templates\\essence 下的 Essence 种类图标，键名与种类名一致（Soft/Dense…）。"""
    return _load_images_from_dir(ESSENCE_ICON_DIR)


EVENT_GOLD_RATIO = 0.20

# 返回按钮：红底白叉，固定出现在「菜单按钮」右侧，主界面没有它，点它即回主界面。
EVENT_EXIT_POS = (659, 1812)

# 主界面右侧 Event 入口（紫色图标 + 下方 Event 文字，中心在图标上）
EVENT_ENTRY_POS = (1000, 1210)

# 主界面底部只排一排按钮（熔炉/镐/锤/菜单/商店），菜单按钮右边那块是空白、没有返回按钮；
# 活动页和宠物面板这类页面第二排都会多出「返回按钮」。所以判主界面要同时满足：
# 菜单按钮在 + 返回按钮那块是空的。商店按钮不参与判定——部分页面会把它挡住或换掉，
# 加进来只会让主界面被判成「其它页面」。
MENU_BTN_BOX = (506, 1776, 574, 1844)
BACK_BTN_BOX = (618, 1776, 702, 1850)
MENU_BTN_RED = 0.30
BACK_BTN_MAX = 0.10

# Obelisk 战斗页：底部那排返回按钮根本不存在，战斗锁住界面，只能点右上角 Exit 退出，
# 退出来通常是结算页，再点 Return To Mines 回矿场。Exit 红块实测战斗中 0.571、准备页 0、
# 结算页 0，所以拿红占比判「是不是在打」足够。
OB_EXIT_BOX = (976, 490, 1048, 564)   # 注意是 x1,y1,x2,y2（_red_ratio 的格式，不是 x,y,w,h）
OB_EXIT_RED = 0.30
OB_EXIT_POS = (1012, 527)
OB_RETURN_POS = (540, 1277)
# Obelisk 奖励/结算页：中间大红按钮写着 Return To Mines。Fight 页同位置也有一块红按钮
# （Attack Obelisk），红占比区分不了（19:11 现场截图实测结算页 0.963、Fight 页 0.917），
# 所以红占比只当 OCR 前的门槛，还得裁 OB_RETURN_BOX 认出 Return To Mines 文字才算。
OB_RETURN_BOX = (350, 1185, 730, 1395)   # x1,y1,x2,y2，实测 1x OCR 读出 Return To Mines
OB_RETURN_RED = 0.30

# Obelisk Fight 页「Pickaxe Damage 低于 Armor」警告（1080×1920 基准，x1,y1,x2,y2）：
# 右上角 Pickaxe Damage 数值变红（2026-12-31 现场红像素 5.24%，正常页 07_Obelisk 0%）；
# Attack 按钮右侧红字警告框（"Warning: Pickaxe Damage is lower than Obelisk Armor!"，
# 现场红像素 6.59%，正常页 0%）；红字实测 RGB≈(230,1,0)，不能用红底按钮的 red_ratio
# （上限 210）判，两个区域都要达到阈值才算处于该状态。
OB_PICKAXE_VALUE_BOX = (810, 195, 1000, 240)
OB_LOW_DAMAGE_WARN_BOX = (740, 1180, 1010, 1500)
OB_LOW_DAMAGE_RED = 0.02

# Obelisk Stats 卡第 4 行「Fight Duration: M:SS」（1080×1920 基准，x1,y1,x2,y2；
# 19:11 现场截图实测行亮像素 y 628–655 / x 316–755，3x 放大 OCR 读出整行）。
OB_FIGHT_DURATION_BOX = (262, 616, 800, 668)
# 没识别到 Fight Duration（放弃长按的轮次）时用的兜底冷却，避免连续开面板重试
OB_FALLBACK_COOLDOWN = 35.0

# Obelisk 战斗页（长按结束停在 Time Left 0:00）战果读数（1080×1920 基准，x1,y1,x2,y2；
# 2.2.66 实测 1x OCR）：左上 Damage Dealt 面板是本场对 Obelisk 的累计伤害（"1.59qidc"）；
# Obelisk Health 血条的百分比与剩余血量（"100%" / "32.2sxdc"，像素字体的 5 会漏读）；
# Time Left 用来轮询战斗计时归零（"0:00"）。
OB_DAMAGE_BOX = (100, 115, 430, 210)
OB_HEALTH_BOX = (290, 450, 800, 510)
OB_TIME_LEFT_BOX = (620, 350, 780, 405)
OB_RESULT_WAIT_TIMEOUT = 2.0   # 长按结束后等 Time Left 归零的上限（秒）

# 活动页底部第一排的五个按钮（Fight/Refinery/Training/Snowflakes/Rewards），
# 主界面没有这一排。按钮是纯静态 UI，实测活动页像素差 0.0、主界面 60~90，比看返回按钮稳。
EVENT_UI_DIR = os.path.join(TEMPLATE_DIR, "event", "ui")
EVENT_UI_BOXES = [
    ("Fight", (101, 1639, 179, 1721)),
    ("Refinery", (301, 1639, 379, 1721)),
    ("Training", (501, 1639, 579, 1721)),
    ("Snowflakes", (701, 1639, 779, 1721)),
    ("Rewards", (901, 1639, 979, 1721)),
]
EVENT_UI_DIFF = 15.0
EVENT_UI_HITS = 2

# ---------------------------------------------------------------- AutoFarm / 观星 / Contract
# AutoFarm 资源阶段末尾切换 Auto 炸弹（Bomb 面板实机测量，1080×1920）
AUTO_BOMB_PANEL_TOGGLE = (945, 1605)
AUTO_BOMB_PANEL_TEMPLATE = "FireAll"
AUTO_BOMB_PANEL_THRESHOLD = 0.80
AUTO_BOMB_BUTTON_POS = (145, 1292)
AUTO_BOMB_BUTTON_BOX = (108, 1272, 182, 1314)  # UI 元素表 ROI [108,1272,74,42] -> x1,y1,x2,y2
AUTO_BOMB_GREEN_MIN = 0.25
AUTO_BOMB_RED_MIN = 0.25

STATS_MENU_POS = (539, 1816)
STATS_ENTRY_POS = (200, 1437)
STATS_SCROLL_START = (300, 1450)
STATS_SCROLL_END = (300, 500)
STATS_SCROLL_TIMES = 4
STATS_EXPORT_POS = (150, 1276)
STATS_EXPORT_BOX = (54, 1240, 246, 1312)
STATS_EXPORT_COLOR_MIN = 0.40

FLOOR_BTN_POS = (1012, 820)
FLOOR_CLOSE_POS = (539, 1556)
FLOOR_WORLD_POS = {1: (699, 156), 2: (789, 156), 3: (879, 156), 4: (969, 156)}
FLOOR_WORLD_BOX = {
    1: (671, 132, 727, 182), 2: (761, 132, 817, 182),
    3: (851, 132, 907, 182), 4: (941, 132, 997, 182),
}
FLOOR_GRID_X = (410, 830)
FLOOR_GRID_Y0 = 221
FLOOR_GRID_DY = 62
FLOOR_GREEN_MIN = 0.30

TOP_GEMS_BOX = (585, 48, 792, 90)
MINECART_ENTRY_POS = (1004, 65)
MINECART_ENTRY_BOX = (968, 28, 1040, 104)
MINECART_CLOSE_POS = (540, 1632)
MINECART_PANEL_BOX = (94, 158, 986, 1580)
MINECART_TAB_Y = 200
MINECART_TAB_X0 = 356
MINECART_TAB_DX = 100
MINECART_ROW_Y0 = 262
MINECART_ROW_H = 40
MINECART_ROW_X0 = 120
MINECART_ROW_W = 762
MINECART_VEIN_ROW_START = 6
# Veins 页 1..21 行对应 best_floor_data 的 21 种矿脉；未解锁行空白占位
MINECART_VEIN_ROW_COUNT = 21
MINECART_STAR_ROW_START = 1
# Stars 页 1..23 行固定对应 Aries..Hydra；后 3 行未解锁时为空行占位
MINECART_STAR_ROW_COUNT = 23
MINECART_VEIN_VAL_X = (495, 700)
# 放宽右边界，避免 No 不缩写 / Scientific / Engineering 长数字被裁掉
MINECART_STAR_VAL_X = (392, 760)

CONSTRUCT_MENU_POS = (539, 1816)
CONSTRUCT_ENTRY_POS = (600, 657)
CONSTRUCT_STATUES_POS = (540, 1673)
STATUE_COND_BOX = (98, 1320, 724, 1588)
STATUE_COND_BOXES = (
    (98, 1320, 306, 83), (404, 1320, 320, 83),
    (98, 1403, 306, 85), (404, 1403, 320, 85),
    (98, 1488, 306, 100), (404, 1488, 320, 100),
)
STATUE_GILD_POS = (850, 1437)

STARGAZING_MENU_POS = (539, 1816)
STARGAZING_ENTRY_POS = (800, 657)
STARGAZING_TAB_POS = {
    "stars": (240, 1673), "upgrades": (440, 1673),
    "super_stars": (640, 1673), "black_hole": (840, 1673),
}
STARGAZING_WISH_POS = (124, 313)
STARGAZING_WISH_BOX = (78, 274, 170, 352)
STARGAZING_WISH_RED_MIN = 0.15
# Wish 弹窗展开标志：Current Floor 青色文字区（基准 1080×1920，2026-12-30 实机量取）。
# 实机青字占比：弹窗展开 0.017~0.077、弹窗关闭/星卡页 0.000；弹窗关闭时 Stars 页
# “All Star Multi”的 Maxed 绿按钮落在 D/E 列框内，不能再用 A~E 列框红绿判弹窗。
STARGAZING_WISH_FLOOR_BOX = (386, 408, 700, 450)
STARGAZING_WISH_FLOOR_CYAN_MIN = 0.005
STARGAZING_WISH_ROTATION_POS = {
    "A": (478, 506), "B": (578, 506), "C": (678, 506),
    "D": (778, 506), "E": (878, 506),
}
STARGAZING_ROTATION_BOXES = {
    k: (v[0] - 42, v[1] - 32, v[0] + 42, v[1] + 32)
    for k, v in STARGAZING_WISH_ROTATION_POS.items()
}
STARGAZING_SCROLL_UP = ((540, 450), (540, 1550))
STAR_HIDE_MENU_POS = (94, 158)
STAR_HIDE_CHECK_POS = (113, 296)
STAR_HIDE_CHECK_BOX = (98, 281, 128, 311)
STAR_HIDE_WHITE_MIN = 0.10
STAR_HIDE_WHITE_OFF_MAX = 0.05
STAR_HEADER_SCAN_BOX = (380, 420, 680, 1620)
STAR_TOP_TITLE_BAND = (545, 650)  # 顶部槽位星名 OCR 中心 y（实测 Aries 598 / Draco 597）
STAR_CARD_STEP = 488              # 相邻星卡标题纵向步距（UI 元素表实测）
STAR_CARD_VISIBLE_BAND = (460, 1180)  # 星名中心 y 落入该区间才算整卡可见
STAR_SCROLL_TARGET_TOP_Y = 560    # 向上找回时把目标星名带到该 y（留足顶部余量）
STAR_SCROLL_TARGET_BOTTOM_Y = 1100  # 向下找回时把目标星名带到该 y（留足底部余量）
STAR_SCROLL_MIN_CONTENT_PX = 60.0
# 2026-12-30 实机标定：(手指滑动像素, 列表内容位移像素, 时长秒)
STAR_SCROLL_CALIBRATION = {
    "down": ((160, 64, 0.28), (320, 139, 0.30), (640, 308, 0.32), (950, 578, 0.34)),
    "up": ((160, 57, 0.28), (320, 144, 0.30), (640, 353, 0.32), (1100, 591, 0.34)),
}
STAR_FOLLOW_X = 164
STAR_FOLLOW_DY = 313
STAR_BUY_X = 820
STAR_BUY_DY = 346
STAR_BUY_BOX_REL = (734, 300, 172, 92)
STAR_BUY_RED_MIN = 0.25
STAR_BUY_GREEN_MIN = 0.25
STARGAZING_BLACK_HOLE_TEXT_BOXES = (
    (60, 1508, 220, 1638), (230, 1508, 390, 1638), (400, 1508, 560, 1638),
)
STARGAZING_BLACK_HOLE_FEED_POS = (860, 1505)   # Feed（同按钮双连点：第一击变橙待确认，第二击才执行）
STARGAZING_BLACK_HOLE_FEED_BOX = (780, 1457, 941, 1553)
BLACKHOLE_LOOKUP_MAX_ERROR = 0.10

DRONE_MENU_POS = (539, 1816)
DRONE_ENTRY_POS = (400, 297)
DRONE_SUITS_TAB_POS = (540, 1673)
DRONE_SUIT_X0 = 44
DRONE_SUIT_Y0 = 476
DRONE_SUIT_DX = 200
DRONE_SUIT_DY = 128
DRONE_SUIT_W = 192
DRONE_SUIT_H = 128
DRONE_SUIT_EQUIPPED_WHITE_MIN = 0.80
DRONE_SUITS_SCROLL_TOP = ((540, 500), (540, 1450))  # 手指下拖回顶，收回保留的滚动偏移


def event_shape_key(name):
    """把「Bauble（G）」这类名字还原成形状名「Bauble」，普通版和（G）版同形。"""
    n = name.strip()
    for suffix in ("（G）", "(G)"):
        if n.endswith(suffix):
            return n[:-len(suffix)].strip()
    return n


def event_gold_ratio(img):
    """命中块里金色像素占比，用来区分普通版和（G）版。"""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    gold = (h >= 12) & (h <= 45) & (s >= 90) & (v >= 90)
    return float(gold.mean())


_EVENT_TEMPLATES_CACHE = None


def load_event_templates():
    """活动页资源小图标放在 templates\\event 里（Bauble/Cookie/.../gift）。"""
    global _EVENT_TEMPLATES_CACHE
    if _EVENT_TEMPLATES_CACHE is None:
        _EVENT_TEMPLATES_CACHE = _load_images_from_dir(
            os.path.join(TEMPLATE_DIR, "event"))
    return _EVENT_TEMPLATES_CACHE


_EVENT_UI_CACHE = None


def load_event_ui():
    """活动页底部第一排五个按钮的小图，用来判「现在是不是活动页」。"""
    global _EVENT_UI_CACHE
    if _EVENT_UI_CACHE is not None:
        return _EVENT_UI_CACHE
    out = []
    for name, box in EVENT_UI_BOXES:
        for ext in SUPPORTED_EXT:
            path = os.path.join(EVENT_UI_DIR, name + ext)
            if not os.path.isfile(path):
                continue
            image = imread_unicode(path)
            if image is not None:
                out.append((name, box, image))
            break
    _EVENT_UI_CACHE = out
    return out


def suppress_close_candidates(candidates, min_dist, *, x_index, y_index,
                              limit=None):
    """对已按优先级排序的候选做方形 NMS，保留原元组和先后顺序。"""
    kept = []
    for candidate in candidates:
        cx, cy = candidate[x_index], candidate[y_index]
        if all(abs(cx - old[x_index]) > min_dist
               or abs(cy - old[y_index]) > min_dist for old in kept):
            kept.append(candidate)
            if limit is not None and len(kept) >= limit:
                break
    return kept


def find_event_points(frame, tpls, bands, threshold, scales, nms=45,
                      gift_threshold=0.72, gift_scales=None, ky=1.0):
    """在左右两条列带里找所有资源图标，返回 [(cx, cy, 名称, 分数)]。

    Bauble / Cookie / Gingerbread / Sleigh Bell / Holly 及其（G）版都是按实测
    尺寸截的模板，用 scales 做小范围缩放比对；同形状的普通版与（G）版共用一个
    位置，最后由命中块的金色占比决定报哪个名字（≥EVENT_GOLD_RATIO 记为（G））。
    gift 单独一套 88x84 模板和专用阈值。
    """
    groups = {}
    gift_tpl = None
    gift_scale_list = (tuple(gift_scales) if gift_scales is not None
                       else (0.95, 1.0, 1.05))
    try:
        ky = float(ky)
    except (TypeError, ValueError):
        ky = 1.0
    if not math.isfinite(ky) or ky <= 0:
        ky = 1.0
    for tname, tpl in tpls.items():
        if tname.lower() == "gift":
            gift_tpl = tpl
            continue
        groups.setdefault(event_shape_key(tname), []).append(tpl)

    cand = []
    for bx0, by0, bx1, by1 in bands:
        roi = frame[by0:by1, bx0:bx1]
        if roi.size == 0:
            continue
        if gift_tpl is not None:
            for scale in gift_scale_list:
                tpl = template_at_scale(gift_tpl, scale)
                th, tw = tpl.shape[:2]
                if th >= roi.shape[0] or tw >= roi.shape[1]:
                    continue
                res = cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED)
                ys, xs = np.where(res >= gift_threshold)
                for y, x in zip(ys, xs):
                    cand.append((float(res[y, x]), "gift",
                                 int(x + bx0 + tw // 2), int(y + by0 + th // 2)))
        for shape, variants in groups.items():
            for scale in scales:
                for tpl0 in variants:
                    tpl = template_at_scale(tpl0, scale)
                    th, tw = tpl.shape[:2]
                    if th >= roi.shape[0] or tw >= roi.shape[1]:
                        continue
                    res = cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED)
                    ys, xs = np.where(res >= threshold)
                    for y, x in zip(ys, xs):
                        cand.append((float(res[y, x]), shape,
                                     int(x + bx0 + tw // 2), int(y + by0 + th // 2)))

    cand.sort(reverse=True)
    kept = suppress_close_candidates(cand, nms, x_index=2, y_index=3)

    points = []
    gold_half = max(1, int(round(30 * ky)))
    for score, shape, cx, cy in kept:
        if shape == "gift":
            points.append((cx, cy, "gift", score))
            continue
        patch = frame[max(0, cy - gold_half):cy + gold_half,
                      max(0, cx - gold_half):cx + gold_half]
        gold = (event_gold_ratio(patch)
                if patch.shape[:2] == (gold_half * 2, gold_half * 2) else 0.0)
        name = shape + ("（G）" if gold >= EVENT_GOLD_RATIO else "")
        points.append((cx, cy, name, score))
    points.sort(key=lambda v: v[1])
    return points


def crop_region(frame, region):
    """按 [x, y, w, h] 裁剪并修正越界，返回 (crop, x, y)；无效时 crop 为 None。"""
    if frame is None or not region or len(region) < 4:
        return None, 0, 0
    fh, fw = frame.shape[:2]
    l, t, w, h = [int(v) for v in region[:4]]
    l = max(0, min(l, fw - 1))
    t = max(0, min(t, fh - 1))
    w = max(1, min(w, fw - l))
    h = max(1, min(h, fh - t))
    crop = frame[t:t + h, l:l + w]
    if crop.size == 0:
        return None, 0, 0
    return crop, l, t


def match_one(frame, tpl, threshold, scales, region=None):
    """整帧或指定区域找模板，支持多尺度。region 为 [x, y, w, h]。"""
    ox, oy = 0, 0
    if region:
        crop, ox, oy = crop_region(frame, region)
        if crop is None:
            return None
        frame = crop
    fh, fw = frame.shape[:2]
    best_score, best_box = 0.0, None

    for scale in scales:
        img = template_at_scale(tpl, scale)
        th, tw = img.shape[:2]
        if th > fh or tw > fw:
            continue
        result = cv2.matchTemplate(frame, img, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)
        if max_val > best_score:
            best_score = max_val
            best_box = (max_loc[0], max_loc[1], tw, th)

    if best_box is None or best_score < threshold:
        return None
    x, y, w, h = best_box
    return best_score, (x + w // 2 + ox, y + h // 2 + oy)


def find_all(frame, tpl, threshold, limit, min_dist, region=None,
             scales=None):
    """一帧里找出所有达到阈值的匹配点，NMS 去重（同屏多个礼包用）。

    region 给定时只在 [x, y, w, h] 内搜索，返回的坐标仍是整帧坐标。
    scales 给定时按多个缩放比例各匹配一次再合并（礼包远近大小不一）。
    """
    ox = oy = 0
    if region and len(region) >= 4:
        crop, ox, oy = crop_region(frame, region)
        if crop is None:
            return []
        frame = crop

    fh, fw = frame.shape[:2]
    limit = max(1, int(limit))
    pool = []
    for s in (scales or [1.0]):
        s = float(s)
        t = template_at_scale(tpl, s, near_one=1e-3)
        th, tw = t.shape[:2]
        if th > fh or tw > fw:
            continue
        result = cv2.matchTemplate(frame, t, cv2.TM_CCOEFF_NORMED)
        for _ in range(limit * 3):
            _, score, _, loc = cv2.minMaxLoc(result)
            if score < threshold:
                break
            pool.append((float(score), loc[0] + tw // 2 + ox,
                         loc[1] + th // 2 + oy))
            x0 = max(0, loc[0] - min_dist // 2)
            x1 = min(result.shape[1], loc[0] + min_dist // 2)
            y0 = max(0, loc[1] - min_dist // 2)
            y1 = min(result.shape[0], loc[1] + min_dist // 2)
            result[y0:y1, x0:x1] = -1.0

    pool.sort(key=lambda c: -c[0])
    return suppress_close_candidates(
        pool, min_dist * 0.7, x_index=1, y_index=2, limit=limit)


def scale_geometry(cfg, kx, ky):
    """把几何副本里所有坐标从基准分辨率换算到模拟器实际分辨率。"""

    def point(pt):
        if isinstance(pt, (list, tuple)) and len(pt) == 2:
            return [int(round(pt[0] * kx)), int(round(pt[1] * ky))]
        return pt

    def box(bx):
        if isinstance(bx, (list, tuple)) and len(bx) == 4:
            return [int(round(bx[0] * kx)), int(round(bx[1] * ky)),
                    int(round(bx[2] * kx)), int(round(bx[3] * ky))]
        return bx

    for item in (cfg.get("items") or {}).values():
        if "trigger_pos" in item:
            item["trigger_pos"] = point(item["trigger_pos"])
        if "region" in item:
            item["region"] = box(item["region"])
        if "rect" in item:
            item["rect"] = box(item["rect"])
        for key in ("entry", "fight", "panel_toggle", "fire_all"):
            if key in item:
                item[key] = point(item[key])
        if isinstance(item.get("bands"), list):
            item["bands"] = [box(band) for band in item["bands"]]
        if isinstance(item.get("cells"), list):
            item["cells"] = [point(cell) for cell in item["cells"]]
        ready_fill = item.get("ready_if_fill")
        if isinstance(ready_fill, dict) and isinstance(
                ready_fill.get("bands"), list):
            ready_fill["bands"] = [box(band) for band in ready_fill["bands"]]
        for step in item.get("sequence") or []:
            if "pos" in step:
                step["pos"] = point(step["pos"])
            if "else_pos" in step:
                step["else_pos"] = point(step["else_pos"])
            for key in ("region", "attack_region"):
                if key in step:
                    step[key] = box(step[key])
            if "dx" in step:
                step["dx"] = int(round(step["dx"] * kx))
            if "dy" in step:
                step["dy"] = int(round(step["dy"] * ky))
            if "min_area" in step:
                step["min_area"] = max(
                    1, int(round(step["min_area"] * kx * ky)))
            for slot in step.get("slots") or []:
                if "label" in slot:
                    slot["label"] = box(slot["label"])
                if "pos" in slot:
                    slot["pos"] = point(slot["pos"])
            scroll = step.get("scroll") or {}
            if "from" in scroll:
                scroll["from"] = point(scroll["from"])
            if "to" in scroll:
                scroll["to"] = point(scroll["to"])
            if "axis_x" in scroll:
                scroll["axis_x"] = int(round(scroll["axis_x"] * kx))


def scaled_geometry(cfg, kx, ky):
    """返回运行期几何副本，绝不修改调用方共享的规范几何。

    分辨率偏差不超过 1% 时只做深复制，不做坐标取整。
    """
    cloned = copy.deepcopy(cfg)
    if abs(kx - 1) > 0.01 or abs(ky - 1) > 0.01:
        scale_geometry(cloned, kx, ky)
    return cloned


class Viewport:
    """运行期几何视口：设备尺寸、基准换算倍率与模板缩放。

    按 contracts.ViewportPort 结构实现（本文件不导入 contracts）。
    两套口径分开：point/box 跟随可配置的 device_base（kx/ky）；
    frame_scale/xyxy 按当前帧对固定 1080×1920 严格换算，无容差特例。
    """

    def __init__(self, base_size=(1080, 1920)):
        self._dev_w, self._dev_h = int(base_size[0]), int(base_size[1])
        self._kx = self._ky = 1.0
        self._scales = (1.0,)

    @property
    def kx(self):
        return self._kx

    @property
    def ky(self):
        return self._ky

    @property
    def scales(self):
        return self._scales

    @property
    def dev_w(self):
        return self._dev_w

    @property
    def dev_h(self):
        return self._dev_h

    def update(self, device_size, base_size, scales):
        """按设备尺寸与基准尺寸重算倍率并记录模板缩放；返回几何是否变化。"""
        old = (self._dev_w, self._dev_h, self._kx, self._ky, self._scales)
        self._dev_w, self._dev_h = int(device_size[0]), int(device_size[1])
        self._kx = self._dev_w / float(base_size[0])
        self._ky = self._dev_h / float(base_size[1])
        self._scales = tuple(scales)
        return old != (self._dev_w, self._dev_h, self._kx, self._ky, self._scales)

    def point(self, pt):
        """把基准分辨率坐标点换算成当前设备像素。"""
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            return pt
        return [int(round(pt[0] * self._kx)), int(round(pt[1] * self._ky))]

    def box(self, box):
        """把基准分辨率 [x,y,w,h] 或 [x1,y1,x2,y2] 框换算成当前设备像素。"""
        if not isinstance(box, (list, tuple)) or len(box) < 4:
            return box
        return [int(round(box[0] * self._kx)), int(round(box[1] * self._ky)),
                int(round(box[2] * self._kx)), int(round(box[3] * self._ky))]

    @staticmethod
    def frame_scale(frame_shape):
        """按当前帧尺寸对固定 1080×1920 基准算 sx/sy（裁剪帧时不能用 kx/ky 顶替）。"""
        h, w = frame_shape[:2]
        return w / 1080.0, h / 1920.0

    def xyxy(self, box, frame_shape):
        """把基准 1080x1920 的 x1,y1,x2,y2 框换算到当前帧；严格按帧比例，无容差特例。"""
        sx, sy = self.frame_scale(frame_shape)
        x1, y1, x2, y2 = box
        return (int(round(x1 * sx)), int(round(y1 * sy)),
                int(round(x2 * sx)), int(round(y2 * sy)))

    def config_geometry(self, cfg):
        """返回按当前倍率缩放的几何副本（不修改传入对象）。"""
        return scaled_geometry(cfg, self._kx, self._ky)
# Arcanist 脚本（Essence 子页）固定坐标与判定阈值（基准 1080×1920，见 UI 元素表 15-Arcanist.md）
ARCANIST_MENU_POS = (539, 1816)
ARCANIST_ENTRY_POS = (600, 837)
ARCANIST_SATCHEL_POS = (950, 1695)
# Arcanist 页面校验：左上角红底菜单按钮 + 右下 Satchel 按钮橙底比例；
# Satchel 弹层打开时按钮选中变亮橙、红底比例显著下降。
ARCANIST_MENU_BTN_BOX = (70, 130, 130, 190)
ARCANIST_SATCHEL_BTN_BOX = (876, 1646, 1024, 1746)
ARCANIST_PAGE_RED_MIN = 0.25
ARCANIST_PAGE_ORANGE_MIN = 0.45
ARCANIST_SATCHEL_OPEN_MAX_RED = 0.25
ARCANIST_ESSENCE_TAB_POS = (168, 1680)
ARCANIST_LEFT_POS = (820, 287)
ARCANIST_RIGHT_POS = (920, 290)
ARCANIST_AWAY_POPUP_BOX = (400, 560, 280, 72)   # x, y, w, h：While you were away 弹窗 Tap to dismiss 文本区
ARCANIST_AWAY_DISMISS_POS = (540, 598)          # Tap to dismiss 文本中心
ARCANIST_AWAY_POPUP_TIMEOUT = 0.8               # 等待弹窗出现/消失的单次轮询上限（秒）
ARCANIST_AWAY_POPUP_TRIES = 2                   # 最多点按次数
# 游戏内 Essence 轮播顺序（从左到右），识别/切换方向依赖此顺序，不能按文件名排序
ESSENCE_NAMES = ("Soft", "Dense", "Jagged", "Necrotic", "Chromatic")
ESSENCE_SATCHEL_CELLS = tuple((128 + 120 * i, 1334, 104, 64) for i in range(5))
ESSENCE_BATTLE_WAIT_RATIO = 0.30      # 剩余血量低于该比例才等战斗结束
ESSENCE_BATTLE_WAIT_TIMEOUT = 120.0   # 等待战斗结束上限（秒）
ESSENCE_BATTLE_POLL = 0.4             # 等待时截帧轮询间隔（秒）


def essence_spec_issues(icons=None):
    """检查 Essence 名单、Satchel 格位与图标模板是否一致，返回问题列表。"""
    icons = load_essence_icons() if icons is None else (icons or {})
    issues = []
    if len(ESSENCE_SATCHEL_CELLS) != len(ESSENCE_NAMES):
        issues.append("Essence 名单 %d 种但 Satchel 格位 %d 个"
                      % (len(ESSENCE_NAMES), len(ESSENCE_SATCHEL_CELLS)))
    missing = [name for name in ESSENCE_NAMES if name not in icons]
    if missing:
        issues.append("缺少 Essence 图标模板：%s（templates\\essence）"
                      % "、".join(missing))
    extra = sorted(name for name in icons if name not in ESSENCE_NAMES)
    if extra:
        issues.append("templates\\essence 有未登记图标模板：%s" % "、".join(extra))
    return issues

# Codes 脚本（Options → Codes 兑换面板）固定坐标与阈值（基准 1080×1920，见 UI 元素表 20-其他菜单页.md）
CODES_MENU_POS = (539, 1816)
CODES_OPTIONS_POS = (480, 1437)
CODES_LINK_POS = (539, 1611)
CODES_ENTRY_BOX = (472, 1562, 608, 1656)       # x1, y1, x2, y2：Options 底部 Codes 入口
CODES_ENTRY_RED_MIN = 0.50                     # 常态红/面板打开橙都算入口存在
CODES_PANEL_BOX = (90, 600, 990, 990)          # 主面板判定框
CODES_PANEL_GRAY_MIN = 0.50
CODES_ECHO_Y = (640, 720)                      # 输入回显盒所在横向带
CODES_ECHO_WHITE_MIN = 120                     # 白字像素低于此值算空态（空框 `> <` 约 72）
CODES_MSG_ZONE = (150, 645, 940, 760)          # 提示行黄字检测区（避开 Options 页左侧黄块）
CODES_YELLOW_MIN_PIXELS = 25
CODES_CLEAR_POS = (939, 972)
CODES_SUBMIT_POS = (539, 1126)
CODES_SUBMIT_BOX = (454, 1090, 626, 1164)      # Submit 按钮框
CODES_SUBMIT_READY_MIN = 0.40                  # 常态红占比上限阈值（实测 0.93）
CODES_SUBMIT_COOLDOWN_MAX = 0.15               # 冷却暗红占比上限（实测 0.004）
CODES_KEYS = {
    "Q": (133, 796), "W": (223, 796), "E": (313, 796), "R": (403, 796),
    "T": (493, 796), "Y": (583, 796), "U": (673, 796), "I": (763, 796),
    "O": (853, 796), "P": (943, 796),
    "A": (155, 884), "S": (245, 884), "D": (335, 884), "F": (425, 884),
    "G": (515, 884), "H": (605, 884), "J": (695, 884), "K": (785, 884),
    "L": (875, 884),
    "Z": (187, 972), "X": (277, 972), "C": (367, 972), "V": (457, 972),
    "B": (547, 972), "N": (637, 972), "M": (727, 972),
}
CODES_TAP_WAIT = 0.25                          # 键帽逐字点击间隔（秒）
CODES_TAP_WAIT_SLOW = 0.35                     # 回显不符重打时的慢速间隔
CODES_SUBMIT_POLL = 0.35                       # Submit 后轮询提示间隔
CODES_SUBMIT_TIMEOUT = 7.0                     # 等提示文案上限（秒）
CODES_RESET_TIMEOUT = 6.0                      # 等提示自动清空/按钮恢复上限

# relics刷新 小工具（Relics 界面，基准 1080×1920，见 UI 元素表 04-Relics.md）
RELICS_MENU_POS = (539, 1816)              # 主界面底部菜单
RELICS_ENTRY_POS = (800, 297)              # 菜单里的 Relics 入口
RELICS_SUMMARY_POS = (90, 357)             # Summary 按钮（进入后 / 开完箱都能打开）
RELICS_SUMMARY_CLOSE_POS = (540, 1433)     # Summary 页底部 Tap to close
RELICS_REROLL_POS = (220, 237)             # Reroll 按钮（展开 200 钻下拉）
RELICS_BUY_200_POS = (884, 497)            # 200 钻确认按钮（同按钮双连点：第一击变橙待确认，第二击才扣钻；0.10 秒已实测）
RELICS_OPEN_ALL_POS = (860, 237)           # Open All 开箱
RELICS_AVG_BOX = (764, 1430, 1020, 1502)   # Divine 档 Your Average 数字 OCR 区 x1, y1, x2, y2
RELICS_AVG_TAP_POS = ((RELICS_AVG_BOX[0] + RELICS_AVG_BOX[2]) // 2,
                      (RELICS_AVG_BOX[1] + RELICS_AVG_BOX[3]) // 2)  # 识别区中心：读不出 Your Average 时点它关掉 Summary / 挡屏弹层
RELICS_OPENALL_BOX = (766, 186, 954, 288)  # Open All 按钮红占比判定框 x1, y1, x2, y2
RELICS_OPENALL_DIM_MAX = 0.10              # 红占比低于此值算开箱结束（实测 0.608 → 0.000）
RELICS_OPENALL_READY_MIN = 0.55            # 红占比 ≥ 此值算重置完成/Open All 可点（实测 0.606，过渡暗态 ≤0.18）
RELICS_OPENALL_READY_TIMEOUT = 3.0         # 200 钻双连点后等 Open All 亮起的上限（秒）
RELICS_OPENALL_FEEDBACK_TIMEOUT = 1.2      # 点 Open All 后等列表出现变化确认生效的上限（秒）
RELICS_OPENALL_TAP_ATTEMPTS = 3            # Open All 没生效时最多点几次（含第 1 次）
RELICS_LIST_BOX = (780, 680, 1020, 1040)   # 开箱后右侧词条数值区（避开左侧 Relics Refunded 提示条）
RELICS_LIST_PIXEL_DIFF = 25                # 数值区像素差超过此值算变化
RELICS_LIST_CHANGE_MIN = 0.02              # 变化像素占比 ≥ 此值算开箱已启动（实测点击后约 0.56，静止 ≤0.0005）
RELICS_OPENALL_POLL = 0.25                 # 开箱轮询间隔（秒）
RELICS_OPENALL_TIMEOUT = 120.0             # 等开箱结束上限（秒）
RELICS_READ_TRIES = 3                      # Your Average 最多读几次（每次重截一帧）
RELICS_READ_REOPEN_TRIES = 1               # 读不出时点识别区关掉弹层、再点 Summary 重开重读的最多轮数
RELICS_READ_RETRY_WAIT = 0.15              # 重读前等待（秒）
RELICS_READ_OCR_SCALE = 2                  # OCR 裁剪放大倍率
RELICS_MIN_ROUND_REMAIN = 30.0             # 空档剩余不足这么多秒就不再开新一轮重抽

# 重生 小工具（Upgrades Buy All / Contracts / Prestige / 主界面 World Quest，基准 1080×1920）
REBIRTH_UPGRADES_POS = (240, 1813)         # 主界面底栏第 2 快捷按钮 Upgrades
REBIRTH_CONTRACTS_POS = (360, 1813)        # 主界面底栏第 3 快捷按钮 Contracts
REBIRTH_BUY_ALL_POS = (888, 1710)          # Upgrades 页右下角 Buy All
REBIRTH_BUY_ALL_BOX = (818, 1680, 960, 1746)   # Buy All 按钮判定框 x1, y1, x2, y2
REBIRTH_BUY_ALL_RED_MIN = 0.55             # 红占比 ≥ 此值算 Buy All 红色待点（实测 Upgrades 0.726，其它页 ≤0.459）
REBIRTH_BUY_ALL_ORANGE_MIN = 0.55          # 橙占比 ≥ 此值算 Buy All 橙色待确认（录屏实测橙态 0.64~0.79、红态 0.00）
REBIRTH_BUY_ALL_ROUNDS = 2                 # 每轮进 Upgrades 做两轮 Buy All（第 2 轮兜底，只要求确认点过）
REBIRTH_BUY_ALL_ROUND_GAP = 1.0            # 两轮 Buy All 轮间固定等待（第 1 轮确认回红后等 1 秒再做第 2 轮，实测真实购买 CD 约 1 秒）
REBIRTH_BUY_ALL_RETURN_GAP = 1.0           # 第 2 轮 Buy All 确认回红后返回主界面前的固定等待（秒）
REBIRTH_BUY_ALL_FEEDBACK_TIMEOUT = 0.9     # 单次点击后轮询按钮变色上限（秒）
REBIRTH_BUY_ALL_TAP_ATTEMPTS = 4           # 单次点击未变色时最多点几次（含第 1 次，被结算吞掉的点击靠补点补回）
REBIRTH_MENU_POS = (539, 1816)             # 主界面底部菜单
REBIRTH_PRESTIGE_ENTRY_POS = (200, 297)    # 底部菜单 Prestige 入口
REBIRTH_PRESTIGE_POS = (540, 685)          # Prestige 页红色 Prestige 按钮（同按钮双连点）
REBIRTH_PRESTIGE_BOX = (400, 660, 680, 710)   # Prestige 按钮判定框 x1, y1, x2, y2
REBIRTH_PRESTIGE_RED_MIN = 0.55            # 红占比 ≥ 此值算 Prestige 页就绪（实测 0.844，其它页 ≤0.289）
REBIRTH_AUTO_POS = (1012, 1014)            # 主界面右侧楼层 Auto（自动下一层）
REBIRTH_AUTO_BOX = (976, 990, 1048, 1040)  # Auto 判定框 x1, y1, x2, y2
REBIRTH_AUTO_GREEN_MIN = 0.10              # 绿色像素占比 ≥ 此值判已开启（实测开 0.2444 / 关 0.0000）
REBIRTH_CONTRACT_HOLD = 0.5                # 进 Contracts 页后停留（秒）等 Auto Complete 生效
REBIRTH_CONTRACT_LIST_BOX = (860, 483, 1000, 1658)   # Contracts 升级列表右侧购买按钮列扫描区 x1, y1, x2, y2
REBIRTH_CONTRACT_ROW_MIN_H = 30            # 按钮色块高度下限（基准像素）
REBIRTH_CONTRACT_ROW_MAX_H = 130           # 按钮色块高度上限（基准像素）
REBIRTH_CONTRACT_ROW_MARGIN = 20           # 行中心需落在列表视口内缩这么多像素（跳过被底栏遮住半截的行）
REBIRTH_CONTRACT_BUTTON_BOX_REL = (858, -47, 144, 94)   # 购买按钮判定框相对行中心（左 x、上偏移、宽、高）
REBIRTH_CONTRACT_LEVEL_BOX_REL = (708, -51, 124, 48)    # 等级框相对行中心（左 x、上偏移、宽、高；行签名用）
REBIRTH_CONTRACT_SIG_PIXEL_DIFF = 20       # 行签名灰度差超过此值的像素算变化
REBIRTH_CONTRACT_SIG_CHANGE_MIN = 0.003    # 签名变化像素占比 ≥ 此值算页面已变化（换行实测 0.026，静止 0.000）
REBIRTH_CONTRACT_BUY_X = 930               # 购买按钮点击 x
REBIRTH_CONTRACT_BUY_RED_MIN = 0.25        # 亮红占比 ≥ 此值算可买
REBIRTH_CONTRACT_BUY_GREEN_MIN = 0.25      # 绿色 Maxed 占比 ≥ 此值算已满级
REBIRTH_CONTRACT_BUY_DARK_MIN = 0.20       # 暗红占比 ≥ 此值算点数不足
REBIRTH_CONTRACT_MULT_POS = (840, 1717)    # Contracts 底栏 Buy Max 按钮中心
REBIRTH_CONTRACT_MULT_BOX = (764, 1680, 916, 1754)   # Buy Max 按钮判定框 x1, y1, x2, y2
REBIRTH_CONTRACT_MULT_GREEN_MIN = 0.25     # 绿色占比 ≥ 此值算 Buy Max 已选中（实测 0.543）
REBIRTH_CONTRACT_CLICK_TIMEOUT = 1.2       # 点升级项后等按钮状态变化上限（秒）
REBIRTH_CONTRACT_TAP_RETRY = 2             # 点击后页面无变化（签名没变）时再补点次数上限
REBIRTH_CONTRACT_MAX_CLICKS = 8            # 单次进页最多点几次升级项（防死循环）
REBIRTH_PAGE_TIMEOUT = 1.6                 # 点入口后等页面就绪上限（秒）
REBIRTH_INTERVAL = 60.0                    # 两轮之间的间隔（秒；暂停/空档外不计）
REBIRTH_MIN_ROUND_REMAIN = 20.0            # 空档剩余不足这么多秒就不再开新一轮

# Cards 自动合成（基准 1080×1920，见 UI 元素表 09-Cards.md）
CARD_COMBINE_MENU_POS = (539, 1816)          # 主界面底部菜单
CARD_COMBINE_ENTRY_POS = (200, 657)          # 菜单展开后的 Cards 入口
CARD_COMBINE_TAB_POS = (380, 1676)           # 底部 Cards 页签
CARD_COMBINE_CLOSE_POS = (660, 1812)         # 底部导航关闭 X，回主界面
CARD_COMBINE_ACTION_POS = (930, 548)         # Combine / Ignite 共用中心
CARD_COMBINE_RESULT_TAP_POS = (540, 1400)    # 结果页任意处点一次继续
CARD_COMBINE_PANEL_BOX = (56, 220, 1028, 476)   # 详情面板内填充 xyxy
CARD_COMBINE_ODDS_BOX = (706, 128, 938, 192)    # 右上 Card Odds 按钮
CARD_COMBINE_PANEL_RGB = (156, 44, 66)       # 详情面板深红底
CARD_COMBINE_ODDS_RGB = (165, 28, 41)        # Card Odds / 关闭 X 常态红
CARD_COMBINE_COLOR_TOL = 22
CARD_COMBINE_PANEL_MIN = 0.25                # 页面判定：面板红占比下限（实测 0.56~1.0）
CARD_COMBINE_ODDS_MIN = 0.25                 # 页面判定：Card Odds 红占比下限（实测 0.51）
CARD_COMBINE_TITLE_BOX = (70, 236, 1040, 290)   # 详情标题 OCR xyxy
CARD_COMBINE_PROGRESS_BOX = (340, 516, 720, 584)  # 进度 x/10 读数 OCR xyxy
CARD_COMBINE_ACTION_BOX = (850, 512, 1010, 584)   # 按钮文字 OCR xyxy
CARD_COMBINE_COMBINE_RGB = (173, 105, 239)   # 10/10 启用态紫底
CARD_COMBINE_IGNITE_RGB = (214, 109, 49)     # 10/10 启用态橙底
CARD_COMBINE_ACTION_TOL = 30
CARD_COMBINE_ACTION_MIN = 0.25               # 实测启用态 0.56 / 0.61
CARD_COMBINE_HINT_BOX = (140, 1380, 940, 1500)  # Tap to skip / Tap anywhere to continue
CARD_COMBINE_GRID_X = (96, 984)              # 卡牌网格 x 范围
CARD_COMBINE_GRID_Y = (588, 1616)            # 卡牌网格可视 y 范围
CARD_COMBINE_SLOT_W = 88
CARD_COMBINE_SLOT_H = 128
CARD_COMBINE_COL_STEP = 100
CARD_COMBINE_ROW_STEP = 150
CARD_COMBINE_ROW_TOP_OFFSET = 118            # 首行卡顶相对分类标题条顶
CARD_COMBINE_HEADER_X = (0, 330)             # 分类标题条左栏
CARD_COMBINE_HEADER_SCAN_Y = (500, 1620)     # 标题条扫描范围（避开 494 固定分隔线与底部页签）
CARD_COMBINE_HEADER_FILL_RGB = (107, 81, 82)
CARD_COMBINE_HEADER_EDGE_RGB = (148, 125, 123)
CARD_COMBINE_HEADER_TOL = 22
CARD_COMBINE_HEADER_MIN_EDGE = 0.55
CARD_COMBINE_HEADER_MIN_FILL = 0.45
CARD_COMBINE_HEADER_OCR_BOX = (20, -2, 330, 54)  # 相对标题条顶 y 的偏移框
CARD_COMBINE_SCROLL_X = 1035                 # 网格右侧空白滑动列
CARD_COMBINE_SCROLL_CENTER_Y = 1025          # 上下滑动对称中心
CARD_COMBINE_SCROLL_MAX_STEP = 650
CARD_COMBINE_SCROLL_MIN_STEP = 60
CARD_COMBINE_SCROLL_GAIN = 0.58              # 实测 ADB 拖动 650→约 375px、250→约 130~150px
CARD_COMBINE_SCROLL_DURATION = 0.35
CARD_COMBINE_MAX_SCROLL_TRIES = 40
CARD_COMBINE_HEADER_SAFE_Y = (600, 1520)     # 标题条顶边可稳定识别的可视范围
CARD_COMBINE_ANCHOR_TOL = 45                 # 标题条对齐目标顶边允许误差
CARD_COMBINE_MISC_WINDOWS = (("Misc", 680.0), ("Drones", 1040.0))  # 两段窗口锚定分类与目标顶边
CARD_COMBINE_POLL = 0.35
CARD_COMBINE_ANIM_TIMEOUT = 12.0             # 自然动画实测约 2.4s；留足等待上限
CARD_COMBINE_RESULT_WAIT = 0.8
CARD_COMBINE_GRID_SETTLE = 0.4
CARD_COMBINE_FLOAT_SAMPLES = 4               # 停稳后连抓 4 帧，约覆盖一整周期
CARD_COMBINE_FLOAT_INTERVAL = 0.45
CARD_COMBINE_FLOAT_MIN_PEAK = 4.0            # 实测可合成 8px、静态 0px
CARD_COMBINE_FLOAT_SEARCH_PAD = 14
CARD_COMBINE_FLOAT_MIN_SCORE = 0.70
CARD_COMBINE_FLOAT_TEMPLATE_HALF_X = 32
CARD_COMBINE_FLOAT_TEMPLATE_Y = (28, 100)    # 卡面内部模板相对卡顶
CARD_COMBINE_SELECTED_MIN = 0.08             # 选中亮黄框外环占比（实测 0.20~0.33，邻卡 0）
CARD_COMBINE_SELECTED_RING_INSET = 10
CARD_COMBINE_FAIL_LABEL = "card_combine_fail"

# Cards 左上 Menu Options 弹窗里的两个隐藏开关（基准 1080×1920，实机标定）
CARD_HIDE_MENU_BTN_POS = (96, 160)            # 左上角打开 Menu Options
CARD_HIDE_UNOWNED_POS = (114, 296)            # Hide Unowned Cards 复选框中心
CARD_HIDE_MAXED_POS = (114, 372)              # Hide Maxed Cards 复选框中心
CARD_HIDE_PANEL_BOX = (68, 200, 472, 436)     # 弹窗黑底面板区域 xyxy
CARD_HIDE_PANEL_DARK_MIN = 0.50               # 弹窗打开判定：暗色占比（实测 0.85 / 关闭 0.02）
CARD_HIDE_CHECK_UNOWNED_BOX = (88, 270, 140, 322)  # 复选框区域 xyxy
CARD_HIDE_CHECK_MAXED_BOX = (88, 346, 140, 398)
CARD_HIDE_CHECK_WHITE_MIN = 0.15              # 勾选判定：白勾占比（实测 0.34 / 未勾 0.00）
CARD_COMPENDIUM_SHOT_PREFIX = "card_compendium"
