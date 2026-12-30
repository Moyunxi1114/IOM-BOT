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
AUTOFARM_MODE_DESCRIPTIONS = {
    "statue": "按 Bar → Vein → Star 逐座补齐当前雕像；钻石不够自动切去黑洞。",
    "stargaze": "打开 Currencies → Stars，从上到下选第一颗持有量低于阈值的星，"
                "跟随 + Wish；全部达标后关闭。",
    "blackhole": "按 star → vein 补齐 3 列材料，三列都达标后自动 Feed 一次。",
}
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
        self.setMinimumWidth(580)
        # 运行模式
        card = self.add_card("运行模式")
        tip = _field_hint("改完下一轮生效", card)
        card.add_title_widget(tip)
        row = QHBoxLayout()
        row.setSpacing(12)
        combo = QComboBox(self)
        combo.setFixedWidth(190)
        for mode in PARAM_SPECS["AutoFarm"]["mode"].choices:
            label = dict(AUTOFARM_MODE_LABELS).get(mode, mode)
            combo.addItem(label, mode)
        current = str(self._item.get("mode") or "statue")
        idx = combo.findData(current)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        row.addWidget(combo, 0, Qt.AlignmentFlag.AlignTop)
        desc = _field_hint("", card)
        row.addWidget(desc, 1)
        card.add_layout(row)
        self._fields["mode"] = combo
        self._af_mode_desc = desc

        def _sync_desc():
            self._af_mode_desc.setText(AUTOFARM_MODE_DESCRIPTIONS.get(
                str(combo.currentData() or "statue"), ""))

        combo.currentIndexChanged.connect(lambda _i: _sync_desc())
        _sync_desc()

        self.add_divider(card)
        value_spec = PARAM_SPECS["AutoFarm"]["stargaze_threshold_value"]
        unit_spec = PARAM_SPECS["AutoFarm"]["stargaze_threshold_unit"]
        pair = QWidget(card)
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
        self.add_field_row(card, "观星达标阈值", pair,
                           hint="所有星星共用；持有量 ≥ 阈值就跳过")
        self._fields["stargaze_threshold_value"] = value_spin
        self._fields["stargaze_threshold_unit"] = unit_combo
        card.add(_field_hint(
            "阈值只对观星模式生效：只跟随 + Wish，不点购买升级；"
            "解锁 Vulpecula / Corvus / Hydra 后自动纳入。", card))

        # 当前记录
        rec_card = self.add_card("当前记录")
        self._af_clear_btn = QPushButton("清除记录", rec_card)
        self._af_clear_btn.setObjectName("SoftBtn")
        self._af_clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._af_clear_btn.clicked.connect(self._af_clear_records)
        rec_card.add_title_widget(self._af_clear_btn)

        right_box = QWidget(rec_card)
        right_lay = QVBoxLayout(right_box)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(2)
        self._af_statue_title = QLabel("无", right_box)
        self._af_statue_title.setObjectName("RecordTitle")
        self._af_statue_title.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        right_lay.addWidget(self._af_statue_title)
        self._af_statue_status = QLabel("", right_box)
        self._af_statue_status.setObjectName("FieldHint")
        self._af_statue_status.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        right_lay.addWidget(self._af_statue_status)
        self.add_field_row(rec_card, "雕像达标记录", right_box)
        self._af_refresh_records()

    def _af_refresh_records(self):
        from ...config import AUTOFARM_STATE_PATH
        from ...engine.scripts.autofarm import load_autofarm_state
        state = load_autofarm_state(AUTOFARM_STATE_PATH)
        wait = state.get("statue_wait")
        if isinstance(wait, dict):
            set_id = int(wait.get("set") or 3)
            world = {1: 1, 2: 3, 3: 4}.get(set_id, 1)
            stage_cn = {"gilded": "镀金", "normal": "建造",
                        "platinized": "白金化"}.get(str(wait.get("stage")), str(wait.get("stage")))
            self._af_statue_title.setText("W%d %s #%d"
                                          % (world, stage_cn, int(wait.get("step") or 0)))
            if wait.get("status") == "waiting_gems":
                gems = float(wait.get("gems_need") or 0.0)
                if gems >= 1.0 and abs(gems - round(gems)) < 1e-6:
                    gems_txt = "{:,}".format(int(round(gems)))
                else:
                    gems_txt = ("%.3f" % gems).rstrip("0").rstrip(".")
                status = "资源已齐 · 等 %s 钻石" % gems_txt
            else:
                status = "条件已齐 · 已通知，待手动镀金"
            self._af_statue_status.setText(status)
            self._af_statue_status.setVisible(True)
        else:
            self._af_statue_title.setText("无")
            self._af_statue_status.setText("")
            self._af_statue_status.setVisible(False)
        self._af_clear_btn.setEnabled(bool(wait))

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
            elif isinstance(widget, QComboBox):
                data = widget.currentData()
                self._item[key] = data if data is not None else widget.currentText()
        if hasattr(self, "_bomb_editor"):
            self._item["queue"] = self._bomb_editor.queue()