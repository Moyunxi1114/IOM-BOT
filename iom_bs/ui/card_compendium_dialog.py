# -*- coding: utf-8 -*-
"""卡牌图鉴界面：工具页第三张卡 + 只读「查看图鉴」弹窗。

数据只读自 BASE_DIR/data/card_compendium.json；界面不提供修改入口。
弹窗非阻塞（WindowModal + show），可由控制通道 --ctl 打开并切换筛选。
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from .. import card_compendium as cc
from ..card_combine import category_layout
from ..config import CARD_COMPENDIUM_PATH, TOOL_CARD_COMPENDIUM
from .theme import THEME
from .widgets import Card, ToggleSwitch
from .widgets.param_dialog import _dialog_qss

TIER_STYLE = {
    "Standard": ("#E8F0FF", "#3E6FB0"),
    "Gilded": ("#FFF2DC", "#C77700"),
    "Polychrome": ("#EFE7FB", "#7A52C7"),
    "Infernal": ("#FFE3E9", "#D6336C"),
    "未拥有": ("#F0EDF1", "#9B95A2"),
}
TIER_BAR_COLOR = {"Gilded": "#E5A93B", "Polychrome": "#8C5BE0", "Infernal": "#E0506A"}

COL_NAME = 250
COL_TIER = 100
COL_PROG = 200
COL_STATUS = 92
COL_GAP = 12

CHIP_KEYS = ("全部", "未满级", "满级", "未拥有")
_CHIP_ALIASES = {
    "all": "全部", "全部": "全部",
    "not_maxed": "未满级", "active": "未满级", "未满级": "未满级",
    "maxed": "满级", "满级": "满级",
    "unowned": "未拥有", "未拥有": "未拥有",
}


def _pill_style(bg: str, fg: str, pad: str = "3px 10px") -> str:
    return ("QLabel { background:%s; color:%s; border-radius:9px; padding:%s;"
            " font-size:11px; font-weight:600; }" % (bg, fg, pad))


def normalize_chip(raw) -> str:
    key = str(raw or "").strip()
    if key.lower() in _CHIP_ALIASES:
        return _CHIP_ALIASES[key.lower()]
    return _CHIP_ALIASES.get(key, "")


def _fmt_time(iso_text, with_date=True):
    dt = cc.parse_iso(iso_text)
    if dt is None:
        return ""
    local = dt.astimezone()
    if with_date:
        return local.strftime("%m-%d %H:%M")
    return local.strftime("%H:%M")


def _fmt_duration(seconds):
    try:
        total = int(round(float(seconds or 0)))
    except (TypeError, ValueError):
        total = 0
    return "%02d:%02d" % (total // 60, total % 60)


def format_last_line(data):
    if not data:
        return "尚未实机核对　·　首次全量约 8~10 分钟　·　每晚 3:00 自动核对"
    parts = []
    info = data.get("last_live_check")
    if info:
        when = _fmt_time(info.get("started_at"))
        mode = "全量" if info.get("mode") == "full" else "增量"
        tail = "核对 %d 张" % int(info.get("checked") or 0)
        if int(info.get("skipped_maxed") or 0):
            tail += " · 跳过满级 %d 张" % int(info.get("skipped_maxed") or 0)
        tail += " · 用时 %s" % _fmt_duration(info.get("duration_sec"))
        if info.get("result") == "stopped":
            tail += " · 已中断"
        elif info.get("result") == "error":
            tail += " · 失败"
        parts.append("上次实机核对 %s（%s · %s）" % (when or "—", mode, tail))
    elif data.get("initialized"):
        parts.append("尚无实机核对记录")
    else:
        parts.append("尚未完成首次全量实机核对")
    sync = data.get("last_pickup_sync")
    if sync and sync.get("at"):
        val = sync.get("value") or ""
        parts.append("最近脚本同步 %s %s%s" % (
            _fmt_time(sync.get("at"), with_date=False),
            sync.get("name") or "", (" " + val) if val else ""))
    parts.append("每晚 3:00 自动核对")
    return "　·　".join(parts)


class ThinProgress(QWidget):
    """细圆角进度条（按 10 格展示 x/10）。"""

    def __init__(self, value: int, total: int = 10, color: str = "#F0639A", parent=None):
        super().__init__(parent)
        self._v = max(0, min(int(total), int(value)))
        self._t = max(1, int(total))
        self._color = QColor(color)
        self.setFixedSize(148, 8)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F3EEF1"))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 4, 4)
        if self._v > 0:
            w = max(float(self.height()), self.width() * self._v / self._t)
            p.setBrush(self._color)
            p.drawRoundedRect(QRectF(0, 0, w, self.height()), 4, 4)


class CardCompendiumToolCard(Card):
    """工具页第三张卡：卡牌图鉴（摘要 + 立即实机核对 / 停止核对 / 查看图鉴）。"""

    enabled_changed = Signal(bool)
    check_requested = Signal()
    stop_requested = Signal()
    view_requested = Signal()

    def __init__(self, enabled: bool = True, parent=None):
        super().__init__("卡牌图鉴", parent, icon="\uE72C", shadow=True)
        self._enabled = bool(enabled)
        self._running = False
        self._ratio = 0.0
        self._data = None
        self._error = ""

        self._chip = QLabel("待首次核对", self)
        self._chip.setStyleSheet(_pill_style("#F0EDF1", "#8B8592", "2px 9px"))
        self.add_title_widget(self._chip)
        self._switch = ToggleSwitch(enabled, self)
        self._switch.toggled.connect(self._on_toggle)
        self.add_title_widget(self._switch)

        self._desc = QLabel(
            "只读图鉴 data\\card_compendium.json（给 AI 参考）：Card 脚本每次拾取卡牌同步更新进度；"
            "每晚 3:00 自动实机核对（24 小时内核对过则跳过）。", self)
        self._desc.setObjectName("Faint")
        self._desc.setWordWrap(True)
        self._desc.setStyleSheet("color:%s;" % THEME.text_dim)
        self.add(self._desc)

        self._scope = QLabel(
            "实机核对会暂停挂机、打开 Cards（不开隐藏）逐张点开卡片记进度：跳过满级，"
            "上次未满级与未拥有逐张复核；与记录不一致时以实机为准更新并留痕。", self)
        self._scope.setObjectName("Faint")
        self._scope.setWordWrap(True)
        self._scope.setStyleSheet("color:%s;" % THEME.text_dim)
        self.add(self._scope)

        self._stats = QLabel("总 —　·　等待首次实机核对", self)
        self._stats.setTextFormat(Qt.TextFormat.RichText)
        self._stats.setStyleSheet("font-size:13px;")
        self.add(self._stats)

        self._last = QLabel(format_last_line(None), self)
        self._last.setObjectName("Faint")
        self._last.setWordWrap(True)
        self._last.setStyleSheet("color:%s; font-size:11px;" % THEME.text_faint)
        self.add(self._last)

        # 核对中进度行（默认隐藏）
        self._prog_wrap = QWidget(self)
        pv = QVBoxLayout(self._prog_wrap)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(5)
        self._prog_text = QLabel("正在核对 0 / 0", self._prog_wrap)
        self._prog_text.setStyleSheet(
            "color:%s; font-size:12px; font-weight:600;" % THEME.warn)
        pv.addWidget(self._prog_text)
        self._prog_bar = QFrame(self._prog_wrap)
        self._prog_bar.setFixedHeight(8)
        self._prog_bar.setStyleSheet(
            "QFrame { background:#F3EEF1; border:none; border-radius:4px; }")
        self._prog_fill = QFrame(self._prog_bar)
        self._prog_fill.setStyleSheet(
            "QFrame { background:%s; border:none; border-radius:4px; }" % THEME.primary)
        pv.addWidget(self._prog_bar)
        self._prog_wrap.setVisible(False)
        self.add(self._prog_wrap)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._btn_run = QPushButton("立即实机核对", self)
        self._btn_run.setObjectName("SoftBtn")
        self._btn_run.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_run.clicked.connect(self.check_requested.emit)
        row.addWidget(self._btn_run)
        self._btn_stop = QPushButton("停止核对", self)
        self._btn_stop.setObjectName("DangerBtn")
        self._btn_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_stop.setStyleSheet("padding: 7px 16px;")
        self._btn_stop.clicked.connect(self.stop_requested.emit)
        self._btn_stop.setVisible(False)
        row.addWidget(self._btn_stop)
        self._btn_view = QPushButton("查看图鉴", self)
        self._btn_view.setObjectName("GhostBtn")
        self._btn_view.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_view.setStyleSheet("padding: 7px 16px;")
        self._btn_view.clicked.connect(self.view_requested.emit)
        row.addWidget(self._btn_view)
        row.addStretch(1)
        self._hint = QLabel("首次全量约 15 分钟 · 会暂停挂机", self)
        self._hint.setObjectName("Faint")
        self._hint.setStyleSheet("color:%s; font-size:11px;" % THEME.text_faint)
        row.addWidget(self._hint)
        self.add_layout(row)

        self._sync_enabled_visual()
        self.set_data(None, "")

    # ---- 开关 / 数据 / 状态

    def _on_toggle(self, checked: bool):
        self._enabled = bool(checked)
        self._sync_enabled_visual()
        self.enabled_changed.emit(bool(checked))

    def set_enabled(self, enabled: bool):
        """静默同步开关（不触发 enabled_changed）。"""
        self._enabled = bool(enabled)
        self._switch.blockSignals(True)
        self._switch.setChecked(self._enabled)
        self._switch.blockSignals(False)
        self._sync_enabled_visual()

    def _sync_enabled_visual(self):
        self._desc.setStyleSheet("color:%s;" % (
            THEME.text_dim if self._enabled else THEME.text_faint))
        self._scope.setStyleSheet("color:%s;" % (
            THEME.text_dim if self._enabled else THEME.text_faint))
        self._switch.setToolTip("自动核对已启用" if self._enabled else "自动核对已关闭")

    def set_data(self, data, error=""):
        self._data = data
        self._error = str(error or "")
        if self._running:
            return
        self._apply_idle_data()

    def _apply_idle_data(self):
        self._prog_wrap.setVisible(False)
        self._btn_run.setVisible(True)
        self._btn_stop.setVisible(False)
        self._hint.setText("首次全量约 15 分钟 · 会暂停挂机")
        self._hint.setStyleSheet("color:%s; font-size:11px;" % THEME.text_faint)
        if self._error:
            self._chip.setText("数据异常")
            self._chip.setStyleSheet(_pill_style(THEME.warn_soft, THEME.warn, "2px 9px"))
            self._stats.setText("图鉴文件解析失败　·　点「立即实机核对」会先备份旧文件再全量重建")
            self._last.setText("数据路径：%s" % CARD_COMPENDIUM_PATH)
            return
        if not self._data:
            self._chip.setText("待首次核对")
            self._chip.setStyleSheet(_pill_style("#F0EDF1", "#8B8592", "2px 9px"))
            self._stats.setText("总 <b>419</b>　·　等待首次实机核对")
            self._last.setText(format_last_line(None))
            return
        summary = cc.compute_summary(self._data)
        self._stats.setText(
            "总 <b>%d</b>　·　已拥有 <b>%d</b>　·　"
            "<span style='color:#C77700'>未满级 <b>%d</b></span>　·　"
            "<span style='color:#1F9D63'>满级 <b>%d</b></span>　·　"
            "<span style='color:#8B8592'>未拥有 <b>%d</b></span>"
            % (summary["total"], summary["owned"], summary["active"],
               summary["maxed"], summary["unowned"]))
        info = self._data.get("last_live_check") or {}
        if not self._data.get("initialized"):
            self._chip.setText("待首次核对")
            self._chip.setStyleSheet(_pill_style("#F0EDF1", "#8B8592", "2px 9px"))
        elif info.get("result") in ("error", "stopped"):
            self._chip.setText("核对中断")
            self._chip.setStyleSheet(_pill_style(THEME.warn_soft, THEME.warn, "2px 9px"))
        else:
            self._chip.setText("已是最新")
            self._chip.setStyleSheet(_pill_style(THEME.ok_soft, THEME.ok, "2px 9px"))
        self._last.setText(format_last_line(self._data))

    def update_running(self, snap):
        """按引擎快照刷新核对中状态；返回是否处于核对中。"""
        running = bool(getattr(snap, "tool_running", False)
                       and getattr(snap, "tool_name", "") == TOOL_CARD_COMPENDIUM)
        if running:
            idx = max(0, int(getattr(snap, "tool_index", 0) or 0))
            total = max(0, int(getattr(snap, "tool_total", 0) or 0))
            label = str(getattr(snap, "tool_label", "") or "")
            self._running = True
            self._chip.setText(("核对中 %d / %d" % (idx, total)) if total else "核对中")
            self._chip.setStyleSheet(_pill_style(THEME.warn_soft, THEME.warn, "2px 9px"))
            self._prog_wrap.setVisible(True)
            self._prog_text.setText(
                "正在核对 %d / %d%s" % (idx, total, (" · " + label) if label else ""))
            self._ratio = (min(1.0, max(0.0, idx / float(total))) if total > 0 else 0.0)
            self._btn_run.setVisible(False)
            self._btn_stop.setVisible(True)
            self._hint.setText("核对期间暂停挂机 · 完成后自动恢复")
            self._hint.setStyleSheet(
                "color:%s; font-size:11px; font-weight:600;" % THEME.warn)
            self._sync_progress()
            return True
        if self._running:
            self._running = False
            self._ratio = 0.0
            self._apply_idle_data()
        return False

    def _sync_progress(self):
        if not hasattr(self, "_prog_bar"):
            return
        width = max(0, self._prog_bar.width() - 2)
        if width <= 0:
            return
        w = int(width * self._ratio)
        if self._ratio > 0:
            w = max(6, w)
        self._prog_fill.setGeometry(1, 1, w, max(4, self._prog_bar.height() - 2))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_progress()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_progress()


# ---------------------------------------------------------------- 弹窗


def _status_of(card: dict) -> str:
    return cc.display_status(card)


def _row_source_text(card: dict) -> str:
    if card.get("note") == cc.NOTE_LOCKED_MISC:
        return cc.NOTE_LOCKED_MISC
    if card.get("source") == cc.SOURCE_PICKUP and card.get("last_pickup_at"):
        return "%s 脚本拾取" % _fmt_time(card.get("last_pickup_at"), with_date=False)
    if card.get("last_live_check_at"):
        return "%s 实机核对" % _fmt_time(card.get("last_live_check_at"))
    return "—"


class CardCompendiumDialog(QDialog):
    """查看图鉴：只读浏览汇总、筛选和每张卡的品阶/进度/状态。"""

    def __init__(self, parent=None, data=None, error="",
                 initial_chip: str = "未满级",
                 initial_category: str = "全部分类", initial_search: str = ""):
        super().__init__(parent)
        self.setWindowTitle("卡牌图鉴")
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setStyleSheet(_dialog_qss())
        self.resize(1000, 820)
        self._chip = normalize_chip(initial_chip) or "未满级"
        self._category = initial_category or "全部分类"
        self._search_text = (initial_search or "").strip().lower()
        self._chip_btns: dict[str, QPushButton] = {}
        self._data = data
        self._error = str(error or "")

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        # ---- 头部
        head = QHBoxLayout()
        head.setSpacing(12)
        badge = QLabel("图", self)
        badge.setFixedSize(38, 38)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(
            "QLabel { background:%s; color:%s; border-radius:10px; font-size:16px;"
            " font-weight:700; }" % (THEME.primary_soft, THEME.primary_pressed))
        head.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        tcol = QVBoxLayout()
        tcol.setSpacing(2)
        t = QLabel("卡牌图鉴", self)
        t.setObjectName("DialogTitle")
        tcol.addWidget(t)
        s = QLabel("只读数据源 data\\card_compendium.json · 由实机核对与 Card 脚本拾取写入，界面不可修改", self)
        s.setObjectName("DialogSub")
        tcol.addWidget(s)
        head.addLayout(tcol, 1)
        tag = QLabel("只读", self)
        tag.setObjectName("DialogTag")
        head.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(head)

        # ---- 汇总卡
        sum_card = Card("", self, shadow=True)
        stat_row = QHBoxLayout()
        stat_row.setSpacing(0)
        specs = [
            ("总卡牌", "total", THEME.text),
            ("已拥有", "owned", THEME.text),
            ("未满级", "active", "#C77700"),
            ("满级", "maxed", "#1F9D63"),
            ("未拥有", "unowned", THEME.text_dim),
        ]
        self._stat_labels: dict[str, QLabel] = {}
        for i, (cap, key, color) in enumerate(specs):
            if i:
                sep = QFrame(self)
                sep.setFixedSize(1, 30)
                sep.setStyleSheet("background:%s; border:none;" % THEME.divider)
                stat_row.addWidget(sep, 0, Qt.AlignmentFlag.AlignVCenter)
                stat_row.addSpacing(22)
            blk = QVBoxLayout()
            blk.setSpacing(0)
            n = QLabel("—", self)
            n.setStyleSheet("color:%s; font-size:22px; font-weight:700;" % color)
            blk.addWidget(n)
            c = QLabel(cap, self)
            c.setStyleSheet("color:%s; font-size:11px;" % THEME.text_dim)
            blk.addWidget(c)
            stat_row.addLayout(blk)
            self._stat_labels[key] = n
            if i < len(specs) - 1:
                stat_row.addSpacing(22)
        stat_row.addStretch(1)
        sum_card.add_layout(stat_row)
        self._last = QLabel("", self)
        self._last.setStyleSheet("color:%s; font-size:11px;" % THEME.text_faint)
        sum_card.add(self._last)
        root.addWidget(sum_card)

        # ---- 筛选条
        bar = QHBoxLayout()
        bar.setSpacing(8)
        for key in CHIP_KEYS:
            btn = QPushButton(key, self)
            btn.setObjectName("ChipBtn")
            btn.setCheckable(True)
            btn.setChecked(key == self._chip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self._set_chip(k))
            self._chip_btns[key] = btn
            bar.addWidget(btn)
        bar.addStretch(1)
        self._combo = QComboBox(self)
        self._combo.setFixedWidth(150)
        self._combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self._combo.addItem("全部分类")
        for block in category_layout():
            self._combo.addItem(block["name"])
        self._combo.currentTextChanged.connect(self._set_category)
        bar.addWidget(self._combo)
        self._search = QLineEdit(self)
        self._search.setPlaceholderText("搜索卡名")
        self._search.setFixedWidth(170)
        self._search.setText(initial_search or "")
        self._search.textChanged.connect(self._set_search)
        bar.addWidget(self._search)
        root.addLayout(bar)

        # ---- 列表卡
        list_card = Card("", self, shadow=True)
        scroll = QScrollArea(list_card)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.viewport().setStyleSheet("background: transparent;")
        self._list_host = QWidget()
        self._list_host.setStyleSheet("background: transparent;")
        self._list_v = QVBoxLayout(self._list_host)
        self._list_v.setContentsMargins(2, 0, 10, 4)
        self._list_v.setSpacing(0)
        scroll.setWidget(self._list_host)
        list_card.add(scroll, 1)
        root.addWidget(list_card, 1)

        # ---- 底部
        foot = QHBoxLayout()
        foot.setSpacing(12)
        note = QLabel(
            "说明：Standard = 普通未镀金（未满级）；满级 = 最高档（Infernal 或 Polychrome 封顶）无进度；10/10 标「可合成 / 可升阶」；"
            "未拥有 = 灰卡不可点击，或 Misc 未解锁（不占位、无灰卡）。", self)
        note.setObjectName("DialogSub")
        foot.addWidget(note, 1)
        close_btn = QPushButton("关闭", self)
        close_btn.setObjectName("GhostBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet("padding: 7px 22px;")
        close_btn.clicked.connect(self.close)
        foot.addWidget(close_btn)
        root.addLayout(foot)

        self._apply_data()
        self._apply_initial_filter()

    # ---- 外部数据 / 控制通道筛选

    def set_data(self, data, error=""):
        self._data = data
        self._error = str(error or "")
        self._apply_data()
        self._rebuild()

    def set_view(self, chip=None, category=None, query=None):
        """控制通道/外部切换筛选；返回实际生效的 (chip, category, query)。"""
        if chip is not None:
            norm = normalize_chip(chip)
            if not norm:
                raise ValueError("未知状态筛选：%r（可选 all/not_maxed/maxed/unowned）" % chip)
            self._chip = norm
            for k, b in self._chip_btns.items():
                b.setChecked(k == norm)
        if category is not None:
            idx = self._combo.findText(str(category))
            if idx < 0:
                raise ValueError("未知分类：%r" % category)
            self._combo.blockSignals(True)
            self._combo.setCurrentIndex(idx)
            self._combo.blockSignals(False)
            self._category = str(category)
        if query is not None:
            self._search.blockSignals(True)
            self._search.setText(str(query))
            self._search.blockSignals(False)
            self._search_text = str(query).strip().lower()
        self._rebuild()
        return self.view_state()

    def view_state(self):
        return {"status": self._chip, "category": self._category,
                "query": self._search.text() if hasattr(self, "_search") else ""}

    def _apply_initial_filter(self):
        idx = self._combo.findText(self._category)
        if idx >= 0:
            self._combo.blockSignals(True)
            self._combo.setCurrentIndex(idx)
            self._combo.blockSignals(False)
        else:
            self._category = "全部分类"
            self._combo.setCurrentIndex(0)

    def _apply_data(self):
        data = self._data
        self._last.setText(format_last_line(data) if data else (
            "卡牌图鉴文件解析失败：%s" % self._error if self._error
            else "尚无图鉴数据，请先在工具页点「立即实机核对」"))
        if not data:
            for lbl in self._stat_labels.values():
                lbl.setText("—")
            self._stat_labels["total"].setText("419")
            for key, btn in self._chip_btns.items():
                if key == "全部":
                    btn.setText("全部 419")
                else:
                    btn.setText("%s 0" % key)
            return
        summary = cc.compute_summary(data)
        for key, lbl in self._stat_labels.items():
            lbl.setText(str(summary[key]))
        texts = {"全部": "全部 %d" % summary["total"],
                 "未满级": "未满级 %d" % summary["active"],
                 "满级": "满级 %d" % summary["maxed"],
                 "未拥有": "未拥有 %d" % summary["unowned"]}
        for key, btn in self._chip_btns.items():
            btn.setText(texts[key])

    def _rows_by_category(self):
        data = self._data or {}
        groups = {}
        for card in data.get("cards") or []:
            groups.setdefault(card.get("category") or "", []).append(card)
        out = []
        for block in category_layout():
            cname = block["name"]
            rows = groups.get(cname) or []
            if rows:
                out.append((cname, len(rows), rows))
        for cname, rows in groups.items():
            if cname not in [b["name"] for b in category_layout()]:
                out.append((cname, len(rows), rows))
        return out

    # ---- 状态切换
    def _set_chip(self, key: str):
        self._chip = key
        for k, b in self._chip_btns.items():
            b.setChecked(k == key)
        self._rebuild()

    def _set_category(self, text: str):
        self._category = text
        self._rebuild()

    def _set_search(self, text: str):
        self._search_text = text.strip().lower()
        self._rebuild()

    # ---- 列表渲染
    def _clear_list(self):
        while self._list_v.count():
            item = self._list_v.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
            lay = item.layout()
            if lay is not None:
                self._clear_layout(lay)

    @staticmethod
    def _clear_layout(lay):
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
            sub = it.layout()
            if sub is not None:
                CardCompendiumDialog._clear_layout(sub)

    def _rebuild(self):
        self._clear_list()
        if not self._data:
            empty = QLabel(
                ("卡牌图鉴文件解析失败，请到工具页点「立即实机核对」重建"
                 if self._error else "尚无图鉴数据，请先在工具页点「立即实机核对」"),
                self._list_host)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(True)
            empty.setStyleSheet("color:%s; font-size:13px; padding:36px 0;" % THEME.text_faint)
            self._list_v.addWidget(empty)
            self._list_v.addStretch(1)
            return

        # 列表表头
        head_row = QWidget(self._list_host)
        hl = QHBoxLayout(head_row)
        hl.setContentsMargins(4, 0, 4, 6)
        hl.setSpacing(COL_GAP)
        for text, width, align, stretch in [
            ("卡名", COL_NAME, Qt.AlignmentFlag.AlignLeft, 0),
            ("品阶", COL_TIER, Qt.AlignmentFlag.AlignCenter, 0),
            ("进度", COL_PROG, Qt.AlignmentFlag.AlignLeft, 0),
            ("状态", COL_STATUS, Qt.AlignmentFlag.AlignCenter, 0),
            ("最近更新", 0, Qt.AlignmentFlag.AlignRight, 1),
        ]:
            lbl = QLabel(text, head_row)
            lbl.setStyleSheet("color:%s; font-size:11px;" % THEME.text_faint)
            if width:
                lbl.setFixedWidth(width)
                lbl.setAlignment(align | Qt.AlignmentFlag.AlignVCenter)
                hl.addWidget(lbl, stretch)
            else:
                lbl.setAlignment(align | Qt.AlignmentFlag.AlignVCenter)
                hl.addWidget(lbl, stretch)
        self._list_v.addWidget(head_row)

        shown_groups = 0
        for cat, total, rows in self._rows_by_category():
            if self._category != "全部分类" and cat != self._category:
                continue
            matched = []
            for card in rows:
                if not cc.match_filter(card, self._chip):
                    continue
                name = card.get("name") or ""
                if self._search_text and self._search_text not in name.lower():
                    continue
                matched.append(card)
            if not matched:
                continue
            shown_groups += 1
            self._list_v.addWidget(self._group_header(cat, total, len(matched), rows))
            for card in matched:
                self._list_v.addWidget(self._card_row(card))

        if shown_groups == 0:
            empty = QLabel("没有符合条件的卡牌", self._list_host)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("color:%s; font-size:13px; padding:36px 0;" % THEME.text_faint)
            self._list_v.addWidget(empty)
        self._list_v.addStretch(1)

    def _group_header(self, cat: str, total: int, shown: int, _rows) -> QWidget:
        w = QWidget(self._list_host)
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 6, 0, 2)
        v.setSpacing(4)
        h = QHBoxLayout()
        h.setContentsMargins(4, 0, 4, 0)
        h.setSpacing(6)
        dot = QFrame(w)
        dot.setFixedSize(4, 14)
        dot.setStyleSheet("background:%s; border:none; border-radius:2px;" % THEME.primary)
        h.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
        name = QLabel(cat, w)
        name.setStyleSheet("font-size:14px; font-weight:700; color:%s;" % THEME.text)
        h.addWidget(name)
        cnt = QLabel("%d 张" % total, w)
        cnt.setStyleSheet("font-size:11px; color:%s;" % THEME.text_dim)
        h.addWidget(cnt)
        h.addStretch(1)
        v.addLayout(h)
        line = QFrame(w)
        line.setFixedHeight(1)
        line.setStyleSheet("background:%s; border:none;" % THEME.divider)
        v.addWidget(line)
        return w

    def _card_row(self, card: dict) -> QWidget:
        name = card.get("name") or ""
        tier = card.get("tier")
        progress = card.get("progress")
        status = _status_of(card)
        owned = card.get("status") != cc.STATUS_UNOWNED
        w = QWidget(self._list_host)
        w.setFixedHeight(34)
        h = QHBoxLayout(w)
        h.setContentsMargins(4, 0, 4, 0)
        h.setSpacing(COL_GAP)

        nl = QLabel(name, w)
        nl.setFixedWidth(COL_NAME)
        nl.setStyleSheet("font-size:13px; font-weight:%s; color:%s;" % (
            600 if owned else 400, THEME.text if owned else THEME.text_dim))
        h.addWidget(nl)

        tier_key = tier if tier in TIER_STYLE else "未拥有"
        tbg, tfg = TIER_STYLE[tier_key]
        tbox = QWidget(w)
        tbox.setFixedWidth(COL_TIER)
        tl = QHBoxLayout(tbox)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(0)
        tpill = QLabel(tier or "未拥有", tbox)
        tpill.setStyleSheet(_pill_style(tbg, tfg, "3px 9px"))
        tl.addWidget(tpill, 0, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(tbox)

        if tier is None or progress is None:
            pl = QLabel("—", w)
            pl.setFixedWidth(COL_PROG)
            pl.setStyleSheet("color:%s; font-size:12px;" % THEME.text_faint)
            h.addWidget(pl)
        else:
            pw = QWidget(w)
            pw.setFixedWidth(COL_PROG)
            ph = QHBoxLayout(pw)
            ph.setContentsMargins(0, 0, 0, 0)
            ph.setSpacing(8)
            ph.addWidget(ThinProgress(progress, 10,
                                      TIER_BAR_COLOR.get(tier, "#E5A93B"), pw))
            pv = QLabel("%d/10" % int(progress), pw)
            pv.setFixedWidth(44)
            pv.setStyleSheet("font-size:12px; font-weight:600; color:%s;" % (
                "#D8467E" if status in ("可合成", "可升阶") else THEME.text_dim))
            ph.addWidget(pv)
            ph.addStretch(1)
            h.addWidget(pw)

        sbox = QWidget(w)
        sbox.setFixedWidth(COL_STATUS)
        sl = QHBoxLayout(sbox)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        sval = QLabel(status, sbox)
        if status in ("可合成", "可升阶"):
            sval.setStyleSheet(_pill_style(THEME.primary_soft, THEME.primary_pressed, "3px 9px"))
        elif status == "满级":
            sval.setStyleSheet(_pill_style(THEME.ok_soft, THEME.ok, "3px 9px"))
        elif status == "未满级":
            sval.setStyleSheet("color:#C77700; font-size:12px; font-weight:600;")
        elif status == "待核对":
            sval.setStyleSheet("color:%s; font-size:12px;" % THEME.warn)
        else:
            sval.setStyleSheet("color:%s; font-size:12px;" % THEME.text_faint)
        sl.addWidget(sval, 0, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(sbox)

        srcl = QLabel(_row_source_text(card), w)
        srcl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        srcl.setStyleSheet("color:%s; font-size:11px;" % THEME.text_faint)
        h.addWidget(srcl, 1)
        return w
