# -*- coding: utf-8 -*-
"""AI 控制通道（--ctl）命令解析与分发（纯逻辑，不依赖 Qt）。

界面操作与 --ctl 一一对应，接入标准见 技术说明.md §6：
新增脚本参数先登记 param_schema.PARAM_SPECS；
新增界面按钮 / 开关 / 输入项 / 页面时在这里补对应子命令并更新命令对照表。
"""

from __future__ import annotations

import json

from . import param_schema
from .script_registry import ITEM_NAMES

PAGES = ("log", "scripts", "tools", "settings")


class ControlError(Exception):
    """控制命令失败：code 2=格式/参数错，3=状态不允许/校验/保存失败。"""

    def __init__(self, message: str, code: int = 3):
        super().__init__(message)
        self.message = str(message)
        self.code = int(code)


def parse_request(text: str):
    """解析客户端请求：JSON {"argv":[...]}；兼容旧纯文本命令。"""
    text = str(text or "").strip()
    if not text:
        return None
    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except ValueError:
            return None
        if not isinstance(obj, dict):
            return None
        argv = obj.get("argv")
        if not isinstance(argv, list) or not all(isinstance(x, str) for x in argv):
            return None
        argv = [x for x in argv if x != ""]
        return argv or None
    return text.split()


def encode_reply(reply: dict) -> str:
    """一行 ASCII JSON（stdout 安全）。"""
    return json.dumps(reply, ensure_ascii=True, separators=(",", ":"))


def execute(host, argv) -> dict:
    """执行一条控制命令；任何异常都转成失败回包，不抛给界面线程。"""
    try:
        data = _dispatch(host, list(argv or []))
    except ControlError as exc:
        return {"ok": False, "error": exc.message, "code": exc.code}
    except Exception as exc:
        return {"ok": False, "error": "内部错误：%s" % exc, "code": 3}
    reply = {"ok": True}
    if isinstance(data, dict):
        reply.update(data)
    return reply


def _usage(text: str):
    raise ControlError("用法：" + text, 2)


def _dispatch(host, argv) -> dict:
    if not argv:
        raise ControlError("缺少命令", 2)
    cmd = argv[0].lower()
    args = argv[1:]

    if cmd in ("start", "pause", "resume", "stop", "status", "quit", "show", "hide"):
        if args:
            _usage(cmd)
        return getattr(host, "ctl_" + cmd)()

    if cmd == "page":
        if len(args) != 1:
            _usage("page <log|scripts|tools|settings>")
        key = args[0].lower()
        if key not in PAGES:
            raise ControlError("未知页面：%s（可选：%s）"
                               % (args[0], " / ".join(PAGES)), 3)
        return host.ctl_page(key)

    if cmd == "config":
        if args != ["dump"]:
            _usage("config dump")
        return host.ctl_config_dump()

    if cmd == "scripts":
        return _scripts(host, args)

    if cmd == "interval":
        if len(args) != 2:
            _usage("interval <分钟> <秒>")
        try:
            minutes, seconds = param_schema.parse_interval(args[0], args[1])
        except ValueError as exc:
            raise ControlError(str(exc), 3)
        return host.ctl_interval(minutes, seconds)

    if cmd == "tools":
        if len(args) < 3 or args[0].lower() != "set":
            _usage("tools set <工具> <key=value> ...")
        tool_id = args[1]
        try:
            values = param_schema.parse_tool_params(tool_id, args[2:])
        except param_schema.ParamFormatError as exc:
            raise ControlError(str(exc), 2)
        except ValueError as exc:
            raise ControlError(str(exc), 3)
        return host.ctl_tool_set(tool_id, values)

    if cmd == "settings":
        if len(args) < 2 or args[0].lower() != "set":
            _usage("settings set <key=value> ...")
        try:
            values = param_schema.parse_settings(args[1:])
        except param_schema.ParamFormatError as exc:
            raise ControlError(str(exc), 2)
        except ValueError as exc:
            raise ControlError(str(exc), 3)
        return host.ctl_settings_set(values)

    if cmd == "log":
        return _log(host, args)

    if cmd == "compendium":
        return _compendium(host, args)

    raise ControlError("未知命令：%s" % argv[0], 2)


def _scripts(host, args) -> dict:
    if not args:
        _usage("scripts enable|set|order|clear-records ...")
    sub = args[0].lower()
    rest = args[1:]

    if sub == "enable":
        if len(rest) != 2:
            _usage("scripts enable <名称> <on|off>")
        name, flag = rest
        if name not in ITEM_NAMES:
            raise ControlError("未知脚本：%s（可选：%s）"
                               % (name, "、".join(ITEM_NAMES)), 3)
        try:
            on = param_schema.parse_bool(flag)
        except ValueError as exc:
            raise ControlError(str(exc), 2)
        return host.ctl_script_enable(name, on)

    if sub == "set":
        if len(rest) < 2:
            _usage("scripts set <名称> <key=value> ...")
        name = rest[0]
        try:
            values = param_schema.parse_script_params(name, rest[1:])
        except param_schema.ParamFormatError as exc:
            raise ControlError(str(exc), 2)
        except ValueError as exc:
            raise ControlError(str(exc), 3)
        return host.ctl_script_set(name, values)

    if sub == "order":
        if len(rest) != 2:
            _usage("scripts order <main|gap> <逗号分隔名单>")
        branch, names_text = rest
        try:
            names = param_schema.parse_script_order(branch, names_text)
        except ValueError as exc:
            raise ControlError(str(exc), 3)
        return host.ctl_script_order(branch, names)

    if sub == "clear-records":
        if len(rest) != 1:
            _usage("scripts clear-records AutoFarm")
        if rest[0] != "AutoFarm":
            raise ControlError("只有 AutoFarm 支持清除记录", 3)
        return host.ctl_clear_records(rest[0])

    raise ControlError("未知 scripts 子命令：%s" % args[0], 2)


def _log(host, args) -> dict:
    if not args:
        _usage("log mode|compact|clear ...")
    sub = args[0].lower()
    rest = args[1:]

    if sub == "mode":
        if len(rest) != 1:
            _usage("log mode <current|history>")
        mode = rest[0].lower()
        if mode not in ("current", "history"):
            raise ControlError("log mode 只能是 current 或 history", 3)
        return host.ctl_log_mode(mode)

    if sub == "compact":
        if len(rest) != 1:
            _usage("log compact <on|off>")
        try:
            flag = param_schema.parse_bool(rest[0])
        except ValueError as exc:
            raise ControlError(str(exc), 2)
        return host.ctl_log_compact(flag)

    if sub == "clear":
        if rest:
            _usage("log clear")
        return host.ctl_log_clear()

    raise ControlError("未知 log 子命令：%s" % args[0], 2)


_COMPENDIUM_FILTER_KEYS = ("status", "category", "query")


def _compendium_filters(tokens):
    out = {}
    for tok in tokens:
        if "=" not in tok:
            raise ControlError("筛选项必须写成 key=value：%r" % tok, 2)
        key, _, value = tok.partition("=")
        key = key.strip().lower()
        if key not in _COMPENDIUM_FILTER_KEYS:
            raise ControlError("未知筛选项：%s（可选 status/category/query）" % key, 2)
        if key in out:
            raise ControlError("筛选项重复：%s" % key, 2)
        out[key] = value
    return out


def _compendium(host, args) -> dict:
    if not args:
        _usage("compendium status|check|stop|show|filter|close ...")
    sub = args[0].lower()
    rest = args[1:]

    if sub == "status":
        if rest:
            _usage("compendium status")
        return host.ctl_compendium_status()

    if sub == "check":
        if not rest:
            return host.ctl_compendium_check(None)
        if len(rest) == 1 and rest[0].lower() in ("full", "incremental", "auto"):
            return host.ctl_compendium_check(rest[0].lower())
        _usage("compendium check [full|incremental|auto]")

    if sub == "stop":
        if rest:
            _usage("compendium stop")
        return host.ctl_compendium_stop()

    if sub == "show":
        vals = _compendium_filters(rest)
        return host.ctl_compendium_show(vals.get("status"), vals.get("category"),
                                        vals.get("query"))

    if sub == "filter":
        if not rest:
            _usage("compendium filter status=...|category=...|query=...")
        vals = _compendium_filters(rest)
        return host.ctl_compendium_filter(vals.get("status"), vals.get("category"),
                                          vals.get("query"))

    if sub == "close":
        if rest:
            _usage("compendium close")
        return host.ctl_compendium_close()

    raise ControlError("未知 compendium 子命令：%s" % args[0], 2)
