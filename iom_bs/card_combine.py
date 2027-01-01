# -*- coding: utf-8 -*-
"""卡牌自动合成纯逻辑：10/10 提示解析、卡表映射、标题模糊匹配与品阶流转。

不依赖引擎、设备或界面，只读随程序打包的 assets/card_catalog.json。
"""
from __future__ import annotations

import difflib
import json
import os
import re
from dataclasses import dataclass

from .card_text import parse_card_text
from .config import ASSETS_DIR

CATALOG_PATH = os.path.join(ASSETS_DIR, "card_catalog.json")

ACTION_COMBINE = "Combine"
ACTION_IGNITE = "Ignite"

# 日志/详情标题里卡名后面可能带的分类后缀（实测 Arch / Misc / Essence 等）
_CATEGORY_SUFFIXES = {
    "Ores": ("Ore", "Ores"),
    "Bars": ("Bar", "Bars"),
    "Bombs": ("Bomb", "Bombs"),
    "Misc": ("Misc",),
    "Drones": ("Drone", "Drones"),
    "Pets": ("Pet", "Pets"),
    "Veins": ("Vein", "Veins"),
    "Stars": ("Star", "Stars"),
    "Archaeology": ("Arch", "Archaeology"),
    "Fish": ("Fish",),
    "Legendary Fish": ("Legn Fish", "Legendary Fish"),
    "Essences": ("Essence", "Essences"),
    "Runes": ("Rune", "Runes"),
    "Spells": ("Spell", "Spells"),
    "Orbs": ("Orb", "Orbs"),
}

_GOT_10_RE = re.compile(r"^Got: (.+?) Infernal Shard! \((\d{1,2})/10\)")
_FOUND_10_RE = re.compile(
    r"^You found a (.+?) Polychrome Shard! \((\d{1,2})/10\)")
_PROGRESS_RE = re.compile(r"(\d{1,2})\s*/\s*10")
_TIER_RE = re.compile(r"\b(Standard|Gilded|Polychrome|Infernal)\b", re.IGNORECASE)
# 卡名 OCR 错字母兜底（如 Epit→Epic）：同分类内归一化相似度下限与领先第二名的最小差
_FUZZY_NAME_MIN = 0.88
_FUZZY_NAME_MARGIN = 0.05


@dataclass(frozen=True, slots=True)
class CardTarget:
    """卡表中的一个目标：分类、卡名和固定槽位索引（动态槽位为 -1）。"""
    category: str
    name: str
    dynamic: bool
    index: int


@dataclass(frozen=True, slots=True)
class CombineRequest:
    """本次清理中识别到的一条 10/10 合成请求。"""
    target: CardTarget
    tier: str                 # 当前品阶：Gilded / Polychrome
    action: str               # Combine / Ignite
    after_tier: str           # 完成后品阶：Polychrome / Infernal
    progress: int = 10

    @property
    def key(self):
        return "%s|%s|%s|%s" % (
            self.target.category, self.target.name, self.tier, self.action)


_CATALOG = None
_TARGETS = None


def _norm(text):
    """姓名/标题归一化：小写、去标点，保留字母数字与词间空格。"""
    s = (text or "").lower().replace("’", "'")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _clean_title_noise(text):
    """去掉 OCR 常见的前导重复单字母（如 `R Rainbow`、`Sub-Solar S Squid`）。"""
    toks = _norm(text).split()
    out = []
    i = 0
    while i < len(toks):
        t = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if len(t) == 1 and nxt.startswith(t):
            i += 1
            continue
        out.append(t)
        i += 1
    return " ".join(out)


def _load_catalog():
    global _CATALOG, _TARGETS
    if _CATALOG is not None:
        return _CATALOG
    with open(CATALOG_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    _CATALOG = data
    targets = []
    for cat in data.get("categories") or []:
        cname = str(cat.get("name") or "")
        dynamic = bool(cat.get("dynamic"))
        cards = [str(x) for x in (cat.get("cards") or [])]
        for idx, card in enumerate(cards):
            targets.append(CardTarget(cname, card, dynamic, -1 if dynamic else idx))
        for card in (cat.get("unknown_order_cards") or []):
            targets.append(CardTarget(cname, str(card), True, -1))
    _TARGETS = targets
    return data


def _find_in_category(category, norm_name):
    for t in _all_targets():
        if t.category == category and _norm(t.name) == norm_name:
            return t
    return None


def _single_edit_close(a, b):
    """两个归一化卡名是否至多差一次插入/删除/替换（长度差 >1 直接 False）。"""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(1 for x, y in zip(a, b) if x != y) == 1
    if la > lb:
        a, b = b, a
    i = j = 0
    skipped = False
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
        elif skipped:
            return False
        else:
            skipped = True
            j += 1
    return True


def _fuzzy_in_category(category, norm_name):
    """同分类内按归一化相似度兜底找卡（OCR 错字母时用）；不唯一或不够像返回 None。

    要求 Tier 数字与卡表一致，最高分 ≥ _FUZZY_NAME_MIN 且领先第二名
    ≥ _FUZZY_NAME_MARGIN；同分类内有多个候选都只差一次编辑（如 Dino/Rhino
    这类近形卡）视为歧义返回 None，避免把错字误配到另一张卡。
    """
    digits = re.findall(r"\d+", norm_name)
    best, second, best_t = 0.0, 0.0, None
    close = []
    for t in _all_targets():
        if t.category != category:
            continue
        tn = _norm(t.name)
        if re.findall(r"\d+", tn) != digits:
            continue
        if _single_edit_close(norm_name, tn):
            close.append(t)
        score = difflib.SequenceMatcher(None, norm_name, tn).ratio()
        if score > best:
            second, best, best_t = best, score, t
        elif score > second:
            second = score
    if best_t is None or best < _FUZZY_NAME_MIN:
        return None
    if best - second < _FUZZY_NAME_MARGIN:
        return None
    if len(close) > 1 or (close and close[0] is not best_t):
        return None
    return best_t


def _all_targets():
    _load_catalog()
    return _TARGETS


def category_layout():
    """按游戏内顺序列出分类区块：top 为分类标题条顶边的相对内容坐标。"""
    data = _load_catalog()
    layout = []
    top = 0
    for cat in data.get("categories") or []:
        name = str(cat.get("name") or "")
        count = len(cat.get("cards") or [])
        rows = (count + 8) // 9
        layout.append({
            "name": name,
            "top": top,
            "rows": rows,
            "count": count,
            "dynamic": bool(cat.get("dynamic")),
        })
        if rows > 0:
            top += 332 + 150 * (rows - 1)
    return layout


def match_category_name(text):
    """把分类标题条 OCR 文本匹配为目录里的分类名；匹配不上返回 None。"""
    norm = _norm(text)
    if not norm:
        return None
    data = _load_catalog()
    names = [str(c.get("name") or "") for c in (data.get("categories") or [])]
    for name in names:
        if _norm(name) == norm:
            return name
    best, score = None, 0.0
    for name in names:
        r = difflib.SequenceMatcher(None, norm, _norm(name)).ratio()
        if r > score:
            best, score = name, r
    return best if score >= 0.78 else None


def resolve_card_name(name):
    """把日志里的卡名（可带分类后缀）解析成卡表目标；解析不了返回 None。"""
    norm = _norm(name)
    if not norm:
        return None
    hits = [t for t in _all_targets() if _norm(t.name) == norm]
    if len(hits) == 1:
        return hits[0]
    # 带分类后缀的日志/标题名：Golden Ore Misc / Tier 4 Dirt Arch / Soft Essence 等
    for cname, suffixes in _CATEGORY_SUFFIXES.items():
        for suffix in sorted(suffixes, key=len, reverse=True):
            ns = _norm(suffix)
            if not ns or not norm.endswith(" " + ns):
                continue
            base = norm[:-(len(ns) + 1)].strip()
            hit = _find_in_category(cname, base)
            if hit is None:
                hit = _fuzzy_in_category(cname, base)
            if hit is not None:
                return hit
    return None


def parse_combine_request(text):
    """解析一条 [card] 规范提示句；只有有效 10/10 且卡名可映射时返回请求。"""
    raw = (text or "").strip()
    if raw.startswith("[card]"):
        raw = raw[len("[card]"):].strip()
    parsed = parse_card_text(raw)
    if not parsed:
        return None
    canon, kind = parsed
    if kind == "got":
        m = _GOT_10_RE.match(canon)
        tier, action, after = "Polychrome", ACTION_IGNITE, "Infernal"
    elif kind == "found":
        m = _FOUND_10_RE.match(canon)
        tier, action, after = "Gilded", ACTION_COMBINE, "Polychrome"
    else:
        return None
    if not m:
        return None
    try:
        progress = int(m.group(2))
    except (TypeError, ValueError):
        return None
    if progress != 10:
        return None
    target = resolve_card_name(m.group(1))
    if target is None:
        return None
    return CombineRequest(target=target, tier=tier, action=action,
                          after_tier=after, progress=progress)


def parse_card_progress(text):
    """从进度 OCR 文本中提取 x/10 的数值；读不出返回 None。"""
    s = text or ""
    # 允许 "4 +/10" 这类数字与 /10 之间的 OCR 噪点
    for m in re.finditer(r"(\d{1,3})\s*[^\d/]{0,3}/\s*10", s):
        digits = m.group(1)
        try:
            n = int(digits)
        except ValueError:
            continue
        if 0 <= n <= 10:
            return n
        # 前导噪声数字（如 19/101 实为 9/10、18/101 实为 8/10）
        for cut in range(1, len(digits)):
            tail = digits[cut:]
            if not tail:
                continue
            try:
                n = int(tail)
            except ValueError:
                continue
            if 0 <= n <= 10:
                return n
    return None


def detect_action_label(text):
    """从详情面板按钮文字识别 Combine / Ignite；识别不出返回 None。"""
    norm = _norm(text)
    if not norm:
        return None
    best, score = None, 0.0
    for action in (ACTION_COMBINE, ACTION_IGNITE):
        target = action.lower()
        for word in norm.split():
            ratio = difflib.SequenceMatcher(None, word, target).ratio()
            if ratio > score:
                best, score = action, ratio
    return best if score >= 0.72 else None


def extract_card_tier(title_text):
    """从详情标题取品阶；取不到返回空字符串。"""
    m = _TIER_RE.search(title_text or "")
    return m.group(1).title() if m else ""


def _title_name_variants(target):
    """目标卡名在详情标题里可能出现的写法（基础名 / 带分类后缀）。"""
    base = _clean_title_noise(target.name)
    out = [base]
    for suffix in _CATEGORY_SUFFIXES.get(target.category, ()):
        out.append(("%s %s" % (base, _norm(suffix))).strip())
    # 去重且保留顺序
    return list(dict.fromkeys(x for x in out if x))


def match_detail_title(title_text, target, expected_tier=None):
    """核对详情标题是否为目标卡（可指定当前品阶）。

    返回 (matched, tier, score)；OCR 读不出或卡名/品阶不符时 matched=False。
    """
    tier = extract_card_tier(title_text)
    if expected_tier and tier != expected_tier:
        return False, tier, 0.0
    cleaned = _clean_title_noise(title_text)
    cleaned = _TIER_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = re.sub(r"\s+card$", "", cleaned).strip()
    variants = _title_name_variants(target)
    if cleaned and not any(re.search(r"\d", v) for v in variants):
        # 无数字卡名的 OCR 偶尔夹入孤立数字（如 Pinguinus 5 Bar Card）
        tokens = [t for t in cleaned.split()
                  if not re.fullmatch(r"\d{1,2}", t)]
        cleaned = " ".join(tokens)
    if not cleaned:
        return False, tier, 0.0
    best = 0.0
    for variant in variants:
        if cleaned == variant:
            best = 1.0
            break
        # 数字必须一致，避免把 Tier 1 Dirt 模糊成 Tier 2 Dirt
        if re.findall(r"\d+", cleaned) != re.findall(r"\d+", variant):
            continue
        best = max(best, difflib.SequenceMatcher(
            None, cleaned, variant).ratio())
    return best >= 0.88, tier, best


def classify_combine_overlay(text, mode="result"):
    """识别合成全屏页的辅助文案；mode=result 查结果页，animation 查动画页。"""
    norm = _norm(text)
    if not norm:
        return None
    toks = norm.split()
    if mode == "result":
        if "anywhere" in toks:
            return "result"
        if any(difflib.SequenceMatcher(None, t, "continue").ratio() >= 0.75
               for t in toks):
            return "result"
        return None
    if any(difflib.SequenceMatcher(None, t, "skip").ratio() >= 0.72
           for t in toks):
        return "animation"
    return None