# -*- coding: utf-8 -*-
"""设置页：开机自启动、启动后自动开始挂机、ADB 与节奏、识别截图。

点「保存设置」把表单写回 cfg 并发出 config_changed（控制器负责落盘 + 同步引擎）；
开机自启动单独发 autostart_changed，由控制器写 HKCU Run 项。
"""

from __future__ import annotations

import os
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QSpinBox, QVBoxLayout, QWidget,
)

from ...app import autostart_enabled
from ..theme import THEME
from ..widgets import Card, ToggleSwitch


class SettingsPage(QWidget):
    """设置页。"""

    config_changed = Signal()
    autostart_changed = Signal(bool)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._build_ui()
        self.refresh_from_config()
        self._autostart.setChecked(autostart_enabled())

    # ------------------------------------------------------------ 构建

    def _section(self, content: QVBoxLayout, title: str, icon: str = "") -> Card:
        card = Card(title, self, icon=icon, shadow=True)
        content.addWidget(card)
        return card

    def _toggle_row(self, card: Card, title: str, desc: str, switch: ToggleSwitch):
        row = QHBoxLayout()
        row.setSpacing(12)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        name = QLabel(title, self)
        name.setStyleSheet("font-weight:600;")
        text_col.addWidget(name)
        sub = QLabel(desc, self)
        sub.setObjectName("Faint")
        sub.setWordWrap(True)
        text_col.addWidget(sub)
        row.addLayout(text_col, 1)
        row.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter)
        card.add_layout(row)

    def _edit_row(self, card: Card, title: str, desc: str, widget: QWidget):
        row = QHBoxLayout()
        row.setSpacing(12)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        name = QLabel(title, self)
        name.setStyleSheet("font-weight:600;")
        text_col.addWidget(name)
        if desc:
            sub = QLabel(desc, self)
            sub.setObjectName("Faint")
            sub.setWordWrap(True)
            text_col.addWidget(sub)
        row.addLayout(text_col, 1)
        row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        card.add_layout(row)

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

        title = QLabel("设置", content_widget)
        title.setObjectName("PageTitle")
        content.addWidget(title)
        subtitle = QLabel("启动方式、ADB 与操作节奏、识别截图保留策略", content_widget)
        subtitle.setObjectName("PageSub")
        content.addWidget(subtitle)

        # ---- 启动
        card = self._section(content, "启动", "\uE768")
        self._autostart = ToggleSwitch(False, self)
        self._toggle_row(card, "开机自启动",
                         "写入当前用户启动项 IOM-BOT（不覆盖旧版助手）；下次登录系统后自动打开本程序。",
                         self._autostart)
        self._auto_start = ToggleSwitch(False, self)
        self._toggle_row(card, "启动后自动开始挂机",
                         "打开满 3 秒后自动点开始；模拟器没开时会顺手拉起。",
                         self._auto_start)

        # ---- ADB 与节奏
        card = self._section(content, "ADB 与节奏", "\uE713")
        adb_box = QWidget(self)
        adb_row = QHBoxLayout(adb_box)
        adb_row.setContentsMargins(0, 0, 0, 0)
        adb_row.setSpacing(6)
        self._adb_path = QLineEdit(adb_box)
        self._adb_path.setMinimumWidth(280)
        self._adb_path.setPlaceholderText(r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe")
        browse = QPushButton("浏览", adb_box)
        browse.setObjectName("ToolBtn")
        browse.setCursor(Qt.CursorShape.PointingHandCursor)
        browse.clicked.connect(self._browse_adb)
        adb_row.addWidget(self._adb_path, 1)
        adb_row.addWidget(browse)
        self._edit_row(card, "ADB 路径", "BlueStacks 自带的 HD-Adb.exe", adb_box)

        self._serial = QLineEdit(self)
        self._serial.setMinimumWidth(200)
        self._serial.setPlaceholderText("127.0.0.1:5555")
        self._edit_row(card, "ADB 序列号", "模拟器 adb 地址（默认 127.0.0.1:5555）", self._serial)

        self._interval = QSpinBox(self)
        self._interval.setRange(100, 3000)
        self._interval.setSingleStep(50)
        self._interval.setSuffix(" ms")
        self._edit_row(card, "操作间隔", "脚本步骤之间的停顿，太大拖慢挂机，太小容易点空。", self._interval)

        self._item_timeout = QSpinBox(self)
        self._item_timeout.setRange(5, 600)
        self._item_timeout.setSuffix(" 秒")
        self._edit_row(card, "单脚本超时", "单个脚本一次执行的最长等待时间。", self._item_timeout)

        self._run_once_timeout = QSpinBox(self)
        self._run_once_timeout.setRange(10, 900)
        self._run_once_timeout.setSuffix(" 秒")
        self._edit_row(card, "单次运行超时", "单次运行（一次脚本动作）的超时兜底。", self._run_once_timeout)

        # ---- 识别截图
        card = self._section(content, "识别截图", "\uE91B")
        self._card_shot = ToggleSwitch(True, self)
        self._toggle_row(card, "保存识别截图",
                         "每次卡牌 OCR 的同一帧原样存到 logs\\card-shots（按日期分子目录），方便回来核对识别问题。",
                         self._card_shot)
        self._keep_days = QSpinBox(self)
        self._keep_days.setRange(1, 90)
        self._keep_days.setSuffix(" 天")
        self._edit_row(card, "截图保留天数", "超过天数的识别截图自动清理。", self._keep_days)

        # ---- 保存
        foot = QHBoxLayout()
        foot.setSpacing(10)
        self._save_btn = QPushButton("保存设置", content_widget)
        self._save_btn.setObjectName("PrimaryBtn")
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.clicked.connect(self._on_save)
        foot.addWidget(self._save_btn)
        self._msg = QLabel("修改后点保存：写入 config.json 并同步到正在运行的引擎。", content_widget)
        self._msg.setObjectName("Faint")
        self._msg.setWordWrap(True)
        foot.addWidget(self._msg, 1)
        content.addLayout(foot)
        content.addStretch(1)

        scroll.setWidget(content_widget)
        outer.addWidget(scroll)
        self._content_widget = content_widget

    # ------------------------------------------------------------ 数据

    def refresh_from_config(self):
        engine = self.cfg.engine
        self._adb_path.setText(str(engine.adb_path or ""))
        self._adb_path.setCursorPosition(0)
        self._serial.setText(str(engine.adb_serial or ""))
        self._interval.setValue(int(engine.interval_ms))
        self._item_timeout.setValue(int(engine.item_timeout))
        self._run_once_timeout.setValue(int(engine.run_once_timeout))
        self._card_shot.setChecked(bool(engine.card_shot))
        self._keep_days.setValue(int(engine.card_shot_keep_days))
        self._auto_start.setChecked(bool(self.cfg.auto_start))

    def _browse_adb(self):
        start_dir = os.path.dirname(self._adb_path.text().strip()) or ""
        if not os.path.isdir(start_dir):
            start_dir = ""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 HD-Adb.exe", start_dir, "可执行文件 (*.exe);;所有文件 (*)")
        if path:
            self._adb_path.setText(path)

    def _on_save(self):
        cfg = self.cfg
        cfg.engine.adb_path = self._adb_path.text().strip()
        cfg.engine.adb_serial = self._serial.text().strip()
        cfg.engine.interval_ms = int(self._interval.value())
        cfg.engine.item_timeout = int(self._item_timeout.value())
        cfg.engine.run_once_timeout = int(self._run_once_timeout.value())
        cfg.engine.card_shot = bool(self._card_shot.isChecked())
        cfg.engine.card_shot_keep_days = int(self._keep_days.value())
        cfg.auto_start = bool(self._auto_start.isChecked())
        want_autostart = bool(self._autostart.isChecked())
        if want_autostart != autostart_enabled():
            self.autostart_changed.emit(want_autostart)
        self._msg.setText("正在保存…")
        self.config_changed.emit()

    def notify_saved(self, ok: bool, message: str = ""):
        """控制器落盘后回报结果。"""
        stamp = time.strftime("%H:%M:%S")
        if ok:
            self._msg.setText("已保存 %s · 已写入 config.json%s"
                              % (stamp, message))
            self._msg.setStyleSheet("color:%s; font-size:11px;" % THEME.ok)
        else:
            self._msg.setText("保存失败：%s" % (message or "未知错误"))
            self._msg.setStyleSheet("color:%s; font-size:11px;" % THEME.error)

    def on_shown(self):
        self._autostart.setChecked(autostart_enabled())