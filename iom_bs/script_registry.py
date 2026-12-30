# -*- coding: utf-8 -*-
"""脚本元数据注册表（唯一来源）。

新增脚本时只在 SCRIPT_SPECS 末尾追加一条 ScriptSpec，以下清单自动派生：
ITEM_NAMES、分支集合、默认配置、说明文案、徽章配色、参数窗脚本、
根目录同名模板要求、非提示框截图排除前缀、间隔只执行一次集合。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_BRANCHES = ("main", "gap")
_PREFIX_RE = re.compile(r"^[a-z0-9_]+$")


@dataclass(frozen=True)
class ScriptSpec:
    name: str
    branch: str
    description: str
    badge_colors: tuple[str, str]
    has_param_dialog: bool
    needs_root_named_template: bool
    non_prompt_shot_prefixes: tuple[str, ...]
    gap_once: bool
    default_item: dict


SCRIPT_SPECS = (
    ScriptSpec(
        name="AutoFarm", branch="main", description="自动切层刷资源",
        badge_colors=("#FFE8D6", "#C7600F"),
        has_param_dialog=True, needs_root_named_template=False,
        non_prompt_shot_prefixes=("autofarm",), gap_once=False,
        default_item={
            "enabled": False, "mode": "statue",
            "stargaze_threshold_value": 1.0,
            "stargaze_threshold_unit": "t",
            "statue_gems_fallback": "blackhole",
            "stargaze_submode": "farm",
            "blackhole_feed_mode": "auto",
            "blackhole_fill_order": "star_vein",
        },
    ),
    ScriptSpec(
        name="Card", branch="main", description="抽卡牌",
        badge_colors=("#EFE7FB", "#7A52C7"),
        has_param_dialog=False, needs_root_named_template=False,
        non_prompt_shot_prefixes=("card_combine",), gap_once=False,
        default_item={"enabled": True},
    ),
    ScriptSpec(
        name="Store", branch="main", description="免费礼包领取",
        badge_colors=("#FFE9D2", "#C77A16"),
        has_param_dialog=False, needs_root_named_template=False,
        non_prompt_shot_prefixes=(), gap_once=False,
        default_item={"enabled": True, "min_fill": 0.5},
    ),
    ScriptSpec(
        name="Lootbug", branch="main", description="清理 Lootbug",
        badge_colors=("#E3F7EC", "#1F9D63"),
        has_param_dialog=True, needs_root_named_template=False,
        non_prompt_shot_prefixes=("lootbug",), gap_once=False,
        default_item={"enabled": True, "drift_threshold": 150},
    ),
    ScriptSpec(
        name="Founder&Lootfrog", branch="main", description="网格点击",
        badge_colors=("#E1EEFF", "#2F6FDB"),
        has_param_dialog=False, needs_root_named_template=False,
        non_prompt_shot_prefixes=(), gap_once=False,
        default_item={"enabled": True},
    ),
    ScriptSpec(
        name="Bomb", branch="main", description="按队列投弹",
        badge_colors=("#FFE3E9", "#D6336C"),
        has_param_dialog=True, needs_root_named_template=False,
        non_prompt_shot_prefixes=(), gap_once=False,
        default_item={
            "enabled": True,
            "queue": ["Cherry Bomb", "Gem Bomb (G)", "Battery Bomb",
                      "D20 Bomb", "Founders Bomb"],
            "close_panel": True,
        },
    ),
    ScriptSpec(
        name="Obelisk", branch="gap", description="长按方尖碑",
        badge_colors=("#F3E8FF", "#7A52C7"),
        has_param_dialog=False, needs_root_named_template=False,
        non_prompt_shot_prefixes=(), gap_once=False,
        default_item={"enabled": False},
    ),
    ScriptSpec(
        name="Drone", branch="main", description="升级 / 买油 / 燃料",
        badge_colors=("#E0F4F7", "#1A8FA3"),
        has_param_dialog=True, needs_root_named_template=True,
        non_prompt_shot_prefixes=("drone_",), gap_once=False,
        default_item={"enabled": True, "upgrade": True, "buy_oil": True,
                      "refuel": True},
    ),
    ScriptSpec(
        name="Event", branch="gap", description="活动礼包拾取",
        badge_colors=("#FFF2DC", "#C77700"),
        has_param_dialog=True, needs_root_named_template=False,
        non_prompt_shot_prefixes=("eventgift",), gap_once=False,
        default_item={"enabled": True, "pick_mode": "resource_gift",
                      "gift_quiet_minutes": 90},
    ),
    ScriptSpec(
        name="Arcanist", branch="gap", description="奥术师资源切换",
        badge_colors=("#E8E4FF", "#5B54C9"),
        has_param_dialog=False, needs_root_named_template=False,
        non_prompt_shot_prefixes=("arcanist",), gap_once=True,
        default_item={"enabled": True},
    ),
    ScriptSpec(
        name="Codes", branch="gap", description="Wiki 兑换码",
        badge_colors=("#E6F7F1", "#147D64"),
        has_param_dialog=True, needs_root_named_template=False,
        non_prompt_shot_prefixes=("codes",), gap_once=False,
        default_item={"enabled": True, "interval_hours": 6},
    ),
)

# 非脚本归属的共用截图目录排除前缀
TOOL_SHOT_PREFIXES = ("relics",)
# 引擎/自愈现场图前缀（不走 Card 提示框右栏）
SYSTEM_SHOT_PREFIXES = ("engine_", "recovery_")

ITEM_NAMES = [spec.name for spec in SCRIPT_SPECS]
MAIN_ONLY_ITEMS = {spec.name for spec in SCRIPT_SPECS if spec.branch == "main"}
GAP_ONLY_ITEMS = {spec.name for spec in SCRIPT_SPECS if spec.branch == "gap"}
GAP_ONCE_ITEMS = {spec.name for spec in SCRIPT_SPECS if spec.gap_once}
NO_TEMPLATE_ITEMS = {spec.name for spec in SCRIPT_SPECS
                     if not spec.needs_root_named_template}
DESCRIPTIONS = {spec.name: spec.description for spec in SCRIPT_SPECS}
SCRIPT_BADGE_COLORS = {spec.name: spec.badge_colors for spec in SCRIPT_SPECS}
PARAM_SCRIPTS = tuple(spec.name for spec in SCRIPT_SPECS
                      if spec.has_param_dialog)
NON_PROMPT_SHOT_PREFIXES = tuple(
    prefix for spec in SCRIPT_SPECS for prefix in spec.non_prompt_shot_prefixes
) + TOOL_SHOT_PREFIXES + SYSTEM_SHOT_PREFIXES


def _check_prefix(prefix, owner, owners, issues):
    if not isinstance(prefix, str) or not prefix:
        issues.append("%s 的截图排除前缀不能为空" % owner)
        return
    if not _PREFIX_RE.fullmatch(prefix):
        issues.append("%s 的截图排除前缀 %r 只能是小写字母、数字或下划线"
                      % (owner, prefix))
    prev = owners.get(prefix)
    if prev is not None:
        issues.append("截图排除前缀 %s 重复登记在 %s 与 %s"
                      % (prefix, prev, owner))
    else:
        owners[prefix] = owner


def script_spec_issues(specs=None) -> list[str]:
    """检查注册表元数据一致性；返回问题列表（空列表表示通过）。"""
    specs = tuple(SCRIPT_SPECS if specs is None else specs)
    issues = []
    seen_names = set()
    prefix_owners = {}
    for spec in specs:
        if not isinstance(spec, ScriptSpec):
            issues.append("注册表项类型不是 ScriptSpec：%r" % (spec,))
            continue
        if not isinstance(spec.name, str) or not spec.name.strip():
            issues.append("脚本名不能为空")
        elif spec.name in seen_names:
            issues.append("脚本名重复：%s" % spec.name)
        else:
            seen_names.add(spec.name)
        if spec.branch not in _BRANCHES:
            issues.append("%s 的分支必须是 main 或 gap" % spec.name)
        if not isinstance(spec.description, str) or not spec.description.strip():
            issues.append("%s 缺少说明文案" % spec.name)
        colors = spec.badge_colors
        if (not isinstance(colors, tuple) or len(colors) != 2
                or not all(isinstance(c, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", c)
                           for c in colors)):
            issues.append("%s 的徽章配色必须是两个 #RRGGBB 颜色" % spec.name)
        for field in ("has_param_dialog", "needs_root_named_template", "gap_once"):
            if not isinstance(getattr(spec, field), bool):
                issues.append("%s 的 %s 必须是 bool" % (spec.name, field))
        if spec.gap_once and spec.branch != "gap":
            issues.append("%s 不是间隔脚本，不能标记 gap_once" % spec.name)
        if (not isinstance(spec.default_item, dict)
                or not isinstance(spec.default_item.get("enabled"), bool)):
            issues.append("%s 的 default_item 必须是含 bool enabled 的字典"
                          % spec.name)
        prefixes = spec.non_prompt_shot_prefixes
        if not isinstance(prefixes, tuple):
            issues.append("%s 的 non_prompt_shot_prefixes 必须是元组" % spec.name)
            continue
        for prefix in prefixes:
            _check_prefix(prefix, spec.name, prefix_owners, issues)
    for prefix in TOOL_SHOT_PREFIXES:
        _check_prefix(prefix, "工具", prefix_owners, issues)
    for prefix in SYSTEM_SHOT_PREFIXES:
        _check_prefix(prefix, "系统", prefix_owners, issues)
    return issues