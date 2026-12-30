# -*- coding: utf-8 -*-
"""参数窗：统一卡片化基座 CardDialog + 执行间隔 / 各脚本参数窗。"""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFrame, QHBoxLayout,
    QLabel, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from ...config import (
    BOMB_NAMES, EVENT_MODE_LABELS,
    STARGAZE_THRESHOLD_DEFAULT_UNIT, STARGAZE_THRESHOLD_DEFAULT_VALUE,
)
from ...game_json import GAME_NUMBER_UNIT_EXPONENTS
from ...param_schema import (
    BOMB_QUEUE_MAX, INTERVAL_MAX_MINUTES, INTERVAL_MAX_SECONDS,
    INTERVAL_MIN_SECONDS, PARAM_SPECS,
)
from ...script_registry import SCRIPT_BADGE_COLORS
from ..theme import THEME
from . import Card

# ⚙ 参数窗归属由 script_registry.ScriptSpec.has_param_dialog 派生（Store 的 min_fill 只在 config.json 里改）
# 字段范围 / 枚举统一从 param_schema.PARAM_SPECS 读取，控制通道共用同一份
PINK_BADGE = ("#FFE4EE", "#D8467E")

AUTOFARM_MODE_LABELS = (
    ("statue", "雕像模式"),
    ("stargaze", "观星模式"),
    ("blackhole", "黑洞模式"),
)
_UNIT_SUPERSCRIPT = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_PARAM_META = {
    "Drone": ("无人机：升级 / 买油 / 燃料", "D"),
    "Lootbug": ("清理 Lootbug", "L"),
    "Bomb": ("按队列投弹", "B"),
    "Event": ("活动礼包拾取", "E"),
    "Codes": ("Wiki 兑换码", "C"),
    "AutoFarm": ("自动切层刷资源 · 参数设置", "A"),
}


def _dialog_qss() -> str:
    t = THEME
    return f"""
    QDialog {{ background: {t.bg}; }}
    QLabel {{ color: {t.text}; }}
    QLabel#DialogTitle {{ font-size: 19px; font-weight: 700; color: {t.text}; }}
    QLabel#DialogSub {{ color: {t.text_dim}; font-size: 12px; }}
    QLabel#DialogTag {{
        background: {t.primary_soft}; color: {t.primary_pressed};
        border-radius: 10px; padding: 3px 10px; font-size: 11px; font-weight: 600;
    }}
    QLabel#FieldKey {{ color: {t.text}; font-size: 13px; }}
    QLabel#FieldHint {{ color: {t.text_faint}; font-size: 12px; }}
    QLabel#Faint {{ color: {t.text_faint}; font-size: 11px; }}
    QFrame#RowDivider {{ background: {t.divider}; border: none; min-height: 1px; max-height: 1px; }}
    QLabel#Chip {{
        background: {t.primary_soft}; color: {t.primary_pressed};
        border-radius: 11px; padding: 3px 12px; font-size: 12px; font-weight: 600;
    }}
    QLabel#RecordTitle {{ color: {t.text}; font-size: 13px; font-weight: 700; }}
    QCheckBox {{ color: {t.text}; spacing: 8px; font-size: 13px; }}
    QListWidget {{ background: {t.card}; border: 1px solid {t.card_border};
                  border-radius: 8px; padding: 4px; color: {t.text}; }}
    QPushButton#GhostBtn {{ padding: 7px 16px; }}
    QPushButton#PrimaryBtn {{ padding: 7px 18px; }}
    QLabel#ColumnTitle {{ font-size: 13px; font-weight: 700; color: {t.text}; }}
    QLabel#CountLabel {{ color: {t.text_dim}; font-size: 12px; }}
    QFrame#BombRow {{ background: {t.input_bg}; border: 1px solid {t.input_border}; border-radius: 8px; }}
    QFrame#BombRow:hover {{ background: {t.primary_soft}; border-color: #F5C7D6; }}
    QLabel#BombPlus {{ color: {t.primary}; font-size: 18px; font-weight: 700; }}
    QLabel#BombHandle {{ color: {t.text_dim}; font-size: 16px; background: transparent; }}
    QPushButton#BombMinusBtn {{ border: none; background: transparent; color: {t.error};
                              font-size: 20px; font-weight: 700; padding: 0px; font-family: "Segoe UI Symbol", "Microsoft YaHei UI"; }}
    QPushButton#BombMinusBtn:hover {{ background: {t.error_soft}; border-radius: 6px; }}
    QScrollArea#BombScroll {{ background: transparent; border: none; }}
    QScrollArea#BombScroll > QWidget > QWidget {{ background: transparent; }}
    """


def _divider(parent) -> QFrame:
    line = QFrame(parent)
    line.setObjectName("RowDivider")
    line.setFrameShape(QFrame.Shape.NoFrame)
    line.setFixedHeight(1)
    return line


def _field_hint(text: str, parent=None) -> QLabel:
    lbl = QLabel(text, parent)
    lbl.setObjectName("FieldHint")
    lbl.setWordWrap(True)
    return lbl


class SegmentedControl(QWidget):
    """互斥分段选择控件：浅底圆角容器 + 选中项粉色软底深粉粗体。"""

    changed = Signal(str)

    def __init__(self, options, current: str, widths=None, parent=None):
        super().__init__(parent)
        self._options = list(options)
        self._values = [value for value, _ in self._options]
        self._current = current if current in self._values else self._values[0]
        self.setObjectName("ModeSegment")
        self.setStyleSheet(
            "QWidget#ModeSegment { background:%s; border:1px solid %s; border-radius:9px; }"
            % (THEME.input_bg, THEME.input_border))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        widths = list(widths or [])
        self._buttons = []
        for idx, (value, text) in enumerate(self._options):
            btn = QPushButton(text, self)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setFixedSize(int(widths[idx]) if idx < len(widths) else 82, 28)
            btn.clicked.connect(lambda _checked=False, v=value: self._select(v, emit=True))
            lay.addWidget(btn)
            self._buttons.append((btn, value))
        self._apply_style()

    def _apply_style(self):
        for btn, value in self._buttons:
            selected = value == self._current
            btn.setChecked(selected)
            if selected:
                btn.setStyleSheet(
                    "QPushButton { background:%s; color:%s; border:none; border-radius:7px;"
                    " font-size:12px; font-weight:600; }"
                    % (THEME.primary_soft, THEME.primary_pressed))
            else:
                btn.setStyleSheet(
                    "QPushButton { background:transparent; color:%s; border:none;"
                    " border-radius:7px; font-size:12px; }" % THEME.text_dim)

    def _select(self, value: str, emit: bool = True):
        if value not in self._values:
            return
        changed = value != self._current
        self._current = value
        self._apply_style()
        if emit and changed:
            self.changed.emit(value)

    def value(self) -> str:
        return self._current

    def set_value(self, value: str):
        self._select(value, emit=False)


def _field_row_widget(parent, key: str, widget: QWidget, hint: str = ""):
    box = QWidget(parent)
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
    left = QVBoxLayout()
    left.setSpacing(2)
    key_lbl = QLabel(key, box)
    key_lbl.setObjectName("FieldKey")
    left.addWidget(key_lbl)
    if hint:
        left.addWidget(_field_hint(hint, box))
    row.addLayout(left, 1)
    row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
    return box


def _section_widget(parent):
    box = QWidget(parent)
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(8)
    return box, lay


class CardDialog(QDialog):
    """全部参数窗的统一卡片化基座：徽标头部 + 白卡分组 + 取消/保存。"""

    def __init__(self, parent, title: str, subtitle: str = "", badge: str = "",
                 badge_colors=PINK_BADGE, tag: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setStyleSheet(_dialog_qss())
        self.setMinimumWidth(460)
        self._footer_left: list[QWidget] = []
        self._footer_added = False
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(20, 18, 20, 16)
        self._root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(12)
        if badge:
            bg, fg = (badge_colors if badge_colors else PINK_BADGE)
            badge_lbl = QLabel(str(badge)[:1].upper(), self)
            badge_lbl.setFixedSize(38, 38)
            badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge_lbl.setStyleSheet(
                "QLabel { background:%s; color:%s; border-radius:10px;"
                " font-size:16px; font-weight:700; }" % (bg, fg))
            head.addWidget(badge_lbl, 0, Qt.AlignmentFlag.AlignTop)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(title, self)
        title_lbl.setObjectName("DialogTitle")
        title_col.addWidget(title_lbl)
        if subtitle:
            sub_lbl = QLabel(subtitle, self)
            sub_lbl.setObjectName("DialogSub")
            sub_lbl.setWordWrap(False)
            title_col.addWidget(sub_lbl)
        head.addLayout(title_col, 1)
        if tag:
            tag_lbl = QLabel(tag, self)
            tag_lbl.setObjectName("DialogTag")
            head.addWidget(tag_lbl, 0, Qt.AlignmentFlag.AlignTop)
        self._root.addLayout(head)

    # ---- 卡片与行

    def add_card(self, title: str = "", hint: str = "", stretch: int = 0,
                 shadow: bool = True) -> Card:
        card = Card(title, self, shadow=shadow)
        if hint:
            card.add(_field_hint(hint, card))
        self._root.addWidget(card, stretch)
        return card

    def add_footer_left(self, widget: QWidget):
        self._footer_left.append(widget)
        return widget

    def add_divider(self, card: Card):
        card.add(_divider(card))

    def add_field_row(self, card: Card, key: str, widget: QWidget,
                      hint: str = ""):
        row = QHBoxLayout()
        row.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(2)
        key_lbl = QLabel(key, card)
        key_lbl.setObjectName("FieldKey")
        left.addWidget(key_lbl)
        if hint:
            left.addWidget(_field_hint(hint, card))
        row.addLayout(left, 1)
        row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        card.add_layout(row)
        return widget

    def add_buttons(self, ok_text: str = "保存", cancel_text: str = "取消"):
        if self._footer_added:
            return
        self._footer_added = True
        row = QHBoxLayout()
        row.setSpacing(8)
        for widget in self._footer_left:
            row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch(1)
        cancel = QPushButton(cancel_text, self)
        cancel.setObjectName("GhostBtn")
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        ok = QPushButton(ok_text, self)
        ok.setObjectName("PrimaryBtn")
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        self._root.addLayout(row)

    def _add_buttons(self):
        self.add_buttons()


# 兼容旧引用
_BaseDialog = CardDialog


class IntervalDialog(CardDialog):
    """执行间隔：分钟 + 秒（至少 5 秒）。"""

    def __init__(self, parent, minutes: int, seconds: int):
        super().__init__(parent, "执行间隔", "一轮跑完后的等待时长", "间", PINK_BADGE)
        card = self.add_card("等待时长", "一轮挂机脚本跑完后等待这段时间再进入下一轮；"
                            "间隔脚本就在这段时间里调度。")
        self._min = QSpinBox(self)
        self._min.setRange(0, INTERVAL_MAX_MINUTES)
        self._min.setSuffix(" 分")
        self._min.setFixedWidth(96)
        self._min.setValue(int(minutes))
        self._sec = QSpinBox(self)
        self._sec.setRange(0, INTERVAL_MAX_SECONDS)
        self._sec.setSuffix(" 秒")
        self._sec.setFixedWidth(96)
        self._sec.setValue(int(seconds))
        pair = QWidget(card)
        pair_lay = QHBoxLayout(pair)
        pair_lay.setContentsMargins(0, 0, 0, 0)
        pair_lay.setSpacing(8)
        pair_lay.addWidget(self._min)
        pair_lay.addWidget(self._sec)
        self.add_field_row(card, "每轮间隔", pair)
        self._warn = QLabel("", self)
        self._warn.setStyleSheet("color:%s; font-size:12px;" % THEME.error)
        self._warn.setVisible(False)
        self.add_footer_left(self._warn)
        self.add_buttons()

    def value(self) -> tuple[int, int]:
        return int(self._min.value()), int(self._sec.value())

    def accept(self):
        minutes, seconds = self.value()
        if minutes * 60 + seconds < INTERVAL_MIN_SECONDS:
            self._warn.setText("执行间隔至少 %d 秒" % INTERVAL_MIN_SECONDS)
            self._warn.setVisible(True)
            return
        super().accept()


class _ClickableRow(QFrame):
    """整行可点击的炸弹行（左栏）。"""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("BombRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(38)

    def mouseReleaseEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class _ScrollColumn(QScrollArea):
    """圆角滚动列：内部容器 + 纵向布局。"""

    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self.setObjectName("BombScroll")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumHeight(300)
        body = QWidget(self)
        self.body_layout = QVBoxLayout(body)
        self.body_layout.setContentsMargins(0, 0, 4, 0)
        self.body_layout.setSpacing(spacing)
        self.setWidget(body)


class BombQueueEditor(QWidget):
    """Bomb 投放队列：左右两张卡（可选炸弹 / 发射顺序），拖动排序逻辑不变。"""

    changed = Signal()
    ROW_STEP = 44

    def __init__(self, queue, parent=None):
        super().__init__(parent)
        self._queue = list(queue or [])
        self._rows = []
        self._drag_idx = None
        self._drag_y = 0.0
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        left_card = Card("可选炸弹", self, shadow=True)
        left_card.add(_field_hint("点一下加到右边", left_card))
        left_scroll = _ScrollColumn(left_card)
        for name in BOMB_NAMES:
            row = _ClickableRow(left_scroll.widget())
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 0, 10, 0)
            rl.setSpacing(4)
            lbl = QLabel(name, row)
            lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            rl.addWidget(lbl)
            rl.addStretch(1)
            plus = QLabel("＋", row)
            plus.setObjectName("BombPlus")
            plus.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            rl.addWidget(plus)
            row.clicked.connect(lambda n=name: self._add(n))
            left_scroll.body_layout.addWidget(row)
        left_scroll.body_layout.addStretch(1)
        left_card.add(left_scroll, 1)
        root.addWidget(left_card, 1)

        right_card = Card("发射顺序", self, shadow=True)
        right_card.add(_field_hint("按住 ⠿ 拖动排序，− 删除", right_card))
        self._right = _ScrollColumn(right_card)
        self._rows_lay = self._right.body_layout
        self._empty = QLabel("队列为空（保存后不会发射炸弹）", self._right.widget())
        self._empty.setObjectName("FieldHint")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._rows_lay.addWidget(self._empty)
        self._rows_lay.addStretch(1)
        right_card.add(self._right, 1)
        root.addWidget(right_card, 1)

        for name in self._queue:
            self._append_row(name)
        self._relayout()

    def _make_row(self, name):
        row = QFrame(self._right.widget())
        row.setObjectName("BombRow")
        row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row.setFixedHeight(38)
        rl = QHBoxLayout(row)
        rl.setContentsMargins(8, 0, 8, 0)
        rl.setSpacing(4)
        handle = QLabel("⠿", row)
        handle.setObjectName("BombHandle")
        handle.setFixedWidth(20)
        handle.setCursor(Qt.CursorShape.SizeVerCursor)
        handle.installEventFilter(self)
        rl.addWidget(handle)
        lbl = QLabel(name, row)
        rl.addWidget(lbl)
        rl.addStretch(1)
        minus = QPushButton("−", row)
        minus.setObjectName("BombMinusBtn")
        minus.setFixedSize(26, 26)
        minus.setCursor(Qt.CursorShape.PointingHandCursor)
        rl.addWidget(minus)
        row._handle = handle
        row._label = lbl
        row._name = name
        minus.clicked.connect(lambda _c=False, w=row: self._remove_row(w))
        return row

    def _append_row(self, name):
        row = self._make_row(name)
        self._rows.append(row)
        self._rows_lay.insertWidget(len(self._rows) - 1, row)

    def _relayout(self):
        for i, row in enumerate(self._rows):
            self._rows_lay.insertWidget(i, row)
            row._label.setText("%d. %s" % (i + 1, row._name))
        self._refresh()

    def _refresh(self):
        self._empty.setVisible(not self._rows)
        self.changed.emit()

    def _add(self, name):
        if len(self._queue) >= BOMB_QUEUE_MAX:
            return
        self._queue.append(name)
        self._append_row(name)
        self._relayout()

    def _remove_row(self, row):
        if row not in self._rows:
            return
        idx = self._rows.index(row)
        self._rows.pop(idx)
        self._queue.pop(idx)
        self._rows_lay.removeWidget(row)
        row.deleteLater()
        self._relayout()

    def clear(self):
        for row in self._rows:
            self._rows_lay.removeWidget(row)
            row.deleteLater()
        self._rows.clear()
        self._queue.clear()
        self._relayout()

    def eventFilter(self, obj, event):
        et = event.type()
        if et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            for i, row in enumerate(self._rows):
                if row._handle is obj:
                    self._drag_idx = i
                    self._drag_y = event.globalPosition().y()
                    return True
        elif et == QEvent.Type.MouseMove and self._drag_idx is not None:
            gy = event.globalPosition().y()
            steps = int((gy - self._drag_y) // self.ROW_STEP)
            if steps:
                new = max(0, min(len(self._queue) - 1, self._drag_idx + steps))
                if new != self._drag_idx:
                    self._queue.insert(new, self._queue.pop(self._drag_idx))
                    self._rows.insert(new, self._rows.pop(self._drag_idx))
                    self._drag_idx = new
                    self._relayout()
                self._drag_y = gy
            return True
        elif et == QEvent.Type.MouseButtonRelease:
            self._drag_idx = None
            return False
        return super().eventFilter(obj, event)

    def queue(self) -> list[str]:
        return list(self._queue)


def _val_chip(text: str, parent=None) -> QLabel:
    lbl = QLabel(text, parent)
    lbl.setObjectName("Chip")
    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return lbl



class ScriptParamDialog(CardDialog):
    """脚本参数窗：直接读 cfg.scripts.items[name] 填表，点确定后由 apply() 写回。"""

    def __init__(self, parent, name: str, item_cfg: dict):
        subtitle, badge = _PARAM_META.get(name, ("参数设置", name[:1].upper()))
        colors = SCRIPT_BADGE_COLORS.get(name, PINK_BADGE)
        tag = "每轮运行一次" if name == "AutoFarm" else ""
        super().__init__(parent, name, subtitle, badge, colors, tag)
        self.name = name
        self._item = item_cfg
        self._fields: dict[str, QWidget] = {}
        builder = getattr(self, "_build_%s" % name.lower(), None)
        if builder is not None:
            builder()
        self.add_buttons()
        if name == "AutoFarm":
            self._af_sync_view()

    # ---- 小工具

    def _add_check(self, key: str, text: str, card: Card | None = None) -> QCheckBox:
        box = QCheckBox(text, card or self)
        box.setChecked(bool(self._item.get(key, False)))
        if card is not None:
            card.add(box)
        else:
            self._root.addWidget(box)
        self._fields[key] = box
        return box

    def _make_spin(self, key: str, lo: int, hi: int, suffix: str = "",
                   step: int = 1) -> QSpinBox:
        spin = QSpinBox(self)
        spin.setRange(lo, hi)
        spin.setSingleStep(step)
        if suffix:
            spin.setSuffix(suffix)
        try:
            value = int(self._item.get(key, lo))
        except (TypeError, ValueError):
            value = lo
        spin.setValue(max(lo, min(hi, value)))
        self._fields[key] = spin
        return spin

    # ---- 各脚本表单

    def _build_drone(self):
        card = self.add_card("自动行为")
        self._add_check("upgrade", "自动升级（Drone）", card)
        self._add_check("buy_oil", "自动买油", card)
        self._add_check("refuel", "自动加燃料", card)

    def _build_lootbug(self):
        card = self.add_card("漂移判定")
        spec = PARAM_SPECS["Lootbug"]["drift_threshold"]
        spin = self._make_spin("drift_threshold", spec.lo, spec.hi, "", spec.step)
        self.add_field_row(card, "漂移阈值（计数）", spin)

    def _build_bomb(self):
        self.setMinimumWidth(700)
        self.resize(720, 560)
        self._bomb_editor = BombQueueEditor(list(self._item.get("queue") or []), self)
        self._root.addWidget(self._bomb_editor, 1)
        foot = QWidget(self)
        foot_lay = QHBoxLayout(foot)
        foot_lay.setContentsMargins(0, 0, 0, 0)
        foot_lay.setSpacing(8)
        cb = QCheckBox("发完关闭面板", foot)
        cb.setChecked(bool(self._item.get("close_panel", False)))
        self._fields["close_panel"] = cb
        foot_lay.addWidget(cb)
        self._bomb_count = QLabel("", foot)
        self._bomb_count.setObjectName("CountLabel")
        foot_lay.addWidget(self._bomb_count)
        clear_btn = QPushButton("清空列表", foot)
        clear_btn.setObjectName("ToolBtn")
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(self._bomb_editor.clear)
        foot_lay.addWidget(clear_btn)
        self.add_footer_left(foot)
        self._bomb_editor.changed.connect(self._update_bomb_count)
        self._update_bomb_count()

    def _update_bomb_count(self):
        self._bomb_count.setText("共 %d 发" % len(self._bomb_editor.queue()))

    def _build_event(self):
        card = self.add_card("拾取规则")
        combo = QComboBox(self)
        combo.setFixedWidth(220)
        current = self._item.get("pick_mode") or "resource_gift"
        specs = PARAM_SPECS["Event"]
        for mode in specs["pick_mode"].choices:
            combo.addItem(EVENT_MODE_LABELS.get(mode, mode), mode)
        idx = combo.findData(current)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._fields["pick_mode"] = combo
        self.add_field_row(card, "拾取模式", combo)
        self.add_divider(card)
        quiet_spec = specs["gift_quiet_minutes"]
        gift = self._make_spin("gift_quiet_minutes", quiet_spec.lo, quiet_spec.hi,
                               " 分", quiet_spec.step)
        self.add_field_row(card, "gift 沉寂时间", gift,
                           hint="发现一次 gift 后这么多分钟内不再重复点")

    def _build_codes(self):
        card = self.add_card("检查频率")
        spec = PARAM_SPECS["Codes"]["interval_hours"]
        spin = self._make_spin("interval_hours", spec.lo, spec.hi, " 小时")
        self.add_field_row(card, "检查间隔（小时）", spin)

    # ---- AutoFarm

    def _build_autofarm(self):
        self.setFixedSize(580, 407)
        specs = PARAM_SPECS["AutoFarm"]

        def initial_choice(key: str, default: str) -> str:
            choices = specs[key].choices
            value = str(self._item.get(key) or default)
            return value if value in choices else default

        # 运行模式（共用头部）
        card = self.add_card("运行模式")
        tip = _field_hint("改完下一轮生效", card)
        card.add_title_widget(tip)
        row = QHBoxLayout()
        row.setSpacing(12)
        combo = QComboBox(self)
        combo.setFixedWidth(190)
        for mode in specs["mode"].choices:
            label = dict(AUTOFARM_MODE_LABELS).get(mode, mode)
            combo.addItem(label, mode)
        current = initial_choice("mode", "statue")
        idx = combo.findData(current)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        row.addWidget(combo, 0, Qt.AlignmentFlag.AlignTop)
        desc = _field_hint("", card)
        row.addWidget(desc, 1)
        card.add_layout(row)
        self._fields["mode"] = combo
        self._af_mode_desc = desc

        # 雕像专属：第一行切换目标，第二行实时进度（清除提示并入同一行）
        statue_block, statue_lay = _section_widget(card)
        statue_lay.addWidget(_divider(statue_block))
        self._af_statue_fallback = SegmentedControl(
            (("blackhole", "黑洞模式"), ("stargaze", "观星模式")),
            initial_choice("statue_gems_fallback", "blackhole"),
            widths=(88, 88), parent=statue_block)
        self._fields["statue_gems_fallback"] = self._af_statue_fallback
        statue_lay.addWidget(_field_row_widget(
            statue_block, "只缺钻石时切换到", self._af_statue_fallback,
            "等待期间临时切模式，钻石满足后自动切回雕像"))
        statue_lay.addWidget(_divider(statue_block))
        progress_row = QWidget(statue_block)
        prow = QHBoxLayout(progress_row)
        prow.setContentsMargins(0, 0, 0, 0)
        prow.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(2)
        key_lbl = QLabel("雕像进度", progress_row)
        key_lbl.setObjectName("FieldKey")
        left.addWidget(key_lbl)
        sub = QHBoxLayout()
        sub.setSpacing(3)
        self._af_statue_row_label = _field_hint("当前雕像", progress_row)
        self._af_statue_sep = _field_hint("·", progress_row)
        self._af_statue_status = _field_hint("", progress_row)
        sub.addWidget(self._af_statue_row_label)
        sub.addWidget(self._af_statue_sep)
        sub.addWidget(self._af_statue_status, 1)
        left.addLayout(sub)
        prow.addLayout(left, 1)
        right_box = QWidget(progress_row)
        right_lay = QHBoxLayout(right_box)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(10)
        self._af_statue_title = QLabel("", right_box)
        self._af_statue_title.setObjectName("RecordTitle")
        right_lay.addWidget(self._af_statue_title)
        self._af_clear_btn = QPushButton("清除提示", right_box)
        self._af_clear_btn.setObjectName("SoftBtn")
        self._af_clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._af_clear_btn.clicked.connect(self._af_clear_records)
        right_lay.addWidget(self._af_clear_btn)
        prow.addWidget(right_box, 0, Qt.AlignmentFlag.AlignVCenter)
        statue_lay.addWidget(progress_row)
        card.add(statue_block)
        self._af_statue_block = statue_block
        self._af_statue_card = progress_row

        # 观星专属：第一行子模式，第二行阈值 / 只读升级方式摘要
        stargaze_block, stargaze_lay = _section_widget(card)
        stargaze_lay.addWidget(_divider(stargaze_block))
        self._af_stargaze_submode = SegmentedControl(
            (("farm", "刷取资源"), ("upgrade", "升级星星")),
            initial_choice("stargaze_submode", "farm"),
            widths=(82, 82), parent=stargaze_block)
        self._fields["stargaze_submode"] = self._af_stargaze_submode
        stargaze_lay.addWidget(_field_row_widget(
            stargaze_block, "观星子模式", self._af_stargaze_submode,
            "刷取资源：阈值选星只跟随；升级星星：顶部选星红底升级"))
        stargaze_lay.addWidget(_divider(stargaze_block))

        farm_box = QWidget(stargaze_block)
        farm_lay = QVBoxLayout(farm_box)
        farm_lay.setContentsMargins(0, 0, 0, 0)
        farm_lay.setSpacing(8)
        value_spec = specs["stargaze_threshold_value"]
        unit_spec = specs["stargaze_threshold_unit"]
        pair = QWidget(farm_box)
        pair_lay = QHBoxLayout(pair)
        pair_lay.setContentsMargins(0, 0, 0, 0)
        pair_lay.setSpacing(8)
        value_spin = QDoubleSpinBox(pair)
        value_spin.setRange(float(value_spec.lo), float(value_spec.hi))
        value_spin.setDecimals(int(value_spec.decimals))
        value_spin.setSingleStep(0.1)
        try:
            value = float(self._item.get(
                "stargaze_threshold_value", STARGAZE_THRESHOLD_DEFAULT_VALUE))
        except (TypeError, ValueError):
            value = STARGAZE_THRESHOLD_DEFAULT_VALUE
        value_spin.setValue(max(float(value_spec.lo),
                                min(float(value_spec.hi), value)))
        value_spin.setFixedWidth(104)
        unit_combo = QComboBox(pair)
        unit_combo.setFixedWidth(142)
        for unit in unit_spec.choices:
            exp = GAME_NUMBER_UNIT_EXPONENTS.get(unit)
            exp_txt = str(exp).translate(_UNIT_SUPERSCRIPT) if exp is not None else "?"
            unit_combo.addItem("%s（10%s）" % (unit, exp_txt), unit)
        unit = str(self._item.get(
            "stargaze_threshold_unit", STARGAZE_THRESHOLD_DEFAULT_UNIT) or
            STARGAZE_THRESHOLD_DEFAULT_UNIT).strip().lower()
        unit_idx = unit_combo.findData(unit)
        if unit_idx < 0:
            unit_idx = max(0, unit_combo.findData(STARGAZE_THRESHOLD_DEFAULT_UNIT))
        unit_combo.setCurrentIndex(unit_idx)
        pair_lay.addWidget(value_spin)
        pair_lay.addWidget(unit_combo)
        farm_lay.addWidget(_field_row_widget(
            farm_box, "刷取资源阈值", pair,
            "所有已解锁星星共用；持有量 ≥ 阈值就跳过"))
        self._fields["stargaze_threshold_value"] = value_spin
        self._fields["stargaze_threshold_unit"] = unit_combo
        stargaze_lay.addWidget(farm_box)
        self._af_stargaze_farm_box = farm_box

        upgrade_box = QWidget(stargaze_block)
        upgrade_lay = QVBoxLayout(upgrade_box)
        upgrade_lay.setContentsMargins(0, 0, 0, 0)
        upgrade_lay.setSpacing(8)
        upgrade_value = QLabel("红底连续升级（每次 +1）", upgrade_box)
        upgrade_value.setObjectName("RecordTitle")
        upgrade_lay.addWidget(_field_row_widget(
            upgrade_box, "升级方式", upgrade_value,
            "顶部第一张未满级星；暗/绿时改为跟随 + Wish"))
        stargaze_lay.addWidget(upgrade_box)
        self._af_stargaze_upgrade_box = upgrade_box
        card.add(stargaze_block)
        self._af_stargaze_block = stargaze_block

        # 黑洞专属：第一行 Feed 方式，第二行资源补齐顺序
        blackhole_block, blackhole_lay = _section_widget(card)
        blackhole_lay.addWidget(_divider(blackhole_block))
        self._af_feed_mode = SegmentedControl(
            (("auto", "自动 Feed"), ("manual", "手动 Feed")),
            initial_choice("blackhole_feed_mode", "auto"),
            widths=(86, 86), parent=blackhole_block)
        self._fields["blackhole_feed_mode"] = self._af_feed_mode
        blackhole_lay.addWidget(_field_row_widget(
            blackhole_block, "三槽达标后", self._af_feed_mode,
            "自动点 Feed / 仅日志提醒，由你手动点"))
        blackhole_lay.addWidget(_divider(blackhole_block))
        self._af_fill_order = SegmentedControl(
            (("star_vein", "Star → Vein"), ("vein_star", "Vein → Star")),
            initial_choice("blackhole_fill_order", "star_vein"),
            widths=(94, 94), parent=blackhole_block)
        self._fields["blackhole_fill_order"] = self._af_fill_order
        blackhole_lay.addWidget(_field_row_widget(
            blackhole_block, "资源补齐顺序", self._af_fill_order,
            "三槽未齐时先刷哪一类；同类按槽位顺序"))
        card.add(blackhole_block)
        self._af_blackhole_block = blackhole_block

        # 统一底部说明区：所有模式固定同一位置与高度
        card.add(_divider(card))
        self._af_bottom_hint = _field_hint("", card)
        self._af_bottom_hint.setMinimumHeight(34)
        card.add(self._af_bottom_hint)

        combo.currentIndexChanged.connect(lambda _i: self._af_sync_view())
        for seg in (self._af_statue_fallback, self._af_stargaze_submode,
                    self._af_feed_mode, self._af_fill_order):
            seg.changed.connect(lambda _v: self._af_sync_view())
        self._af_refresh_records()
        self._af_sync_view()

    def _af_sync_view(self, *_args):
        mode = str(self._fields["mode"].currentData() or "statue")
        submode = self._af_stargaze_submode.value()
        fallback = self._af_statue_fallback.value()
        feed_mode = self._af_feed_mode.value()
        fill_order = self._af_fill_order.value()
        if mode == "statue":
            target = "黑洞" if fallback == "blackhole" else "观星"
            desc = "按 Bar → Vein → Star 逐座补齐当前雕像；钻石不够自动切去%s。" % target
            bottom = ("仅缺钻石时临时切换，钻石满足后自动切回雕像；"
                      "雕像达标只提醒，不自动点 Gild。")
        elif mode == "stargaze":
            if submode == "upgrade":
                desc = ("隐藏满级后取顶部第一张未满级星；红底自动连续升级，"
                        "其余跟随 + Wish；全部满级后关闭。")
                bottom = ("隐藏满级后取顶部第一张星卡；购买按钮亮红时连续点击升级"
                          "（无二次确认），全部满级后关闭。")
            else:
                desc = ("打开 Currencies → Stars，从上到下选第一颗持有量低于阈值的"
                        "已解锁星，跟随 + Wish；全部已解锁星达标后关闭。")
                bottom = ("只跟随 + Wish，不点购买升级；未解锁星星自动跳过，"
                          "解锁后自动纳入。")
        elif feed_mode == "manual":
            desc = "补齐三槽材料；三槽达标后只写日志提醒，由你手动点 Feed。"
            bottom = "三槽全部达标才 Feed；游戏二次确认仍由你手动确认；满级后自动关闭。"
        else:
            order_txt = "Vein → Star" if fill_order == "vein_star" else "Star → Vein"
            desc = "按 %s 补齐 3 列材料，三槽都达标后自动点一次 Feed。" % order_txt
            bottom = "三槽全部达标才 Feed；游戏二次确认仍由你手动确认；满级后自动关闭。"
        self._af_mode_desc.setText(desc)
        self._af_bottom_hint.setText(bottom)
        self._af_statue_block.setVisible(mode == "statue")
        self._af_stargaze_block.setVisible(mode == "stargaze")
        self._af_blackhole_block.setVisible(mode == "blackhole")
        self._af_stargaze_farm_box.setVisible(submode == "farm")
        self._af_stargaze_upgrade_box.setVisible(submode == "upgrade")
        self._af_statue_card.setVisible(mode == "statue")

    @staticmethod
    def _af_fmt_gems(value) -> str:
        try:
            gems = float(value)
        except (TypeError, ValueError):
            gems = 0.0
        if gems >= 1.0 and abs(gems - round(gems)) < 1e-6:
            return "{:,}".format(int(round(gems)))
        return ("%.3f" % gems).rstrip("0").rstrip(".")

    @staticmethod
    def _af_statue_progress_text(view) -> str:
        parts = ["建造 %d/%d" % (view.normal_done, view.total),
                 "镀金 %d/%d" % (view.gilded_done, view.total)]
        if getattr(view, "max_stage", "") == "platinized":
            parts.append("白金化 %d/%d" % (getattr(view, "platinized_done", 0), view.total))
        if view.all_done:
            parts.append("已全部完成")
        return " · ".join(parts)

    def _af_refresh_records(self):
        from ...config import AUTOFARM_STATE_PATH, GAME_JSON_PATH
        from ...engine.scripts.autofarm import load_autofarm_state
        from ...game_json import load_game_json_cache
        from ...statues import load_statue_costs, statue_progress_view
        rec, ok = load_game_json_cache(GAME_JSON_PATH)
        stats = (rec.get("data") or {}).get("stats") if ok else None
        costs, _source = load_statue_costs()
        state = load_autofarm_state(AUTOFARM_STATE_PATH)
        view = statue_progress_view(stats, costs, state.get("statue_wait"))
        if view is None:
            if self._af_statue_row_label is not None:
                self._af_statue_row_label.setText("当前雕像")
            self._af_statue_title.setText("进度待同步")
            self._af_statue_status.setText("暂无 Game JSON")
            self._af_statue_status.setVisible(True)
            self._af_statue_sep.setVisible(True)
            self._af_valid_wait = None
            self._af_clear_btn.setEnabled(False)
            return
        if self._af_statue_row_label is not None:
            self._af_statue_row_label.setText("W%d 雕像" % int(view.world))
        self._af_valid_wait = view.wait
        self._af_statue_title.setText(self._af_statue_progress_text(view))
        if view.all_done:
            self._af_statue_status.setText("")
            self._af_statue_status.setVisible(False)
            self._af_statue_sep.setVisible(False)
        else:
            wait = view.wait
            if wait and wait.get("status") == "waiting_gems":
                status = "%s · 材料已齐，还差 %s 钻石" % (
                    view.next_label, self._af_fmt_gems(wait.get("gems_need")))
            elif wait:
                status = "%s · 材料与钻石已齐，等你点 Gild" % view.next_label
            else:
                status = "下一座：%s · 资源未齐" % view.next_label
            self._af_statue_status.setText(status)
            self._af_statue_status.setVisible(True)
            self._af_statue_sep.setVisible(True)
        self._af_clear_btn.setEnabled(bool(view.wait))

    def _af_clear_records(self):
        from ...config import AUTOFARM_STATE_PATH
        from ...engine.scripts.autofarm import clear_autofarm_records
        clear_autofarm_records(AUTOFARM_STATE_PATH)
        self._af_refresh_records()

    # ---- 写回

    def apply(self):
        for key, widget in self._fields.items():
            if isinstance(widget, QCheckBox):
                self._item[key] = bool(widget.isChecked())
            elif isinstance(widget, QSpinBox):
                self._item[key] = int(widget.value())
            elif isinstance(widget, QDoubleSpinBox):
                self._item[key] = round(float(widget.value()), 3)
            elif isinstance(widget, SegmentedControl):
                self._item[key] = widget.value()
            elif isinstance(widget, QComboBox):
                data = widget.currentData()
                self._item[key] = data if data is not None else widget.currentText()
        if hasattr(self, "_bomb_editor"):
            self._item["queue"] = self._bomb_editor.queue()