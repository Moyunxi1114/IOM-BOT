# -*- coding: utf-8 -*-
"""工具页：小工具卡片（启用开关 + 达标分母设置），修改即时保存并同步引擎。"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from ...config import (
    RELICS_AVG_DEFAULT, RELICS_AVG_MAX, RELICS_AVG_MIN, TOOL_REBIRTH, TOOL_RELICS,
)
from ..theme import THEME
from ..widgets import Card, ToggleSwitch


class RelicsToolCard(Card):
    """relics刷新 小工具卡片：和脚本同款启用开关 + Your Average 分母设置。"""

    enabled_changed = Signal(bool)
    target_changed = Signal(int)

    def __init__(self, enabled: bool = False, target: int = RELICS_AVG_DEFAULT,
                 parent=None):
        super().__init__("relics刷新", parent, icon="\uE72C", shadow=True)
        self._enabled = bool(enabled)

        self._switch = ToggleSwitch(enabled, self)
        self._switch.toggled.connect(self._on_toggle)
        self.add_title_widget(self._switch)

        self._desc = QLabel(
            "打开 Relics 界面，重抽宝箱（200 钻石/次）并重新开启，"
            "直到 Divine 档的 Your Average 达到下面的标准。", self)
        self._desc.setObjectName("Faint")
        self._desc.setWordWrap(True)
        self.add(self._desc)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._lead = QLabel("Your Average ≥ 1/", self)
        row.addWidget(self._lead)
        self._target = QSpinBox(self)
        self._target.setRange(RELICS_AVG_MIN, RELICS_AVG_MAX)
        self._target.setSingleStep(500)
        self._target.setFixedWidth(110)
        self._target.setValue(int(target))
        self._target.valueChanged.connect(self._on_target)
        row.addWidget(self._target)
        self._tip = QLabel("只填分母 N：读到 1/N 且 N ≤ 这个数即达标", self)
        self._tip.setObjectName("Faint")
        row.addWidget(self._tip, 1)
        self.add_layout(row)

        self.set_enabled_visual(enabled)

    def _on_toggle(self, checked: bool):
        self.set_enabled_visual(checked)
        self.enabled_changed.emit(checked)

    def _on_target(self, value: int):
        self.target_changed.emit(int(value))

    def set_enabled(self, enabled: bool):
        """静默同步开关（不触发 enabled_changed），供引擎自动关闭/刷新配置用。"""
        self._switch.setChecked(bool(enabled))
        self.set_enabled_visual(bool(enabled))

    def set_target(self, value: int):
        """静默同步分母（不触发 target_changed）。"""
        self._target.blockSignals(True)
        self._target.setValue(int(value))
        self._target.blockSignals(False)

    def set_enabled_visual(self, enabled: bool):
        self._enabled = bool(enabled)
        self._desc.setStyleSheet(
            "color:%s;" % (THEME.text_dim if enabled else THEME.text_faint))
        self._lead.setStyleSheet(
            "font-weight:600; color:%s;" % (THEME.text if enabled else THEME.text_faint))
        self._tip.setStyleSheet(
            "color:%s;" % (THEME.text_dim if enabled else THEME.text_faint))
        self._switch.setToolTip("已启用" if enabled else "已关闭")


class RebirthToolCard(Card):
    """重生 小工具卡片：启用开关 + 循环内容说明（无额外参数）。"""

    enabled_changed = Signal(bool)

    def __init__(self, enabled: bool = False, parent=None):
        super().__init__("重生", parent, icon="\uE72C", shadow=True)
        self._enabled = bool(enabled)

        self._switch = ToggleSwitch(enabled, self)
        self._switch.toggled.connect(self._on_toggle)
        self.add_title_widget(self._switch)

        self._desc = QLabel(
            "挂机空档里循环刷 Dwarf (Upgrades 买镐子) 和 Rabbit (完成 Contract) 的宠物等级：\n"
            "无人机（熊/灵药/链式/虚空/米达斯） + 开楼层 Auto → 每 1 分钟 Buy All 两轮、"
            "进 Contracts → 主界面出现 World Quest 时重生。", self)
        self._desc.setObjectName("Faint")
        self._desc.setWordWrap(True)
        self.add(self._desc)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._lead = QLabel("间隔 1 分钟（固定）", self)
        row.addWidget(self._lead)
        self._tip = QLabel("启用后在挂机空档里自动运行；挂机暂停时一并暂停", self)
        self._tip.setObjectName("Faint")
        row.addWidget(self._tip, 1)
        self.add_layout(row)

        self.set_enabled_visual(enabled)

    def _on_toggle(self, checked: bool):
        self.set_enabled_visual(checked)
        self.enabled_changed.emit(checked)

    def set_enabled(self, enabled: bool):
        """静默同步开关（不触发 enabled_changed），供引擎自动关闭/刷新配置用。"""
        self._switch.setChecked(bool(enabled))
        self.set_enabled_visual(bool(enabled))

    def set_enabled_visual(self, enabled: bool):
        self._enabled = bool(enabled)
        self._desc.setStyleSheet(
            "color:%s;" % (THEME.text_dim if enabled else THEME.text_faint))
        self._lead.setStyleSheet(
            "font-weight:600; color:%s;" % (THEME.text if enabled else THEME.text_faint))
        self._tip.setStyleSheet(
            "color:%s;" % (THEME.text_dim if enabled else THEME.text_faint))
        self._switch.setToolTip("已启用" if enabled else "已关闭")


class ToolsPage(QWidget):
    """工具页：小工具集中在这里，开关/设置改动即发 config_changed 落盘并同步引擎。"""

    config_changed = Signal()

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._build_ui()
        self.refresh_from_config()
        self._relic_card.enabled_changed.connect(self._on_relic_enabled)
        self._relic_card.target_changed.connect(self._on_relic_target)
        self._rebirth_card.enabled_changed.connect(self._on_rebirth_enabled)

    def _build_ui(self):
        outer = QHBoxLayout(self)
        outer.setContentsMargins(22, 16, 22, 8)
        outer.setSpacing(0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.viewport().setAutoFillBackground(False)
        content_widget = QWidget(scroll)
        content = QVBoxLayout(content_widget)
        content.setContentsMargins(6, 4, 16, 12)
        content.setSpacing(10)

        title = QLabel("工具", content_widget)
        title.setObjectName("PageTitle")
        content.addWidget(title)
        subtitle = QLabel("启用后，在挂机执行间隔的空档里自动运行；挂机暂停时工具一并暂停",
                          content_widget)
        subtitle.setObjectName("PageSub")
        content.addWidget(subtitle)

        self._relic_card = RelicsToolCard(parent=content_widget)
        content.addWidget(self._relic_card)
        self._rebirth_card = RebirthToolCard(parent=content_widget)
        content.addWidget(self._rebirth_card)
        content.addStretch(1)

        scroll.setWidget(content_widget)
        outer.addWidget(scroll)
        self._content_widget = content_widget

    # ------------------------------------------------------------ 数据

    def refresh_from_config(self):
        tool = self.cfg.tools.relics_refresh
        self._relic_card.set_enabled(bool(tool.get("enabled", False)))
        self._relic_card.set_target(int(tool.get("average_denominator", RELICS_AVG_DEFAULT)))
        self._rebirth_card.set_enabled(bool(self.cfg.tools.rebirth.get("enabled", False)))

    def _on_relic_enabled(self, checked: bool):
        self.cfg.tools.relics_refresh["enabled"] = bool(checked)
        self.config_changed.emit()

    def _on_relic_target(self, value: int):
        self.cfg.tools.relics_refresh["average_denominator"] = int(value)
        self.config_changed.emit()

    def _on_rebirth_enabled(self, checked: bool):
        self.cfg.tools.rebirth["enabled"] = bool(checked)
        self.config_changed.emit()

    def set_tool_enabled(self, tool_id: str, enabled: bool):
        """控制器收到引擎 on_tool_off 后静默弹回开关（不重复触发保存）。"""
        if tool_id == TOOL_RELICS:
            self._relic_card.set_enabled(bool(enabled))
        elif tool_id == TOOL_REBIRTH:
            self._rebirth_card.set_enabled(bool(enabled))

    def on_shown(self):
        self.refresh_from_config()