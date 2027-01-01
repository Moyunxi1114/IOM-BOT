# -*- coding: utf-8 -*-
"""IOM-BOT 入口：单实例、QApplication、托盘、主窗口、引擎线程接线、启动后自动开始。"""

from __future__ import annotations

import os
import sys

# 允许 `python iom_bs/__main__.py` 直接运行（源码版开机自启动命令用）
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import runpy
    runpy.run_module("iom_bs", run_name="__main__")
    raise SystemExit

import copy
import ctypes
import json
import time

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from . import diag
from . import APP_NAME, APP_VERSION
from . import card_compendium as cc
from .app import autostart_enabled, install_crash_log, set_autostart
from .card_combine import category_layout
from .config import (
    AUTOFARM_STATE_PATH, CARD_COMPENDIUM_PATH, CARD_SHOT_DIR, ICON_PATH,
    LOGS_DIR, TEMPLATE_DIR, TOOL_CARD_COMPENDIUM, TOOL_REBIRTH, TOOL_RELICS,
    load_config, save_config,
)
from .contracts import EngineCallbacks, RunSnapshot
from .control import ControlError, encode_reply, execute, parse_request
from .engine.scheduler import Engine, build_runtime_config
from .logbus import LogBus, is_abnormal_entry
from .ui.card_compendium_dialog import CardCompendiumDialog, normalize_chip
from .ui.main_window import MainWindow
from .ui.theme import build_qss
from .ui.tray import Tray

IPC_NAME = "IOM-BOT.ShowWindow"
SINGLE_MUTEX_NAME = "IOM-BOT.SingleInstance"
CTL_RESULT_FILE = "ctl-result.txt"
AUTO_START_DELAY_MS = 3000      # 打开满 3 秒后自动开始挂机
LOG_PUMP_MS = 33                # 日志合批投递（约 30fps）
STATUS_POLL_MS = 400            # 快照轮询间隔
AUTO_RESUME_WARN_SECONDS = 10   # 超时自动继续前先预告 10 秒（给取消机会）

_SINGLE_MUTEX = None


def _send_control(argv: list, wait_reply: bool = True) -> tuple[bool, str]:
    """向已运行实例发控制命令（argv token 列表，避免带空格的值被拆散）。"""
    sock = QLocalSocket()
    sock.connectToServer(IPC_NAME)
    if not sock.waitForConnected(500):
        return False, ""
    payload = json.dumps({"argv": [str(a) for a in argv]}, ensure_ascii=True) + "\n"
    sock.write(payload.encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(500)
    if not wait_reply:
        sock.disconnectFromServer()
        return True, ""
    data = b""
    deadline = time.monotonic() + 2.0
    while not data.endswith(b"\n"):
        left = int((deadline - time.monotonic()) * 1000)
        if left <= 0:
            break
        if not sock.waitForReadyRead(left):
            break
        data += bytes(sock.readAll())
    sock.disconnectFromServer()
    return True, data.decode("utf-8", "replace").strip()


def _notify_existing():
    """通知已经在跑的实例把窗口叫到前台。"""
    _send_control(["show"], wait_reply=False)


def _single_instance_guard() -> bool:
    """Windows 命名互斥量保证只跑一个实例；已有实例则通知它显示窗口并返回 False。"""
    global _SINGLE_MUTEX
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, SINGLE_MUTEX_NAME)
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            _notify_existing()
            return False
        _SINGLE_MUTEX = handle  # 必须持有引用，否则句柄被释放就失效了
        return True
    except Exception:
        return True


def _start_show_server(control) -> QLocalServer:
    """本地控制通道：--ctl 语义命令（JSON 请求/回包，仅同用户可连）。"""
    QLocalServer.removeServer(IPC_NAME)
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    server.listen(IPC_NAME)

    def _on_conn():
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            try:
                data = b""
                deadline = time.monotonic() + 0.5
                while not data.endswith(b"\n"):
                    left = int((deadline - time.monotonic()) * 1000)
                    if left <= 0:
                        break
                    if not conn.waitForReadyRead(left):
                        break
                    chunk = bytes(conn.readAll())
                    if not chunk:
                        break
                    data += chunk
                reply = control(data.decode("utf-8", "replace"))
                conn.write((encode_reply(reply) + "\n").encode("utf-8"))
                conn.flush()
                conn.waitForBytesWritten(500)
                conn.disconnectFromServer()
            except Exception:
                pass

    server.newConnection.connect(_on_conn)
    return server


def _idle_snapshot() -> RunSnapshot:
    """未运行时的空快照（与引擎 stopped 状态口径一致）。"""
    return RunSnapshot(
        phase="stopped", last_error="", rounds_completed=0, round_display=None,
        round_pending=False, current_name="", current_branch="", step_index=0,
        step_total=0, step_label="", round_done=0, round_total=0,
        obelisk_ready_at=0.0, gap_total=0.0, gap_remaining=0.0, gift_total=0,
        shot_dir=CARD_SHOT_DIR, adb_serial="", obelisk_main_enabled=False,
        obelisk_gap_enabled=False, tool_name="", tool_running=False,
        tool_index=0, tool_total=0, tool_label="")


def _fmt_value(value) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, (list, tuple)):
        return ",".join(str(v) for v in value)
    return str(value)


class _EngineBridge(QObject):
    """引擎线程 → 界面线程的信号桥（跨线程自动走 QueuedConnection）。"""

    log_line = Signal(str, str)     # (text, item)
    hit = Signal(str, int)          # (name, total)
    done = Signal()
    tool_off = Signal(str)          # (tool_id) 引擎达标/出错后关掉工具开关
    item_off = Signal(str)          # (name) 引擎达标后关掉脚本开关
    item_param = Signal(str, str, object)  # (name, key, value) 引擎运行期纠偏/参数回写


class _MainApp:
    """把主窗口、托盘、引擎线程、日志合批与退出流程接在一起。"""

    def __init__(self, app: QApplication, bus: LogBus, cfg):
        self.qapp = app
        self.bus = bus
        self.cfg = cfg
        self.quitting = False

        self.engine: Engine | None = None
        self._stopping = False
        self._run_started = 0.0
        self._elapsed = 0.0
        self._last_snap = _idle_snapshot()
        self._bridge = _EngineBridge()
        self._compendium_dialog = None
        self._compendium_first_attempted = False
        self._compendium_schedule_date = ""

        # 暂停监控：只有界面手动暂停（"user"）参与提醒/自动继续；--ctl 暂停（"ctl"，AI 操作用）不参与
        self._pause_source = ""
        self._pause_started = 0.0
        self._pause_reminded = False
        self._pause_auto_warned = False
        self._pause_auto_at = 0.0

        self.window = MainWindow(cfg)
        self.window.close_requested.connect(self.quit_app)
        self.window.hide_requested.connect(self.hide_to_tray)
        self.window.start_requested.connect(self.start_engine)
        self.window.pause_requested.connect(self.pause_engine)
        self.window.resume_requested.connect(self.resume_engine)
        self.window.stop_requested.connect(self.stop_engine)

        scripts_page = self.window._pages["scripts"]
        settings_page = self.window._pages["settings"]
        tools_page = self.window._pages["tools"]
        scripts_page.jump_log.connect(self.window.show_log_page)
        scripts_page.config_changed.connect(self.on_config_changed)
        settings_page.config_changed.connect(self.on_config_changed)
        settings_page.autostart_changed.connect(self.apply_autostart)
        tools_page.config_changed.connect(self.on_config_changed)
        tools_page.compendium_check_requested.connect(self.on_compendium_check_clicked)
        tools_page.compendium_stop_requested.connect(self.on_compendium_stop_clicked)
        tools_page.compendium_view_requested.connect(self.on_compendium_view_clicked)

        self._bridge.log_line.connect(self._on_log_line)
        self._bridge.hit.connect(self._on_hit)
        self._bridge.done.connect(self._on_engine_done)
        self._bridge.tool_off.connect(self._on_tool_off)
        self._bridge.item_off.connect(self._on_item_off)
        self._bridge.item_param.connect(self._on_item_param)

        self.tray = Tray(ICON_PATH)
        self.tray.show()
        self.tray.show_requested.connect(self.show_window)
        self.tray.quit_requested.connect(self.quit_app)
        self._show_server = _start_show_server(self._on_control)

        pos = cfg.window.pos
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            self.window.move(int(pos[0]), int(pos[1]))
        size = cfg.window.size
        self.window.resize(int(size[0]) if size and size[0] else 1340,
                           int(size[1]) if size and len(size) > 1 and size[1] else 860)

        self.window.apply_status(self._last_snap, 0.0, "stopped")

        # 日志合批：引擎线程的日志先进 LogBus，界面线程每 33ms drain 一次
        self._drain_timer = QTimer()
        self._drain_timer.setInterval(LOG_PUMP_MS)
        self._drain_timer.timeout.connect(self._pump_logs)
        self._drain_timer.start()

        self._poll_timer = QTimer()
        self._poll_timer.setInterval(STATUS_POLL_MS)
        self._poll_timer.timeout.connect(self._poll_engine)
        self._poll_timer.start()

        # 卡牌图鉴自动调度：首次启动全量 / 每晚 3:00 增量（24h 内核对过自动跳过）
        self._compendium_schedule_timer = QTimer()
        self._compendium_schedule_timer.setInterval(5000)
        self._compendium_schedule_timer.timeout.connect(self._compendium_schedule_tick)
        self._compendium_schedule_timer.start()
        QTimer.singleShot(1200, self._compendium_schedule_tick)

        # 先 drain 一次启动期告警，再按配置决定 3 秒后自动开始
        self._pump_logs()
        if cfg.auto_start:
            QTimer.singleShot(AUTO_START_DELAY_MS, self._auto_start_tick)

    # ------------------------------------------------------------ 窗口/托盘

    def show_window(self):
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def hide_to_tray(self):
        self.window.hide()
        self.tray.notify_hidden()

    # ------------------------------------------------------------ 本地控制通道

    def _ctl_state(self) -> str:
        """与控制通道回复/界面状态同口径的引擎状态文本。"""
        engine = self.engine
        if engine is None:
            snap = self._last_snap
            return "error" if (snap.phase == "error" or snap.last_error) else "stopped"
        if not engine.is_alive():
            return "stopped"
        if self._stopping:
            return "stopping"
        return "paused" if engine.paused else "running"

    def _on_control(self, text: str) -> dict:
        """本地 IPC 命令分发（--ctl）：解析请求后走 control.execute，统一 JSON 回包。"""
        tokens = parse_request(text)
        if tokens is None:
            return {"ok": False, "error": "无法解析命令", "code": 2}
        return execute(self, tokens)

    # ------------------------------------------------------------ AI 控制通道（--ctl 主机动作）

    def _publish_ctl(self, summary: str):
        self.bus.publish("AI 控制：" + summary)

    def _restore_cfg(self, old):
        for field in ("version", "engine", "auto_start", "pause_remind_minutes",
                      "pause_resume_minutes", "window", "loop", "scripts", "tools"):
            setattr(self.cfg, field, getattr(old, field))

    def _ctl_commit(self, old, summary: str):
        """写盘并同步引擎；失败回滚 cfg 到 old 并抛 ControlError。"""
        ok, _note = self._save_and_sync()
        if not ok:
            self._restore_cfg(old)
            raise ControlError("保存 config.json 失败，已回滚", 3)
        self._publish_ctl(summary)

    def ctl_start(self) -> dict:
        if self.engine is not None and not self.engine.is_alive():
            self._poll_engine()
        if self.engine is not None:
            raise ControlError("已在运行", 3)
        if not self.start_engine():
            raise ControlError("启动失败，详见运行日志", 3)
        self._publish_ctl("开始运行")
        return {"state": self._ctl_state()}

    def ctl_stop(self) -> dict:
        engine = self.engine
        if engine is None or not engine.is_alive():
            raise ControlError("未在运行", 3)
        self.stop_engine()
        self._publish_ctl("停止运行")
        return {"state": self._ctl_state()}

    def ctl_pause(self) -> dict:
        engine = self.engine
        if engine is not None and engine.is_alive():
            self.pause_engine("ctl")
            self._publish_ctl("暂停运行")
        return {"state": self._ctl_state()}

    def ctl_resume(self) -> dict:
        engine = self.engine
        if engine is not None and engine.is_alive():
            self.resume_engine()
            self._publish_ctl("继续运行")
        return {"state": self._ctl_state()}

    def ctl_status(self) -> dict:
        engine = self.engine
        if engine is not None and engine.is_alive():
            snap = engine.snapshot()
            elapsed = time.time() - self._run_started
        else:
            snap = self._last_snap
            elapsed = self._elapsed
        state = self._ctl_state()
        return {
            "state": state,
            "pause_source": self._pause_source if state == "paused" else "",
            "phase": snap.phase,
            "current_name": snap.current_name,
            "current_branch": snap.current_branch,
            "step_index": snap.step_index,
            "step_total": snap.step_total,
            "step_label": snap.step_label,
            "rounds_completed": snap.rounds_completed,
            "round_done": snap.round_done,
            "round_total": snap.round_total,
            "gift_total": snap.gift_total,
            "gap_total": round(float(snap.gap_total), 1),
            "gap_remaining": round(float(snap.gap_remaining), 1),
            "elapsed": round(max(0.0, float(elapsed)), 1),
            "last_error": snap.last_error,
            "adb_serial": snap.adb_serial,
            "tool_name": snap.tool_name,
            "tool_running": snap.tool_running,
            "tool_index": snap.tool_index,
            "tool_total": snap.tool_total,
            "tool_label": snap.tool_label,
        }

    def ctl_quit(self) -> dict:
        self._publish_ctl("退出程序")
        QTimer.singleShot(150, self.quit_app)   # 先让回包写完再退出
        return {"state": "quitting"}

    def ctl_show(self) -> dict:
        self.show_window()
        return {}

    def ctl_hide(self) -> dict:
        self.hide_to_tray()
        return {}

    def ctl_page(self, key: str) -> dict:
        self.window.show_page(key)
        return {"page": key}

    def ctl_config_dump(self) -> dict:
        return {"config": self.cfg.to_dict()}

    def ctl_script_enable(self, name: str, enabled: bool) -> dict:
        old = copy.deepcopy(self.cfg)
        item = self.cfg.scripts.items.setdefault(name, {})
        item["enabled"] = bool(enabled)
        self._ctl_commit(old, "scripts enable %s %s"
                         % (name, "on" if enabled else "off"))
        self.window._pages["scripts"].set_item_enabled(name, bool(enabled))
        return {"name": name, "enabled": bool(enabled)}

    def ctl_script_set(self, name: str, values: dict) -> dict:
        old = copy.deepcopy(self.cfg)
        item = self.cfg.scripts.items.setdefault(name, {})
        item.update(values)
        summary = "scripts set %s %s" % (
            name, " ".join("%s=%s" % (k, _fmt_value(v)) for k, v in values.items()))
        self._ctl_commit(old, summary)
        return {"name": name, "values": values}

    def ctl_script_order(self, branch: str, names: list) -> dict:
        old = copy.deepcopy(self.cfg)
        if branch == "main":
            self.cfg.scripts.main_order = list(names)
        else:
            self.cfg.scripts.gap_order = list(names)
        self._ctl_commit(old, "scripts order %s %s" % (branch, ",".join(names)))
        self.window._pages["scripts"].sync_from_config()
        return {"branch": branch, "order": list(names)}

    def ctl_clear_records(self, name: str) -> dict:
        from .engine.scripts.autofarm import clear_autofarm_records
        clear_autofarm_records(AUTOFARM_STATE_PATH)
        self._publish_ctl("scripts clear-records %s" % name)
        return {"name": name}

    def ctl_interval(self, minutes: int, seconds: int) -> dict:
        old = copy.deepcopy(self.cfg)
        self.cfg.loop.gap_minutes = int(minutes)
        self.cfg.loop.gap_seconds = int(seconds)
        self._ctl_commit(old, "interval %d分%d秒" % (minutes, seconds))
        self.window._pages["scripts"].sync_from_config()
        return {"gap_minutes": int(minutes), "gap_seconds": int(seconds)}

    def ctl_tool_set(self, tool_id: str, values: dict) -> dict:
        old = copy.deepcopy(self.cfg)
        target = {TOOL_RELICS: self.cfg.tools.relics_refresh,
                  TOOL_REBIRTH: self.cfg.tools.rebirth,
                  TOOL_CARD_COMPENDIUM: self.cfg.tools.card_compendium}.get(tool_id)
        if target is not None:
            target.update(values)
        summary = "tools set %s %s" % (
            tool_id, " ".join("%s=%s" % (k, _fmt_value(v)) for k, v in values.items()))
        self._ctl_commit(old, summary)
        self.window._pages["tools"].refresh_from_config()
        return {"tool": tool_id, "values": values}

    # ------------------------------------------------------------ 卡牌图鉴（--ctl 与界面按钮共用）

    def _start_compendium_request(self, mode: str = "auto", trigger: str = "manual"):
        """投递核对请求；引擎未启动时临时/正常启动引擎，返回状态字典。"""
        engine = self.engine
        if engine is not None and not engine.is_alive():
            self._poll_engine()
            engine = self.engine
        if engine is not None:
            if not engine.request_compendium_check(
                    mode=mode, trigger=trigger, exit_after=False):
                raise ControlError("卡牌图鉴核对已在排队或进行中", 3)
            return {"started": True, "mode": mode, "state": self._ctl_state()}
        exit_after = not bool(self.cfg.auto_start)
        if not self.start_engine(compendium_request={
                "mode": mode, "trigger": trigger, "exit_after": exit_after}):
            raise ControlError("启动引擎失败，详见运行日志", 3)
        return {"started": True, "mode": mode, "state": self._ctl_state(),
                "check_only": bool(exit_after)}

    def ctl_compendium_status(self) -> dict:
        engine = self.engine
        if engine is not None and engine.is_alive():
            snap = engine.snapshot()
            pending = engine.compendium_request_pending()
        else:
            snap = self._last_snap
            pending = False
        data, err = cc.load_compendium()
        running = bool(snap.tool_running and snap.tool_name == TOOL_CARD_COMPENDIUM)
        return {
            "running": running,
            "pending": bool(pending),
            "engine_state": self._ctl_state(),
            "initialized": bool(data and data.get("initialized")),
            "data_path": CARD_COMPENDIUM_PATH,
            "summary": cc.compute_summary(data) if data else {},
            "last_live_check": (data or {}).get("last_live_check"),
            "last_pickup_sync": (data or {}).get("last_pickup_sync"),
            "progress": {
                "index": int(snap.tool_index or 0),
                "total": int(snap.tool_total or 0),
                "label": snap.tool_label or "",
            } if running else {},
            "error": err,
        }

    def ctl_compendium_check(self, mode: str | None = None) -> dict:
        raw_mode = (mode or "").lower()
        req_mode = raw_mode if raw_mode in ("full", "incremental") else "auto"
        res = self._start_compendium_request(mode=req_mode, trigger="ctl")
        self._publish_ctl("卡牌图鉴实机核对（%s）" % req_mode)
        return res

    def ctl_compendium_stop(self) -> dict:
        engine = self.engine
        if engine is None or not engine.is_alive():
            raise ControlError("当前没有进行中的卡牌图鉴核对", 3)
        if not engine.cancel_compendium_check():
            raise ControlError("当前没有进行中的卡牌图鉴核对", 3)
        self._publish_ctl("停止卡牌图鉴核对")
        return {"stopping": True}

    def _compendium_dialog_open(self, status=None, category=None, query=None):
        data, err = cc.load_compendium()
        dlg = self._compendium_dialog
        if dlg is None:
            dlg = CardCompendiumDialog(self.window)
            self._compendium_dialog = dlg
        dlg.set_data(data, err)
        try:
            view = dlg.set_view(status, category, query)
        except ValueError as exc:
            raise ControlError(str(exc), 2)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        return view

    def ctl_compendium_show(self, status=None, category=None, query=None) -> dict:
        chip = normalize_chip(status) if status is not None else "未满级"
        if status is not None and not chip:
            raise ControlError("未知状态筛选：%s（可选 all/not_maxed/maxed/unowned）"
                               % status, 2)
        cat = "全部分类" if category is None else str(category)
        names = ["全部分类"] + [b["name"] for b in category_layout()]
        if cat not in names:
            alt = [n for n in names if n.lower().replace(" ", "_") == cat.lower()]
            if not alt:
                raise ControlError("未知分类：%s（可选：%s）"
                                   % (cat, " / ".join(names)), 2)
            cat = alt[0]
        view = self._compendium_dialog_open(chip, cat,
                                            "" if query is None else str(query))
        self._publish_ctl("打开卡牌图鉴弹窗")
        return {"open": True, "view": view}

    def ctl_compendium_filter(self, status=None, category=None, query=None) -> dict:
        dlg = self._compendium_dialog
        if dlg is None or not dlg.isVisible():
            raise ControlError("图鉴弹窗未打开，先用 compendium show", 3)
        if status is not None and not normalize_chip(status):
            raise ControlError("未知状态筛选：%s（可选 all/not_maxed/maxed/unowned）"
                               % status, 2)
        data, err = cc.load_compendium()
        dlg.set_data(data, err)
        try:
            view = dlg.set_view(status, category, query)
        except ValueError as exc:
            raise ControlError(str(exc), 2)
        self._publish_ctl("卡牌图鉴筛选 status=%s category=%s query=%s"
                          % (view["status"], view["category"], view["query"]))
        return {"open": True, "view": view}

    def ctl_compendium_close(self) -> dict:
        dlg = self._compendium_dialog
        if dlg is None or not dlg.isVisible():
            return {"closed": False}
        dlg.close()
        self._publish_ctl("关闭卡牌图鉴弹窗")
        return {"closed": True}

    def on_compendium_check_clicked(self):
        try:
            self._start_compendium_request(mode="auto", trigger="manual")
        except ControlError as exc:
            self.bus.publish("卡牌图鉴：%s" % exc.message)
            return
        self.bus.publish("卡牌图鉴：已请求立即实机核对")

    def on_compendium_stop_clicked(self):
        engine = self.engine
        if engine is None or not engine.is_alive():
            self.bus.publish("卡牌图鉴：当前没有进行中的核对")
            return
        if engine.cancel_compendium_check():
            self.bus.publish("卡牌图鉴：已请求停止核对（当前卡动作完成后收尾）")
        else:
            self.bus.publish("卡牌图鉴：当前没有进行中的核对")

    def on_compendium_view_clicked(self):
        try:
            self._compendium_dialog_open("未满级", "全部分类", "")
        except ControlError as exc:
            self.bus.publish("卡牌图鉴：%s" % exc.message)

    def _compendium_schedule_tick(self):
        """首次启动全量 / 每晚 3:00 增量；24h 内核对过跳过，暂停时跳过。"""
        if self.quitting:
            return
        try:
            if not bool(self.cfg.tools.card_compendium.get("enabled", True)):
                return
            engine = self.engine
            if engine is not None and not engine.is_alive():
                self._poll_engine()
                engine = self.engine
            if engine is not None and engine.compendium_busy():
                return
            data, err = cc.load_compendium()
            if err:
                due = "full"
            else:
                due = cc.check_due_mode(data)
            if not due:
                return
            now = cc.now_local()
            today = now.strftime("%Y-%m-%d")
            first = (due == "full" and (
                err or data is None or not data.get("initialized")
                or data.get("catalog_signature") != cc.catalog_signature()))
            if first:
                if self._compendium_first_attempted:
                    return
                if engine is not None and engine.is_alive() and engine.paused:
                    return
                self._compendium_first_attempted = True
                trigger = "first"
            else:
                if self._compendium_schedule_date == today:
                    return
                if engine is not None and engine.is_alive() and engine.paused:
                    return
                if self._stopping:
                    return
                self._compendium_schedule_date = today
                trigger = "nightly"
            try:
                self._start_compendium_request(mode=due, trigger=trigger)
            except ControlError as exc:
                self.bus.publish("卡牌图鉴：自动核对未启动（%s）" % exc.message)
                return
            self.bus.publish("卡牌图鉴：已排队自动%s核对（%s）" % (
                "全量" if due == "full" else "增量",
                "首次启动" if trigger == "first" else "每晚 3:00"))
        except Exception as exc:
            self.bus.publish("卡牌图鉴：自动调度异常（%s）" % exc)

    def ctl_settings_set(self, values: dict) -> dict:
        values = dict(values)
        want_autostart = values.pop("autostart", None)
        old = copy.deepcopy(self.cfg)
        old_autostart = autostart_enabled()
        engine = self.cfg.engine
        for key, value in values.items():
            if key == "auto_start":
                self.cfg.auto_start = bool(value)
            elif key == "adb_path":
                engine.adb_path = value
            elif key == "adb_serial":
                engine.adb_serial = value
            elif key == "interval_ms":
                engine.interval_ms = int(value)
            elif key == "item_timeout":
                engine.item_timeout = int(value)
            elif key == "run_once_timeout":
                engine.run_once_timeout = int(value)
            elif key == "card_shot":
                engine.card_shot = bool(value)
            elif key == "card_shot_keep_days":
                engine.card_shot_keep_days = int(value)
            elif key == "pause_remind_minutes":
                self.cfg.pause_remind_minutes = int(value)
            elif key == "pause_resume_minutes":
                self.cfg.pause_resume_minutes = int(value)
        autostart_changed = False
        if want_autostart is not None and bool(want_autostart) != old_autostart:
            if not self.apply_autostart(bool(want_autostart)):
                self._restore_cfg(old)
                raise ControlError("设置开机自启动失败，详见运行日志", 3)
            autostart_changed = True
        ok, _note = self._save_and_sync()
        if not ok:
            self._restore_cfg(old)
            if autostart_changed:
                self.apply_autostart(old_autostart)
            raise ControlError("保存 config.json 失败，已回滚", 3)
        pairs = ["%s=%s" % (k, _fmt_value(v)) for k, v in values.items()]
        if want_autostart is not None:
            pairs.append("autostart=%s" % ("on" if want_autostart else "off"))
        self._publish_ctl("settings set %s" % " ".join(pairs))
        page = self.window._pages["settings"]
        page.refresh_from_config()
        page.on_shown()
        return {"values": values}

    def ctl_log_mode(self, mode: str) -> dict:
        self.window._pages["log"].set_mode(mode)
        return {"mode": mode}

    def ctl_log_compact(self, flag: bool) -> dict:
        self.window._pages["log"].set_compact(flag)
        return {"compact": bool(flag)}

    def ctl_log_clear(self) -> dict:
        self.window._pages["log"].clear_view()
        self._publish_ctl("清空日志视图")
        return {}

    # ------------------------------------------------------------ 引擎控制

    def start_engine(self, compendium_request=None) -> bool:
        if self.engine is not None:
            return False
        try:
            runtime = build_runtime_config(self.cfg)
        except Exception as exc:
            self.bus.publish("构建运行配置失败：%s" % exc)
            return False
        callbacks = EngineCallbacks(
            on_log=self._bridge.log_line.emit,
            on_hit=self._bridge.hit.emit,
            on_done=self._bridge.done.emit,
            on_item_off=self._bridge.item_off.emit,
            on_item_param=self._bridge.item_param.emit,
            on_tool_off=self._bridge.tool_off.emit,
        )
        engine = Engine(runtime, callbacks)
        self.engine = engine
        self._stopping = False
        self._run_started = time.time()
        self._elapsed = 0.0
        self._last_snap = _idle_snapshot()
        self.window._pages["scripts"].clear_recent()
        if compendium_request:
            engine.request_compendium_check(
                mode=compendium_request.get("mode", "auto"),
                trigger=compendium_request.get("trigger", "manual"),
                exit_after=bool(compendium_request.get("exit_after")))
        engine.start()
        self._poll_engine()
        return True

    def pause_engine(self, source: str = "user"):
        """暂停引擎。source="user" 为界面手动暂停（参与提醒/自动继续）；"ctl" 为 AI 控制暂停（不参与）。"""
        if self.engine is not None and self.engine.is_alive():
            self.engine.pause()
            self._pause_source = source
            self._pause_started = time.monotonic()
            self._pause_reminded = False
            self._pause_auto_warned = False
            self._pause_auto_at = 0.0
            self._poll_engine()

    def resume_engine(self):
        if self.engine is not None and self.engine.is_alive():
            self.engine.resume()
            self._reset_pause_watch()
            self._poll_engine()

    def stop_engine(self):
        if self.engine is not None and self.engine.is_alive():
            self._stopping = True
            self.engine.stop()
            self._reset_pause_watch()
            self._poll_engine()

    def _reset_pause_watch(self):
        self._pause_source = ""
        self._pause_started = 0.0
        self._pause_reminded = False
        self._pause_auto_warned = False
        self._pause_auto_at = 0.0

    def _check_pause_watchdog(self):
        """用户手动暂停的提醒与超时自动继续；--ctl 暂停（AI 控制）不参与。"""
        if self._pause_source != "user":
            return
        remind_minutes = max(0, int(getattr(self.cfg, "pause_remind_minutes", 10)))
        resume_minutes = max(0, int(getattr(self.cfg, "pause_resume_minutes", 10)))
        now = time.monotonic()
        elapsed = now - self._pause_started
        if (remind_minutes > 0 and not self._pause_reminded
                and elapsed >= remind_minutes * 60):
            self._pause_reminded = True
            text = "脚本已暂停 %d 分钟。要恢复请打开主窗口点「▶ 继续」" % remind_minutes
            if resume_minutes > 0:
                text += "；仍不恢复将在 %d 分钟后自动继续。" % resume_minutes
            else:
                text += "。"
            self.tray.notify(text)
            self.bus.publish("暂停已满 %d 分钟仍未恢复，已发送提醒" % remind_minutes)
        if resume_minutes > 0 and not self._pause_auto_warned:
            total_minutes = remind_minutes + resume_minutes
            if elapsed >= total_minutes * 60:
                self._pause_auto_warned = True
                self._pause_auto_at = now + AUTO_RESUME_WARN_SECONDS
                self.tray.notify("脚本将在 %d 秒后自动继续（已暂停 %d 分钟）。要取消请打开主窗口点「▶ 继续」或「■ 停止」。"
                                 % (AUTO_RESUME_WARN_SECONDS, total_minutes))
                self.bus.publish("暂停已满 %d 分钟，%d 秒后自动继续"
                                 % (total_minutes, AUTO_RESUME_WARN_SECONDS))
        if self._pause_auto_warned and now >= self._pause_auto_at:
            self.resume_engine()
            self.bus.publish("已自动继续运行（暂停超时）")

    def _auto_start_tick(self):
        if self.quitting or self.engine is not None:
            return
        if getattr(self.cfg, "auto_start", False):
            self.start_engine()

    def _poll_engine(self):
        """每 400ms：读引擎快照刷新界面；线程退出时收尾。"""
        engine = self.engine
        if engine is None:
            snap = self._last_snap
            state = "error" if (snap.phase == "error" or snap.last_error) else "stopped"
            self._reset_pause_watch()
            self.window.apply_status(snap, self._elapsed, state)
            return
        snap = engine.snapshot()
        if engine.is_alive():
            self._last_snap = snap
            self._elapsed = time.time() - self._run_started
            if self._stopping:
                state = "stopping"
            elif engine.paused:
                state = "paused"
            else:
                state = "running"
        else:
            # 线程已结束：保留最后统计（停止保留），释放引擎引用
            self._elapsed = max(0.0, time.time() - self._run_started)
            self._last_snap = snap
            self.engine = None
            self._stopping = False
            state = "error" if (snap.last_error or snap.phase == "error") else "stopped"
        if state == "paused":
            self._check_pause_watchdog()
            if self._pause_source == "":
                state = "running"
        else:
            self._reset_pause_watch()
        self.window.apply_status(snap, self._elapsed, state)

    def _on_engine_done(self):
        # 引擎正常收尾（stop_after / 异常 / 外部停止）时立即刷新一次，不等下一次轮询
        if not self.quitting:
            self._poll_engine()

    # ------------------------------------------------------------ 日志/识别回调

    def _on_log_line(self, text: str, item: str):
        """引擎线程信号 → 界面线程：进 LogBus（落盘 + 排队）。"""
        self.bus.publish(text, item)

    def _pump_logs(self):
        entries = self.bus.drain()
        if not entries:
            return
        self.window._pages["log"].add_entries(entries)
        scripts_page = self.window._pages["scripts"]
        for entry in entries:
            if entry.category == "warn" or is_abnormal_entry(entry.text):
                scripts_page.add_recent("异常：" + entry.text)

    def _on_hit(self, name: str, total: int):
        self.window._pages["scripts"].add_recent("命中 %s（累计 %d）" % (name, total))

    # ------------------------------------------------------------ 配置

    def _save_and_sync(self) -> tuple[bool, str]:
        """保存配置并同步运行中的引擎；返回 (是否成功, 同步说明)。"""
        ok = False
        try:
            ok = save_config(self.cfg, log=self.bus.publish)
        except Exception as exc:
            self.bus.publish("配置保存异常：%s" % exc)
        if not ok:
            return False, ""
        note = ""
        engine = self.engine
        if engine is not None and engine.is_alive():
            try:
                engine.apply_config(build_runtime_config(self.cfg))
                note = " · 已同步运行中的引擎"
            except Exception as exc:
                self.bus.publish("同步引擎配置失败：%s" % exc)
        return True, note

    def on_config_changed(self):
        ok, note = self._save_and_sync()
        if not ok:
            self.window._pages["settings"].notify_saved(False, "写入 config.json 失败，详见日志")
            return
        self.window._pages["settings"].notify_saved(True, note)
        self.bus.publish("配置已保存到 config.json" + ("，并同步到运行中的引擎" if note else ""))

    def _on_tool_off(self, tool_id: str):
        """引擎达标/出错后通知：把工具开关关掉、写回配置并同步引擎与界面。"""
        if tool_id == TOOL_RELICS:
            self.cfg.tools.relics_refresh["enabled"] = False
        elif tool_id == TOOL_REBIRTH:
            self.cfg.tools.rebirth["enabled"] = False
        try:
            ok = save_config(self.cfg, log=self.bus.publish)
        except Exception as exc:
            self.bus.publish("工具开关写回配置异常：%s" % exc)
            ok = False
        if not ok:
            self.bus.publish("工具开关没能写回 config.json，详见日志")
        engine = self.engine
        if engine is not None and engine.is_alive():
            try:
                engine.apply_config(build_runtime_config(self.cfg))
            except Exception as exc:
                self.bus.publish("同步引擎配置失败：%s" % exc)
        self.window._pages["tools"].set_tool_enabled(tool_id, False)

    def _on_item_off(self, name: str):
        """引擎达标/出错后通知：关掉脚本开关、写回配置并同步引擎与界面。"""
        item = self.cfg.scripts.items.setdefault(name, {})
        item["enabled"] = False
        try:
            ok = save_config(self.cfg, log=self.bus.publish)
        except Exception as exc:
            self.bus.publish("脚本开关写回配置异常：%s" % exc)
            ok = False
        if not ok:
            self.bus.publish("脚本开关没能写回 config.json，详见日志")
        engine = self.engine
        if engine is not None and engine.is_alive():
            try:
                engine.apply_config(build_runtime_config(self.cfg))
            except Exception as exc:
                self.bus.publish("同步引擎配置失败：%s" % exc)
        self.window._pages["scripts"].set_item_enabled(name, False)

    def _on_item_param(self, name: str, key: str, value):
        """引擎运行期更新脚本参数（如 AutoFarm 模式纠偏）：回写配置并同步界面。"""
        item = self.cfg.scripts.items.setdefault(name, {})
        item[key] = value
        try:
            ok = save_config(self.cfg, log=self.bus.publish)
        except Exception as exc:
            self.bus.publish("脚本参数写回配置异常：%s" % exc)
            ok = False
        if not ok:
            self.bus.publish("脚本参数没能写回 config.json，详见日志")
        engine = self.engine
        if engine is not None and engine.is_alive():
            try:
                engine.apply_config(build_runtime_config(self.cfg))
            except Exception as exc:
                self.bus.publish("同步引擎配置失败：%s" % exc)

    def apply_autostart(self, enable: bool) -> bool:
        ok, info = set_autostart(bool(enable))
        if ok:
            self.bus.publish("开机自启动已%s" % ("开启" if enable else "关闭"))
        else:
            self.bus.publish("开机自启动设置失败：%s" % info)
            self.window._pages["settings"].on_shown()
        return ok

    # ------------------------------------------------------------ 退出

    def quit_app(self):
        if self.quitting:
            return
        self.quitting = True
        self._drain_timer.stop()
        self._poll_timer.stop()
        self._compendium_schedule_timer.stop()
        if self._compendium_dialog is not None:
            try:
                self._compendium_dialog.close()
            except Exception:
                pass
        engine = self.engine
        if engine is not None and engine.is_alive():
            try:
                engine.stop()
                engine.join(2.0)
            except Exception:
                pass
        self.engine = None
        self.cfg.window.pos = [self.window.x(), self.window.y()]
        self.cfg.window.size = [self.window.width(), self.window.height()]
        save_config(self.cfg)
        self.window.shutdown()
        self.window._allow_close = True
        self.tray.hide()
        self.window.close()
        self.bus.close()
        self.qapp.quit()


def _write_ctl_result(reply: dict):
    """控制命令回包写入 logs\\ctl-result.txt（UTF-8 可读 JSON）。"""
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
        with open(os.path.join(LOGS_DIR, CTL_RESULT_FILE), "w", encoding="utf-8") as fp:
            fp.write(json.dumps(reply, ensure_ascii=False, indent=2) + "\n")
    except OSError:
        pass


def _run_ctl(args: list) -> int:
    """命令行控制客户端：--ctl <命令...>；JSON 回包写 logs\\ctl-result.txt 与 stdout。"""
    if not args:
        reply = {"ok": False, "error": "缺少命令", "code": 2}
        _write_ctl_result(reply)
        if sys.stdout is not None:
            print(encode_reply(reply))
        return 2
    _core = QCoreApplication(sys.argv[:1])
    ok, raw = _send_control(args)
    if not ok:
        reply = {"ok": False, "error": "IOM-BOT 未在运行", "code": 1}
    elif not raw:
        reply = {"ok": False, "error": "IOM-BOT 无响应", "code": 1}
    else:
        try:
            reply = json.loads(raw)
            if not isinstance(reply, dict):
                raise ValueError
        except ValueError:
            reply = {"ok": False, "error": "无效回复：%s" % raw, "code": 1}
    _write_ctl_result(reply)
    if sys.stdout is not None:
        try:
            print(encode_reply(reply))
        except Exception:
            pass
    if reply.get("ok"):
        return 0
    try:
        return int(reply.get("code") or 1)
    except (TypeError, ValueError):
        return 1


def main() -> int:
    argv = sys.argv[1:]
    if "--ctl" in argv:
        idx = argv.index("--ctl")
        return _run_ctl([arg for arg in argv[idx + 1:]])

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setStyleSheet(build_qss())

    if not _single_instance_guard():
        return 0
    install_crash_log()
    try:
        os.makedirs(TEMPLATE_DIR, exist_ok=True)
    except OSError:
        pass
    # 必须在创建第一个窗口之前设专属 AppUserModelID，任务栏才会用本程序图标
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "IOM-BOT.%s" % APP_VERSION)
    except Exception:
        pass

    bus = LogBus(LOGS_DIR)
    diag.bind_logbus(bus)
    result = load_config()
    cfg = result.config
    for warning in result.warnings:
        bus.publish(warning)
    if result.needs_write:
        save_config(cfg, log=bus.publish)

    main_app = _MainApp(app, bus, cfg)
    main_app.show_window()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())