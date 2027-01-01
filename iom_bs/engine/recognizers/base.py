# -*- coding: utf-8 -*-
"""识别器基座：RapidOCR、识别截图留档等公共能力（自 v1 recognition.py 迁移）。"""

from __future__ import annotations

import os
import re
import time

import cv2
import numpy as np

from ... import diag, font_ocr
from ...config import BASE_DIR
from ...contracts import RecognitionIO, ViewportPort

CARD_BLOCK_GAP = 30                      # 相邻文本行纵向间距小于这个算同一个框
CARD_BLOCK_LEFT = 120                    # 文字块左边缘必须在这之内（居中文字可能从 x≈80 起）
CARD_BLOCK_MIN_H = 45                    # 框的最小文字总高度
CARD_BLOCK_MIN_W = 140                   # 框的最小文字宽度（滤掉左侧时间/数量小条）
CARD_BOX_DARK_MAX = 120                  # 框内填充色：最亮通道低于这个算暗色（黑框、棕框都覆盖）
CARD_BOX_EDGE_MIN_FRAC = 0.80            # 一行里亮色像素（灰 45~230）占比超过这个算描边行
CARD_BOX_MAX_H = 500
CARD_BOX_MIN_H = 60                      # 提示框最小/最大高度（基准 1080×1920）
CARD_BOX_RIGHT_FRAC = 0.25               # 一列里暗色行占比超过这个算框内列
CARD_CLICK_PRESS_MS = 40                 # 卡牌框用固定 40ms 短按
CARD_CLICK_RETRIES = 2                   # 点击后提示框仍在时最多补点几次（不重复记日志/计数）
CARD_CLICK_WAIT = 0.7                    # 点掉提示框后等它消失的时间（秒）
CARD_CLICK_X = 200                       # 固定点击点：最上面提示框的中心 x
CARD_CLICK_Y = 1010                      # 固定点击点：最上面提示框的中心 y（基准 1080×1920）
CARD_OCR_REGION = (0, 780, 560, 1040)  # 基准 1080×1920：x, y, w, h
CARD_READ_TRIES = 3                      # 同一提示框最多重读几次（每次重截一帧）
CARD_READ_WAIT = 0.35                    # 重读前等新帧的时间（秒）
CARD_SHOT_MAX_FILES = 2000               # 识别截图最多留这么多组（jpg+json+可选 _draw.jpg 算一组），超出从最旧组删
CARD_TEXT_LEFT = 30                      # 提示框文字左边界（基准 1080×1920），防止块 bbox 切掉句首
CARD_TEXT_RIGHT = 480                    # 提示框文字右边界（基准 1080×1920），防止块 bbox 切掉后半句
CARD_TOP_BAND = (880, 1140)              # 最上面提示框文字的 y 范围（基准 1080×1920），挡下方 UI 噪声
ESSENCE_BATTLE_REGION = (408, 516, 264, 52)
ESSENCE_BATTLE_SCALES = (2, 3)
ESSENCE_COUNT_SUFFIX = {
    "k": 1e3, "m": 1e6, "b": 1e9, "t": 1e12,
    "q": 1e15, "qi": 1e18, "sx": 1e21, "sp": 1e24,
}
ESSENCE_ICON_MARGIN = 0.15
ESSENCE_ICON_MIN_SCORE = 0.80
ESSENCE_ICON_REGION = (88, 188, 110, 100)
ESSENCE_NUMBER_Y = (34, 56)             # 格内数字条 y 偏移（高 22）
ESSENCE_OCR_SCALES = (2, 3, 4)          # 单行识别放大倍率（投票）
ESSENCE_PAD = 8                         # 数字条四周补黑边
LOOTBUG_BAG_CONFIRM_TIMEOUT = 3.0
LOOTBUG_BAG_MAX_CANDIDATES = 3
LOOTBUG_BAG_MIN_SCORE = 0.75
LOOTBUG_BAG_REGION = (222, 870, 750, 193)
LOOTBUG_COUNTER_FONT_MIN_SCORE = 0.70
LOOTBUG_COUNTER_MIN_SCORE = 0.72
LOOTBUG_COUNTER_NUM_H = 30
LOOTBUG_COUNTER_NUM_W = 86
LOOTBUG_COUNTER_REGION = (0, 627, 274, 761)
LOOTBUG_DEFAULT_DRIFT_THRESHOLD = 150


def _shot_group_stem(path: str) -> str:
    """三件套归组：x.jpg / x.json / x_draw.jpg 同属一组，返回主图基名（无扩展名）。"""
    low = path.lower()
    if low.endswith("_draw.jpg"):
        return path[:-9]
    base, ext = os.path.splitext(path)
    if ext.lower() in (".jpg", ".jpeg", ".png", ".json"):
        return base
    return path


class RecognizerBase:
    """各脚本识别器共享的基类。"""
    def red_ratio(self, frame, box):
        """框里红底按钮的像素占比（返回按钮和底部按钮是同一个红）。"""
        x1, y1, x2, y2 = self._viewport.xyxy(box, frame.shape[:2])
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return 0.0
        b = patch[:, :, 0].astype(int)
        g = patch[:, :, 1].astype(int)
        r = patch[:, :, 2].astype(int)
        red = (r > 120) & (r < 210) & (g < 90) & (b < 90)
        return float(red.mean())


    def __init__(self, io: RecognitionIO, viewport: ViewportPort):
        self._io = io
        self._viewport = viewport
        # 卡牌提示框识别截图暂存（默认值，运行配置由 configure() 下发）
        self._card_shot = True
        self._card_shot_dir = os.path.join(BASE_DIR, "logs", "card-shots")
        self._card_shot_keep_days = 7
        self._card_shot_seq = 0
        self._card_shot_cleaned = False
        self._card_shot_logged = False
        self._card_shot_warned = False
        self._templates = {}
        self._essence_icons = {}

    def configure(self, *, card_shot, shot_dir, keep_days, templates,
                  essence_icons=None):
        """运行前一次性下发卡片截图与模板；仅由 worker._prepare_run 调用。"""
        self._card_shot = bool(card_shot)
        self._card_shot_dir = str(shot_dir)
        self._card_shot_keep_days = max(1, int(keep_days))
        self._templates = templates or {}
        self._essence_icons = essence_icons or {}

    @staticmethod
    def _rapid_ocr_model_dir():
        env = os.environ.get("RAPIDOCR_MODEL_DIR")
        candidates = [env] if env else []
        candidates.append(
            # 模型外置在根目录 models\rapidocr（纯 ASCII 路径），不打包进 EXE。
            os.path.join(BASE_DIR, "models", "rapidocr"))
        required = ("PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx",
                    "ppocrv6_dict.txt")
        for path in candidates:
            if all(os.path.isfile(os.path.join(path, name)) for name in required):
                return path
        return candidates[0]

    def _rapid_ocr_engine(self):
        cached = getattr(self, "_rapid_ocr_engine_obj", None)
        if cached is not None:
            return cached
        if getattr(self, "_rapid_ocr_init_failed", False):
            return None
        try:
            from rapidocr import RapidOCR
            model_dir = self._rapid_ocr_model_dir()
            params = {
                "Global.log_level": "error",
                "Global.use_cls": False,
                "Global.model_root_dir": model_dir,
                "Det.model_path": os.path.join(model_dir, "PP-OCRv6_det_small.onnx"),
                "Rec.model_path": os.path.join(model_dir, "PP-OCRv6_rec_small.onnx"),
                "Rec.rec_keys_path": os.path.join(model_dir, "ppocrv6_dict.txt"),
            }
            missing = [path for key, path in params.items()
                       if key.endswith(("model_path", "rec_keys_path"))
                       and not os.path.isfile(path)]
            if missing:
                raise FileNotFoundError("模型缺失：%s" % missing[0])
            engine = RapidOCR(params=params)
            self._rapid_ocr_engine_obj = engine
            return engine
        except Exception as exc:
            self._rapid_ocr_init_failed = True
            self._card_ocr_warned = True
            self._io.log("RapidOCR 初始化失败：%s" % exc)
            return None

    def _font_check_ocr_text(self, img, text, resize=1, box=None):
        """字模校验/兜底单行 OCR 文本；异常只记一次日志，绝不打断 OCR 主流程。"""
        try:
            check = font_ocr.check_ocr_text(img, text, resize=resize)
        except Exception as exc:
            if not getattr(self, "_font_ocr_check_warned", False):
                self._font_ocr_check_warned = True
                io = getattr(self, "_io", None)
                if io is not None:
                    io.log("字模 OCR 校验不可用：%s" % exc)
            return text
        if check.action not in ("font_fix", "font_fill"):
            return text
        shot = None
        try:
            detail = {"action": check.action, "ocr": text,
                      "font_text": check.font_text, "font": check.font,
                      "ocr_score": round(check.ocr_score, 3),
                      "font_score": round(check.font_score, 3)}
            marks = None
            if box is not None:
                marks = [{"rect": [round(box[0]), round(box[1]),
                                   round(box[2] - box[0]), round(box[3] - box[1])],
                          "label": "ocr"}]
            name = "OCR font fallback" if check.action == "font_fill" else "OCR font fix"
            shot = self.save_shot(img, name, force=True, detail=detail, marks=marks)
        except Exception:
            pass
        io = getattr(self, "_io", None)
        if io is not None:
            suffix = diag.shot_suffix(shot)
            if check.action == "font_fill":
                io.log("OCR 未读出，字模兜底（%s %s）：%s%s"
                       % (check.font, ("%.2f" % check.font_score), check.font_text, suffix))
            else:
                io.log("OCR 校验不符，字模改字（%s %.2f > OCR %.2f）：%s → %s%s"
                       % (check.font, check.font_score, check.ocr_score,
                          text, check.font_text, suffix))
        return check.text

    def _rapid_ocr_lines(self, img, resize=1):
        """RapidOCR 识别一张图，返回 [(x0, y0, x1, y1, text)]。

        resize 为 img 相对 1080×1920 原生帧的放大倍数，用于按同一倍数对齐官方字模做校验/兜底；
        本方法不会在 RapidOCR 完全没检出文字框时整图猜字。
        """
        if img is None or getattr(img, "size", 0) == 0:
            return []
        engine = self._rapid_ocr_engine()
        if engine is None:
            return []
        try:
            # 单行数字识别会把引擎参数改成 use_det=False，这里显式恢复检测模式
            res = engine(img, use_det=True, use_cls=False, use_rec=True)
        except Exception as exc:
            if not getattr(self, "_card_ocr_warned", False):
                self._io.log("OCR 识别失败：%s" % exc)
                self._card_ocr_warned = True
            return []
        txts = getattr(res, "txts", None) or []
        boxes = getattr(res, "boxes", None)
        if boxes is None:
            return []
        boxes = list(boxes)
        if len(boxes) != len(txts):
            return []
        raw = []
        for box, txt in zip(boxes, txts):
            text = (txt or "").strip()
            if not text or not re.search(r"[A-Za-z0-9]", text):
                continue
            try:
                pts = np.asarray(box, dtype=np.float64).reshape(-1, 2)
            except Exception:
                continue
            if pts.shape[0] < 2:
                continue
            x0 = float(pts[:, 0].min())
            y0 = float(pts[:, 1].min())
            x1 = float(pts[:, 0].max())
            y1 = float(pts[:, 1].max())
            raw.append((x0, y0, x1, y1, text))
        if not raw:
            return []
        # RapidOCR 有时会把同一行拆成多个词框，这里按纵向重叠 + 横向间距
        # 重新拼成视觉行，避免后续按行聚合时丢词。
        raw.sort(key=lambda item: ((item[1] + item[3]) / 2.0, item[0]))
        groups = []
        for x0, y0, x1, y1, text in raw:
            h = max(1.0, y1 - y0)
            hit = None
            for g in groups:
                gh = max(1.0, g[3] - g[1])
                inter = min(y1, g[3]) - max(y0, g[1])
                if inter / max(1.0, min(h, gh)) <= 0.5:
                    continue
                gap = max(x0 - g[2], g[0] - x1)
                if gap <= max(24.0, max(h, gh) * 1.2):
                    hit = g
                    break
            if hit is None:
                groups.append([x0, y0, x1, y1, [(x0, text)]])
            else:
                hit[0] = min(hit[0], x0)
                hit[1] = min(hit[1], y0)
                hit[2] = max(hit[2], x1)
                hit[3] = max(hit[3], y1)
                hit[4].append((x0, text))
        lines = []
        for x0, y0, x1, y1, parts in sorted(groups, key=lambda g: g[1]):
            parts.sort(key=lambda p: p[0])
            lines.append((x0, y0, x1, y1, " ".join(p[1] for p in parts)))
        if lines:
            h, w = img.shape[:2]
            pad = max(2, int(round(resize)))
            checked = []
            for x0, y0, x1, y1, text in lines:
                cx0 = max(0, int(np.floor(x0)) - pad)
                cy0 = max(0, int(np.floor(y0)) - pad)
                cx1 = min(w, int(np.ceil(x1)) + pad + 1)
                cy1 = min(h, int(np.ceil(y1)) + pad + 1)
                crop = img[cy0:cy1, cx0:cx1]
                new_text = self._font_check_ocr_text(
                    crop, text, resize=resize,
                    box=(x0, y0, x1, y1)) if crop.size else text
                checked.append((x0, y0, x1, y1, new_text))
            lines = checked
        return lines

    def _rapid_ocr_rec(self, img, resize=1):
        """RapidOCR 单行识别（关闭检测），用于 Satchel 数字条；同样做字模校验/兜底。"""
        if img is None or getattr(img, "size", 0) == 0:
            return ""
        engine = self._rapid_ocr_engine()
        if engine is None:
            return ""
        try:
            res = engine(img, use_det=False, use_cls=False, use_rec=True)
        except Exception as exc:
            if not getattr(self, "_essence_ocr_warned", False):
                self._io.log("Essence OCR 识别失败：%s" % exc)
                self._essence_ocr_warned = True
            return ""
        txts = getattr(res, "txts", None) or []
        text = " ".join(str(t).strip() for t in txts if str(t).strip())
        return self._font_check_ocr_text(img, text, resize=resize)

    def _card_shot_files(self):
        """遍历 card-shots 日期目录，产出 (日期目录, 文件名, 完整路径)。"""
        root = getattr(self, "_card_shot_dir", "")
        if not root or not os.path.isdir(root):
            return
        try:
            days = os.listdir(root)
        except OSError:
            return
        for day in days:
            day_dir = os.path.join(root, day)
            if not os.path.isdir(day_dir):
                continue
            try:
                names = os.listdir(day_dir)
            except OSError:
                continue
            for fn in names:
                yield day_dir, fn, os.path.join(day_dir, fn)

    def _card_shot_cleanup(self):
        """第一次存图前清一次：删超过保留天数的，再把组数压到上限（一组三件套一起删）。"""
        if getattr(self, "_card_shot_cleaned", False):
            return
        self._card_shot_cleaned = True
        root = getattr(self, "_card_shot_dir", "")
        if not root or not os.path.isdir(root):
            return
        cutoff = time.time() - max(1, getattr(self, "_card_shot_keep_days", 7)) * 86400
        groups = {}
        try:
            for _day_dir, _fn, p in self._card_shot_files():
                try:
                    mtime = os.path.getmtime(p)
                except OSError:
                    continue
                if mtime < cutoff:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                    continue
                groups.setdefault(_shot_group_stem(p), []).append((mtime, p))
            for day in os.listdir(root):
                day_dir = os.path.join(root, day)
                try:
                    if os.path.isdir(day_dir) and not os.listdir(day_dir):
                        os.rmdir(day_dir)
                except OSError:
                    pass
            excess = len(groups) - CARD_SHOT_MAX_FILES
            if excess > 0:
                ordered = sorted(groups.values(),
                                 key=lambda items: max(mt for mt, _ in items))
                for items in ordered[:excess]:
                    for _mt, p in items:
                        try:
                            os.remove(p)
                        except OSError:
                            pass
        except Exception:
            pass

    def _save_scene(self, day_dir, fn, rel, frame, label, detail=None, marks=None):
        """给强制留图补同名 .json 现场（有 marks 时再画 _draw.jpg）；失败只忽略。"""
        try:
            stem = os.path.splitext(fn)[0]
            ctx_fn = getattr(self._io, "diag_context", None)
            ctx = ctx_fn() if callable(ctx_fn) else {}
            scene = diag.build_scene(label, frame=frame, image=rel,
                                     detail=detail, ctx=ctx, marks=marks)
            diag.dump_json(os.path.join(day_dir, stem + ".json"), scene)
            if marks:
                drawn = diag.draw_marks(frame, marks)
                if drawn is not None:
                    ok, buf = cv2.imencode(".jpg", drawn, [cv2.IMWRITE_JPEG_QUALITY, 82])
                    if ok:
                        with open(os.path.join(day_dir, stem + "_draw.jpg"), "wb") as f:
                            f.write(buf.tobytes())
        except Exception:
            pass

    def save_shot(self, frame, label, force=False, detail=None, marks=None):
        """把这次 OCR 用的同一帧原样存成 JPG，方便挂机回来核对识别问题。

        不再在图上画绿框：框线会压住提示框文字，后期拿截图反查/修正时看不清原字。
        返回相对路径 "日期/文件名.jpg"（没存成返回 None），未识别时写进日志方便定位。
        force=True 时即使关了「识别截图」开关也照样存（未识别的那张必须留），
        并自动写同名 .json 现场（detail/marks 由调用点补，有 marks 时再写 _draw.jpg）。
        """
        if (not force and not getattr(self, "_card_shot", True)) or frame is None or frame.size == 0:
            return None
        try:
            self._card_shot_cleanup()
            if not getattr(self, "_card_shot_logged", False):
                self._io.log("识别截图暂存：%s（保留 %d 天）"
                          % (self._card_shot_dir, getattr(self, "_card_shot_keep_days", 7)))
                self._card_shot_logged = True
            day = time.strftime("%Y-%m-%d")
            day_dir = os.path.join(self._card_shot_dir, day)
            os.makedirs(day_dir, exist_ok=True)
            slug = re.sub(r"[^A-Za-z0-9]+", "_", label or "unreadable").strip("_")[:40] or "unreadable"
            seq = getattr(self, "_card_shot_seq", 0)
            self._card_shot_seq = seq + 1
            fn = "%s_%03d_%s.jpg" % (time.strftime("%H%M%S"), seq, slug)
            img = frame.copy()
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])
            if ok:
                with open(os.path.join(day_dir, fn), "wb") as f:
                    f.write(buf.tobytes())
                rel = "%s/%s" % (day, fn)
                if force:
                    self._save_scene(day_dir, fn, rel, frame, label, detail, marks)
                return rel
        except Exception as exc:
            if not getattr(self, "_card_shot_warned", False):
                self._io.log("识别截图暂存失败：%s" % exc)
                self._card_shot_warned = True
        return None
