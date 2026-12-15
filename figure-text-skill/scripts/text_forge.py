#!/usr/bin/env python3
"""Text Forge — deterministic-first workflow for scientific figure text correction
and Chinese/English/bilingual typesetting.

The Skill prefers editable SVG edits (preserve every non-target graphic) and
uses the runtime image generation/editing tool only when the source is raster
or text has been flattened into paths.  It never invents translations: every
target string comes from the case materials or from an Agent-supplied plan.

Only the Python standard library is required.  Optional renderers (Edge,
Chrome, cairosvg, rsvg-convert, Inkscape, ImageMagick) are used only to make
PNG previews; the SVG, labels, checks and result metadata are deterministic.
"""
from __future__ import annotations

import argparse
import copy
import csv
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import unicodedata
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import xml.etree.ElementTree as ET

# Reuse the SVG parsing / evidence / PNG renderer from the author's Series
# Forge library (pure standard library, same directory).
try:
    import svg_support as svg
except Exception as exc:  # pragma: no cover
    raise SystemExit(f"ERROR: cannot import svg_support.py next to text_forge.py: {exc}")

try:  # optional YAML reader; JSON/CSV are always supported
    import yaml as _yaml
except Exception:  # pragma: no cover
    _yaml = None


VERSION = "1.0.0"
PLAN_SCHEMA = "figure-text-plan/1"
RESULT_SCHEMA = "figure-text-result/1"
PROFILE_SCHEMA = "figure-text-profile/1"
LABEL_SCHEMA = "figure-text-label-check/1"
FONT_SCHEMA = "figure-text-font-config/1"

SVG_NS = "http://www.w3.org/2000/svg"
IGNORE_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", "out", "output", "outputs", "work", "workdir"}
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
DOCUMENT_EXTS = {".pdf"}
EDITABLE_EXTS = {".svg"}

# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _decode_text(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16"), "utf-16"
    for enc in ("utf-8", "cp1252", "gb18030", "latin-1"):
        try:
            return data.decode(enc, errors="strict"), enc
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace"), "latin-1-replace"


def _load_json(path: Path) -> Any:
    text, _ = _decode_text(Path(path).read_bytes())
    return json.loads(text)


def _write_json(path: Path, value: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8", newline="\n")


def _write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _resolve(path_value: Any, base_dirs: Sequence[Path]) -> Path | None:
    if path_value is None:
        return None
    p = Path(str(path_value))
    candidates = [p] if p.is_absolute() else [Path(d) / p for d in base_dirs]
    for c in candidates:
        if c.exists():
            return c.resolve()
    return None


def _norm_key(value: Any) -> str:
    return re.sub(r"[\s_\-]+", "", str(value or "")).casefold()


def _nfc(text: Any) -> str:
    return unicodedata.normalize("NFC", "" if text is None else str(text))


def _collapse(text: Any) -> str:
    return re.sub(r"\s+", " ", _nfc(text)).strip()


def _first_number(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", str(value))
    return float(m.group(0)) if m else default


def _parse_size(value: Any, default: float | None = 16.0) -> tuple[float | None, str | None]:
    """Return (numeric size, original string)."""
    if value is None:
        return default, None
    if isinstance(value, (int, float)):
        return float(value), str(value)
    s = str(value).strip()
    n = _first_number(s, None)
    return n, s


def _scalar(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (str, int, float)):
        return _nfc(value)
    return None


def _split_multiline(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            out.extend(_split_multiline(item))
        return out
    s = str(value)
    # Support literal \n and common HTML-like line break spellings found in CSVs.
    s = s.replace("\\n", "\n").replace("\\r\\n", "\n")
    s = re.sub(r"<\s*br\s*/?\s*>", "\n", s, flags=re.I)
    lines = [line.strip() for line in s.splitlines()]
    return [line for line in lines if line]


def _is_cjk_char(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch)
    return (
        0x2E80 <= code <= 0x9FFF
        or 0xAC00 <= code <= 0xD7AF
        or 0xF900 <= code <= 0xFAFF
        or 0xFF00 <= code <= 0xFFEF
    )


def _has_cjk(text: Any) -> bool:
    return any(_is_cjk_char(ch) for ch in str(text or ""))


def _has_latin(text: Any) -> bool:
    return bool(re.search(r"[A-Za-z]", str(text or "")))


def _script_label(text: Any) -> str:
    t = str(text or "")
    cjk = _has_cjk(t)
    latin = _has_latin(t)
    if cjk and latin:
        return "mixed"
    if cjk:
        return "zh"
    if latin:
        return "en"
    return "neutral"


def _char_width_factor(ch: str) -> float:
    if ch in "\t":
        return 2.0
    if ch in "il.,:;!|'` ":
        return 0.29
    if ch in "mwMW@":
        return 0.86
    if ch.isupper():
        return 0.66
    if ch.isdigit():
        return 0.58
    if unicodedata.east_asian_width(ch) in {"W", "F"}:
        return 1.0
    if _is_cjk_char(ch):
        return 1.0
    return 0.55


def _estimate_text_width(text: str, font_size: float, letter_spacing: float = 0.0) -> float:
    return max(0.0, sum(_char_width_factor(ch) for ch in str(text)) * max(0.0, font_size) + max(0, len(str(text)) - 1) * letter_spacing)


def _normalize_language(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        found: list[str] = []
        for item in value:
            lang = _normalize_language(item)
            if lang and lang not in found:
                found.append(lang)
        return found[0] if len(found) == 1 else None
    if isinstance(value, Mapping):
        for key in ("target_language", "language", "lang", "value", "code", "name"):
            if key in value and value.get(key) is not None:
                return _normalize_language(value.get(key))
        return None
    raw = str(value).strip().casefold()
    if not raw:
        return None
    if raw in {"bilingual", "双語", "双语", "中英双语", "中英", "中英双语版", "中英双语版本", "双语版", "双语版本", "zh_en", "en_zh", "zh+en", "en+zh", "zh/en", "en/zh", "both", "中英对照", "中英对照版", "bilingual version"}:
        return "bilingual"
    if raw in {"en", "english", "en-us", "en_us", "en-gb", "英文", "英语", "英文版", "英文版本", "英语版本", "english version", "en version"}:
        return "en"
    if raw in {"zh", "zh-cn", "zh_cn", "zh-hans", "chinese", "中文", "汉语", "中文版", "中文版本", "汉语版本", "chinese version", "zh version"}:
        return "zh"
    if raw in {"source", "preserve", "original", "unchanged", "keep", "原文", "保持原文", "保持原语言", "同原文"}:
        return "source"
    return None


def _detect_language_from_text(text: Any) -> dict[str, Any]:
    """Infer target language only from case task materials, never the prompt language.

    This detector is deliberately conservative.  The public G04 prompt contains
    sentences *about* possible versions, scoring dimensions, the challenge title
    and warnings about prompt language; those are not case requirements.  We
    accept:

    * explicit case-specific target-language fields (``语言：英文``,
      ``target_language: en``, ...), and
    * clear directives in non-meta sentences (``请输出英文版本``,
      ``Output only the requested English version``).

    Generic prose such as "制作中英双语版本时" or a scoring rubric that lists
    "中文、英文或双语" is deliberately ignored.  The case ``target_language``
    field and mapping metadata always outrank this function.
    """
    src = str(text or "")
    if not src.strip():
        return {"language": None, "reason": "no task text"}
    title_like_re = re.compile(r"科研绘图|固定题面|文字修正与中英双语排版|^[#>\s]*标题\b|^task\s+title\b", re.I)
    meta_line_re = re.compile(
        r"评分|评测|题目介绍|参赛者|选手|平台测试|平台会|Harbor|参考执行预算|真实性要求|文件类型|"
        r"提交包|提交目录|公开作品链接|GitHub|Task goals|Constraint|Completion|hidden test|"
        r"The Skill must|For each hidden test case|benchmark|reviewer|审稿|评审|输入材料|"
        r"已给定信息|支持的变化范围|能力边界|环境资源|environment/resources|Skill|生图模型|"
        r"统一技术约定|运行环境资源|实际结果目录",
        re.I,
    )
    neg_re = re.compile(
        r"不要|不得|不能|禁止|不得擅自|擅自|无需|不需要|避免|而非|而不是|不是|"
        r"do not|don't|must not|never|without changing|instead of|rather than",
        re.I,
    )
    enum_re = re.compile(
        r"(?:中文\s*[、,/／]\s*英文(?:\s*[、,/／]|\s*或)\s*双语|英文\s*[、,/／]\s*中文(?:\s*[、,/／]|\s*或)\s*双语|"
        r"Chinese\s*,\s*English\s*,?\s*or\s*bilingual|English\s+or\s+Chinese|中文\s*或\s*英文|英文\s*或\s*中文)",
        re.I,
    )
    direct_re = re.compile(
        r"(?P<key>目标输出语言版本|目标输出语言|目标语言版本|目标语言|输出语言版本|输出语言|语言版本|语言要求|"
        r"target[ _-]?language|output[ _-]?language|language[ _-]?version|"
        r"(?<!源)(?<!原始)(?<!source)(?<!source )(?<!source_)(?<!original )语言|"
        r"(?<!source)(?<!source )(?<!source_)(?<!original )language)"
        r"\s*(?:[:：=]|为|是|is|be)\s*"
        r"(?P<val>中英双语|双语版本|双语版|english(?:\s+version)?|en(?:[-_]us)?|英文版本|英文版|英语|英文|"
        r"中文版本|中文版|中文|汉语|chinese|zh(?:[-_]cn)?|中英|双语|bilingual|source|preserve|原文|原语言|原版)"
        r"(?!\s*(?:[、,/／]|\s*或|\s*or)\s*(?:英文|中文|英语|汉语|english|chinese|双语|bilingual))",
        re.I,
    )
    en_version_re = re.compile(r"(?:英文|英语|english)\s*(?:版本|版|图稿|输出|版式|version|output)", re.I)
    zh_version_re = re.compile(r"(?:中文|汉语|chinese)\s*(?:版本|版|图稿|输出|版式|version|output)", re.I)
    bilingual_re = re.compile(r"中英双语|双语(?:版本|版|图稿|输出|排版)|bilingual", re.I)
    en_only_re = re.compile(r"(?:only|just|solely)\s+(?:the\s+)?(?:requested\s+)?english(?:\s+version)?|english\s+only|英文版?仅|仅(?:使用|输出|保留)?英文|只(?:使用|输出|保留)?英文", re.I)
    zh_only_re = re.compile(r"(?:only|just|solely)\s+(?:the\s+)?(?:requested\s+)?chinese(?:\s+version)?|chinese\s+only|中文版?仅|仅(?:使用|输出|保留)?中文|只(?:使用|输出|保留)?中文", re.I)
    direction_patterns: list[tuple[str, re.Pattern[str]]] = [
        ("en", re.compile(r"(?:中文|汉语|chinese|zh)[^。！？\n]{0,30}?(?:改写|修改|转|翻译|变|改|译)[^。！？\n]{0,12}?(?:成|为|到|至|→|->)\s*(?:英文|英语|english)", re.I)),
        ("zh", re.compile(r"(?:英文|英语|english|en)[^。！？\n]{0,30}?(?:改写|修改|转|翻译|变|改|译)[^。！？\n]{0,12}?(?:成|为|到|至|→|->)\s*(?:中文|汉语|chinese)", re.I)),
        ("en", re.compile(r"(?:翻译|译|改写|转换|译写|render|translate)[^。！？\n]{0,10}?(?:成|为|到|into|to)\s*(?:英文|英语|english)", re.I)),
        ("zh", re.compile(r"(?:翻译|译|改写|转换|译写|render|translate)[^。！？\n]{0,10}?(?:成|为|到|into|to)\s*(?:中文|汉语|chinese)", re.I)),
        ("en", re.compile(r"(?:输出|生成|制作|提供|交付|采用|使用|做成|保持|保留|要求|需要|目标|请|output|produce|provide|generate|write|target|in)\s*(?:为|是|用|使用|英文|英语|english)", re.I)),
        ("zh", re.compile(r"(?:输出|生成|制作|提供|交付|采用|使用|做成|保持|保留|要求|需要|目标|请|output|produce|provide|generate|write|target|in)\s*(?:为|是|用|使用|中文|汉语|chinese)", re.I)),
    ]
    source_re = re.compile(
        r"(?:保持|保留|维持)(?:原有|原来的|现有|原)?语言|不改变(?:原有|原来的|现有|原)?语言|"
        r"保持原文语言|保留原文语言|保持原版|保留原版|不做翻译|不翻译|无需翻译|不需要翻译|"
        r"仅(?:修正|校对|校正|改错)|只(?:修正|校对|校正|改错)|"
        r"keep\s+(?:the\s+)?(?:original|existing)\s+language|preserve\s+(?:the\s+)?(?:original|existing)\s+language|"
        r"no\s+(?:language\s+)?change|no\s+translation",
        re.I,
    )

    def normalize_direct(val: str) -> str | None:
        return _normalize_language(val)

    # Pass 1: explicit case-specific language fields.  These are more reliable
    # than prose and are not filtered by the general-section screen.
    direct_hits: dict[str, list[str]] = {"en": [], "zh": [], "bilingual": [], "source": []}
    for line in src.splitlines():
        if meta_line_re.search(line):
            continue
        for m in direct_re.finditer(line):
            key = m.group("key")
            prefix = line[max(0, m.start() - 12):m.start()]
            if re.search(r"源|原始|source|original", prefix, re.I) and _norm_key(key) in {"语言", "language"}:
                continue
            val = normalize_direct(m.group("val"))
            if val and val in direct_hits:
                direct_hits[val].append(line.strip())
    present = {k: v for k, v in direct_hits.items() if v}
    if present:
        if len(present) == 1:
            lang, hits = next(iter(present.items()))
            return {"language": lang, "reason": f"case task explicitly specifies target language {lang}", "strength": "strong", "hits": hits[:2]}
        return {"language": None, "reason": "task text contains conflicting explicit language requests; confirm the target version", "strength": "weak", "direct_hits": direct_hits}

    # Pass 2: clear directives only.  General challenge/scoring/instruction lines
    # and conditional descriptions are filtered out.
    en_hits: list[str] = []
    zh_hits: list[str] = []
    zh_prose_hits: list[str] = []
    bilingual_hits: list[str] = []
    source_hits: list[str] = []
    title_prefix_removed = False
    for raw_line in src.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # A title prefix followed by a colon may precede an actual requirement.
        if title_like_re.search(line) and re.search(r"[:：]", line):
            line = re.split(r"[:：]", line, maxsplit=1)[1].strip()
            title_prefix_removed = True
        if not line:
            continue
        if meta_line_re.search(line):
            continue
        if title_like_re.search(line):
            continue
        for sentence in re.split(r"[。！？!\n；;]|(?<=[.!?])\s+", line):
            s = sentence.strip().lstrip("#").strip()
            if not s:
                continue
            if re.search(r"是否|whether|评分|评测|scoring", s, re.I):
                continue
            if enum_re.search(s):
                continue
            strong = bool(re.search(
                r"请|本案例|本题案例|该案例|当前案例|本案|本任务|要求|必须|目标语言|目标输出语言|输出语言|语言版本|"
                r"target[ _-]?language|output[ _-]?language|language[ _-]?version|must|should|please|"
                r"The output|This case|The case",
                s, re.I,
            )) or bool(re.match(
                r"^\s*(?:[-*•]\s*)?(?:输出|生成|制作|提供|交付|采用|使用|做成|将|把|保持|保留|"
                r"Output|Generate|Produce|Provide|Deliver|Use|Write|Make|Keep|Maintain|Translate|Convert|Transform)",
                s, re.I,
            ))
            if not strong:
                continue
            # Conditional generic prose is not a case requirement.
            if re.search(r"时|如果|若|\bwhen\b|\bif\b", s, re.I) and not re.search(
                r"请|本案例|必须|目标语言|输出语言|语言版本|target[ _-]?language|output[ _-]?language|language[ _-]?version",
                s, re.I,
            ):
                continue
            # Clause-level analysis keeps "保持英文，不要改成中文" useful while
            # rejecting the negated clause.
            clauses = re.split(r"[，,]", s)
            for ci, clause in enumerate(clauses):
                c = clause.strip()
                if not c:
                    continue
                # Source-preservation clauses are meaningful even though they
                # often contain a negation phrase.
                if source_re.search(c):
                    source_hits.append(s)
                    continue
                if neg_re.search(c):
                    continue
                if bilingual_re.search(c):
                    # "根据中英对照表" is an input description, not a language
                    # requirement; require version/output wording here.
                    if re.search(r"版本|版|图稿|输出|排版|双语|bilingual|version|output", c, re.I):
                        bilingual_hits.append(s)
                for lang, pat in direction_patterns:
                    if pat.search(c):
                        (en_hits if lang == "en" else zh_hits).append(s)
                if en_version_re.search(c):
                    en_hits.append(s)
                if zh_version_re.search(c):
                    zh_hits.append(s)
                if en_only_re.search(c):
                    en_hits.append(s)
                if zh_only_re.search(c):
                    zh_hits.append(s)
                # Phrase such as "目标：英文" without a colon field and without
                # a nearby version word: treat only when the sentence has an
                # explicit direct verb context, never a bare mention.
                if re.search(r"(?:目标|输出|请|采用|使用|用|制作|生成|改写|改为|保持|保留)\s*(?:为|是|用)?\s*(?:英文|英语|english)", c, re.I) and not re.search(r"中英|双语", c, re.I):
                    en_hits.append(s)
                if re.search(r"(?:目标|输出|请|采用|使用|用|制作|生成|改写|改为|保持|保留)\s*(?:为|是|用)?\s*(?:中文|汉语|chinese)", c, re.I) and not re.search(r"中英|双语", c, re.I):
                    zh_hits.append(s)

    def uniq(xs: Sequence[str]) -> list[str]:
        return list(dict.fromkeys(xs))[:3]

    en_hits, zh_hits, bilingual_hits, source_hits = map(uniq, (en_hits, zh_hits, bilingual_hits, source_hits))
    if bilingual_hits:
        if en_hits or zh_hits or source_hits:
            return {
                "language": None,
                "reason": "task text contains a bilingual request plus another language/preservation request; confirm the target version",
                "strength": "weak", "bilingual_hits": bilingual_hits, "en_hits": en_hits, "zh_hits": zh_hits, "source_hits": source_hits,
            }
        return {"language": "bilingual", "reason": "case task requests a bilingual/中英双语 version", "strength": "medium", "bilingual_hits": bilingual_hits}
    if en_hits and zh_hits:
        return {"language": None, "reason": "task text mentions both English and Chinese without a clear target", "strength": "weak", "en_hits": en_hits, "zh_hits": zh_hits}
    if en_hits and source_hits:
        return {"language": "en", "reason": "task text requests English output while preserving source scientific content", "strength": "medium", "hits": en_hits}
    if zh_hits and source_hits:
        return {"language": "zh", "reason": "task text requests Chinese output while preserving source scientific content", "strength": "medium", "hits": zh_hits}
    if en_hits:
        return {"language": "en", "reason": "case task directives require English output", "strength": "medium", "hits": en_hits}
    if zh_hits:
        return {"language": "zh", "reason": "case task directives require Chinese output", "strength": "medium", "hits": zh_hits}
    if source_hits:
        return {"language": "source", "reason": "case task explicitly requests preserving the original language", "strength": "medium", "hits": source_hits}
    return {"language": None, "reason": "no case-specific target language directive found in task text"}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


# ---------------------------------------------------------------------------
# SVG text extraction and geometry
# ---------------------------------------------------------------------------


def _root_namespace(root: ET.Element) -> str:
    tag = getattr(root, "tag", "")
    if isinstance(tag, str) and tag.startswith("{") and "}" in tag:
        return tag[1:].split("}", 1)[0]
    return ""


def _qname(ns: str, local: str) -> str:
    return f"{{{ns}}}{local}" if ns else local


def _svg_parent_map(root: ET.Element) -> dict[ET.Element, ET.Element]:
    return {child: parent for parent in root.iter() for child in list(parent)}


def _ancestor_elements(el: ET.Element, parents: Mapping[ET.Element, ET.Element]) -> list[ET.Element]:
    chain: list[ET.Element] = []
    cur: ET.Element | None = el
    while cur is not None:
        chain.append(cur)
        cur = parents.get(cur)
    chain.reverse()
    return chain


def _element_ctm(el: ET.Element, parents: Mapping[ET.Element, ET.Element]) -> tuple[float, ...]:
    m = getattr(svg, "_IDENTITY", (1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    for node in _ancestor_elements(el, parents):
        t = svg._parse_transform(node.get("transform"))
        m = svg._mat_mul(m, t)
    return m


def _text_xy_from_element(el: ET.Element) -> tuple[float, float, str | None, str | None]:
    x_attr = el.get("x")
    y_attr = el.get("y")
    if not x_attr or not y_attr:
        for child in list(el):
            if svg._local(child.tag) == "tspan":
                if not x_attr:
                    x_attr = child.get("x")
                if not y_attr:
                    y_attr = child.get("y")
            if x_attr and y_attr:
                break
    x = _first_number(x_attr, 0.0) or 0.0
    y = _first_number(y_attr, 0.0) or 0.0
    return x, y, x_attr, y_attr


def _style_lookup(style: Mapping[str, Any], key: str, default: Any = None) -> Any:
    if key in style:
        return style[key]
    value = default
    return value


def _extract_text_info(analysis: Mapping[str, Any]) -> list[dict[str, Any]]:
    root = analysis.get("root")
    if root is None:
        return []
    parents = _svg_parent_map(root)
    records = [r for r in analysis.get("records", []) if r.get("tag") == "text"]
    infos: list[dict[str, Any]] = []
    for index, rec in enumerate(records):
        el = rec["element"]
        raw_text = "".join(el.itertext())
        if not raw_text.strip():
            continue
        style = rec.get("style") or {}
        tag_chain = [svg._local(a.tag) for a in _ancestor_elements(el, parents)]
        hidden = any(tag in {"defs", "marker", "clipPath", "mask", "pattern", "symbol", "metadata", "title", "desc"} for tag in tag_chain)
        # display:none / visibility:hidden on the text element or an ancestor
        for node in _ancestor_elements(el, parents):
            st = node.get("style") or ""
            if re.search(r"(?:^|;)\s*display\s*:\s*none", st, re.I) or node.get("display") == "none":
                hidden = True
                break
        if str(style.get("visibility", "visible")).lower() in {"hidden", "collapse"}:
            hidden = True
        x, y, x_attr, y_attr = _text_xy_from_element(el)
        ctm = _element_ctm(el, parents)
        abs_x, abs_y = svg._pt(ctm, x, y) if len(ctm) == 6 else (x, y)
        fs_num, fs_raw = _parse_size(style.get("font-size") or el.get("font-size"), 16.0)
        font_family = style.get("font-family") or el.get("font-family")
        font_weight = style.get("font-weight") or el.get("font-weight")
        anchor = style.get("text-anchor") or el.get("text-anchor") or "start"
        dom = style.get("dominant-baseline") or el.get("dominant-baseline")
        visible = not hidden
        tspan_children = [c for c in list(el) if svg._local(c.tag) == "tspan"]
        # Estimate visual line count.  A tspan with an explicit y is a new
        # line; a tspan with dy is a new line unless dy is zero.  Multiple
        # inline tspans on the same baseline count as one line.
        if not tspan_children:
            estimated_lines = 1
        else:
            ys = [c.get("y") for c in tspan_children if c.get("y") is not None]
            if len(ys) == len(tspan_children):
                estimated_lines = max(1, len({str(y) for y in ys}))
            else:
                dy_count = 0
                for c in tspan_children:
                    dy = _first_number(c.get("dy"), 0.0) or 0.0
                    if abs(dy) > 1e-9:
                        dy_count += 1
                estimated_lines = 1 + dy_count
        ancestor_ids: list[str] = []
        for node in _ancestor_elements(el, parents):
            if node is el:
                continue
            nid = node.get("id")
            if nid:
                ancestor_ids.append(_nfc(nid))
        info = {
            "index": len(infos),
            "element": el,
            "text": _nfc(raw_text),
            "text_collapsed": _collapse(raw_text),
            "x": x,
            "y": y,
            "abs_x": abs_x,
            "abs_y": abs_y,
            "x_attr": x_attr,
            "y_attr": y_attr,
            "style": dict(style),
            "font_family": font_family,
            "font_size": fs_num,
            "font_size_raw": fs_raw,
            "font_weight": font_weight,
            "text_anchor": anchor,
            "dominant_baseline": dom,
            "id": _nfc(el.get("id") or ""),
            "data_label": _nfc(el.get("data-label") or el.get("data-label-id") or el.get("aria-label") or ""),
            "classes": [str(x) for x in (el.get("class") or "").split() if x],
            "ancestor_ids": ancestor_ids,
            "visible": visible,
            "hidden": hidden,
            "tspan_count": len(tspan_children),
            "has_children": bool(list(el)),
            "line_count": estimated_lines,
            "role": "title" if re.search(r"title|heading", " ".join([_nfc(el.get("id") or ""), _nfc(el.get("class") or "")]), re.I) else "label",
        }
        infos.append(info)
    return infos


def _analyze_svg_texts(path: Path) -> dict[str, Any]:
    analysis = svg.analyze_svg(Path(path), include_records=True)
    infos = _extract_text_info(analysis)
    return {
        "path": str(path),
        "analysis": analysis,
        "root": analysis.get("root"),
        "canvas": analysis.get("canvas", {}),
        "viewBox": analysis.get("viewBox"),
        "texts": infos,
        "error": analysis.get("error"),
    }


def _graphics_signature_root(root: ET.Element) -> str:
    """Canonical signature of everything except <text> elements."""
    def canon(el: ET.Element) -> Any:
        tag = getattr(el, "tag", "")
        if not isinstance(tag, str):
            return None
        if svg._local(tag) == "text":
            return None
        attrs = sorted((str(k), str(v)) for k, v in el.attrib.items())
        # Text/tail outside <text> is ignored for whitespace and comments; only
        # meaningful text in style/desc/etc. is retained.
        own_text = _collapse(el.text) if el.text and el.text.strip() else ""
        kids = []
        for child in list(el):
            c = canon(child)
            if c is not None:
                kids.append(c)
        return [svg._local(tag), attrs, own_text, kids]

    payload = json.dumps(canon(root), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _graphics_signature_file(path: Path) -> str | None:
    try:
        tree = ET.parse(path)
        return _graphics_signature_root(tree.getroot())
    except Exception:
        return None


def _text_signature(infos: Sequence[Mapping[str, Any]]) -> list[str]:
    return [_collapse(i.get("text")) for i in infos]


# ---------------------------------------------------------------------------
# Font hints and language hints
# ---------------------------------------------------------------------------


def _collect_scalar_values(value: Any, max_depth: int = 4, depth: int = 0) -> list[str]:
    if depth > max_depth:
        return []
    if isinstance(value, (str, int, float)):
        return [_nfc(value)]
    if isinstance(value, Mapping):
        out: list[str] = []
        for v in value.values():
            out.extend(_collect_scalar_values(v, max_depth, depth + 1))
        return out
    if isinstance(value, list):
        out = []
        for v in value:
            out.extend(_collect_scalar_values(v, max_depth, depth + 1))
        return out
    return []


def _collect_language_hints(obj: Any, origin: str, depth: int = 0) -> list[dict[str, Any]]:
    hints: list[dict[str, Any]] = []
    if depth > 5:
        return hints
    skip_keys = {
        "labels", "labelmap", "labelmapping", "textmap", "textmapping", "corrections",
        "replacements", "translations", "bilingual", "bilingualtable", "texts", "targets",
        "targetlabels", "labeldata", "terms", "glossary", "entries", "items", "rows",
        "outputcontract", "outputcontractspec", "requiredfields", "requiredfiles",
        "properties", "schema", "inputmanifest",
    }
    if isinstance(obj, Mapping):
        for key, val in obj.items():
            low = _norm_key(key)
            language_keys = {
                "targetlanguage", "outputlanguage", "language", "languageversion", "lang", "locale",
                "targetlang", "outputlang", "langversion", "languageversion", "languageversion",
                "languages", "languageversions", "targetlanguages", "outputlanguages",
                "language_requirement", "requiredlanguage", "languagemode", "versionlanguage",
                "targetlanguageversion", "目标语言", "语言版本", "输出语言", "输出语言版本", "语言",
            }
            if low in {_norm_key(x) for x in language_keys} or ("language" in low and "version" in low) or ("lang" in low and "version" in low):
                lang = _normalize_language(val)
                if lang:
                    hints.append({
                        "origin": origin, "path": str(key), "value": val, "language": lang,
                        "explicit": low in {_norm_key(x) for x in ("target_language", "output_language", "language_version", "target_lang", "output_lang", "lang_version", "targetLanguageVersion", "language_requirement", "required_language", "目标语言", "输出语言", "语言版本")},
                        "depth": depth,
                    })
            if low == "bilingual" and isinstance(val, bool):
                hints.append({"origin": origin, "path": str(key), "value": val, "language": "bilingual" if val else None, "explicit": True, "depth": depth})
            if low in skip_keys:
                continue
            if isinstance(val, (Mapping, list)):
                hints.extend(_collect_language_hints(val, origin, depth + 1))
    elif isinstance(obj, list):
        for item in obj:
            hints.extend(_collect_language_hints(item, origin, depth + 1))
    return hints


def _collect_font_hints_from_obj(obj: Any, origin: str) -> list[dict[str, Any]]:
    hints: list[dict[str, Any]] = []
    if isinstance(obj, Mapping):
        # A direct font object is most useful, but key names can vary.
        keys = {_norm_key(k): (k, v) for k, v in obj.items()}
        def pick(names: Sequence[str]) -> Any:
            for name in names:
                if _norm_key(name) in keys:
                    return keys[_norm_key(name)][1]
            return None
        fam = pick(("font_family", "fontfamily", "family", "typeface", "font", "fonts"))
        size = pick(("font_size", "fontsize", "size", "pt", "px"))
        weight = pick(("font_weight", "fontweight", "weight"))
        zhfam = pick(("zh_family", "zhfont", "zh_font", "chinese_font", "chinese_family", "font_zh", "zh_typeface"))
        enfam = pick(("en_family", "enfont", "en_font", "english_font", "english_family", "font_en", "en_typeface"))
        zhs = pick(("zh_size", "zh_size_px", "chinese_size", "font_size_zh"))
        ens = pick(("en_size", "en_size_px", "english_size", "font_size_en"))
        lh = pick(("line_height", "lineheight", "leading", "line_spacing"))
        if any(x is not None for x in (fam, size, weight, zhfam, enfam, zhs, ens, lh)):
            hints.append({"origin": origin, "font": {"family": fam, "size": size, "weight": weight, "zh_family": zhfam, "en_family": enfam, "zh_size": zhs, "en_size": ens, "line_height": lh}})
        # Language-keyed font subtrees, e.g.
        # {"zh": {"family": "SimSun", "size": 14}, "en": {"family": "Arial", "size": 12}}
        # or {"zh": "SimSun", "en": "Arial"}.
        lang_groups = (
            ("zh", ("zh", "zh_cn", "zh-cn", "zhcn", "chinese", "中文", "中文_字体", "chinese_font", "zh_font")),
            ("en", ("en", "en_us", "en-us", "enus", "english", "英文", "english_font", "en_font")),
        )
        for lang_code, aliases in lang_groups:
            alias_set = {_norm_key(x) for x in aliases}
            for key, val in obj.items():
                if _norm_key(key) not in alias_set:
                    continue
                if isinstance(val, str) and val.strip():
                    hints.append({"origin": f"{origin}.{key}", "font": {f"{lang_code}_family": val.strip()}})
                elif isinstance(val, Mapping):
                    sub_keys = {_norm_key(k): v for k, v in val.items()}
                    def sub_pick(names: Sequence[str]) -> Any:
                        for name in names:
                            if _norm_key(name) in sub_keys:
                                return sub_keys[_norm_key(name)]
                        return None
                    sub_fam = sub_pick(("font_family", "fontfamily", "family", "typeface", "font", "name", "font_name"))
                    sub_size = sub_pick(("font_size", "fontsize", "size", "pt", "px"))
                    sub_weight = sub_pick(("font_weight", "fontweight", "weight"))
                    sub_lh = sub_pick(("line_height", "lineheight", "leading"))
                    if sub_fam is not None or sub_size is not None or sub_weight is not None or sub_lh is not None:
                        hints.append({
                            "origin": f"{origin}.{key}",
                            "font": {
                                f"{lang_code}_family": sub_fam,
                                f"{lang_code}_size": sub_size,
                                "weight": sub_weight if lang_code == "en" else None,
                                "line_height": sub_lh,
                            },
                        })
    if isinstance(obj, Mapping):
        for key, val in obj.items():
            low = _norm_key(key)
            if low in {"font", "fonts", "fontfamily", "fontrequirements", "fontrequirement", "typography", "typeface", "fontspec"}:
                if isinstance(val, Mapping):
                    # Avoid duplicate if the parent was already a font object; recursion handles.
                    hints.extend(_collect_font_hints_from_obj(val, f"{origin}.{key}"))
                else:
                    hints.append({"origin": f"{origin}.{key}", "font": {"family": val}})
            elif isinstance(val, (Mapping, list)) and low not in {"labels", "labelmap", "corrections", "textmap", "translations", "bilingual"}:
                hints.extend(_collect_font_hints_from_obj(val, f"{origin}.{key}"))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            hints.extend(_collect_font_hints_from_obj(item, f"{origin}[{i}]"))
    return hints


# ---------------------------------------------------------------------------
# Label-table parsing (JSON / CSV / TSV / YAML / case.json)
# ---------------------------------------------------------------------------

SOURCE_KEYS = (
    "source", "sourcetext", "src", "old", "oldtext", "from", "original", "originaltext",
    "current", "currenttext", "before", "incorrect", "incorrecttext", "wrong", "wrongtext",
    "misspelled", "inputtext", "原文", "错误", "错误文本", "原标签", "旧文本", "旧", "误写", "标签原文",
    "oldlabel", "old_label", "incorrect_label", "wrong_label", "original_label", "current_label",
    "label_before", "before_label", "from_label", "text_before", "old_value", "orig", "source_label",
    "sourceLabel", "originalText", "oldText", "labelText",
)
TARGET_KEYS = (
    "target", "targettext", "new", "newtext", "to", "correct", "corrected", "correcttext",
    "replacement", "replacewith", "fixed", "after", "right", "correctedtext", "newlabel",
    "正确", "正确文本", "修改", "修改为", "替换", "替换为", "更正", "新文本", "目标文本",
    "newlabel", "new_label", "correct_label", "corrected_label", "target_label", "label_after",
    "after_label", "replacement_label", "new_value", "correct_value", "targetLabel", "correctText",
    "newText", "fixedText", "updated_text", "update_text",
)
ZH_KEYS = (
    "zh", "zhcn", "zhcntext", "zhtext", "chinese", "chinesetext", "cn", "cntext",
    "中文", "中文文本", "zhhans", "中文标签", "zh_label", "zh_label_text", "chinese_label",
    "zhLabel", "zhLabelText", "chineseLabel", "chineseLabelText", "zh-Hans", "zh_CN",
)
EN_KEYS = (
    "en", "enus", "enustext", "entext", "english", "englishtext", "英文", "英文文本",
    "en_label", "en_label_text", "english_label", "engb", "englishlabel",
    "enLabel", "enLabelText", "englishLabel", "englishLabelText", "en-US", "en_GB",
)
ID_KEYS = (
    "id", "labelid", "key", "elementid", "objectid", "object", "targetid", "identifier",
    "labelname", "domid", "svgid", "labelkey", "uuid", "objectname", "labelId", "elementId",
    "objectId", "targetId", "label_id", "element_id", "object_id", "target_id",
)
LABEL_KEYS = ("label", "name", "textid", "targetname", "lab", "label_text")
POSITION_KEYS = ("position", "pos", "center", "location", "anchor", "xy", "coord", "coordinates", "centerxy", "center_xy", "label_position")
BBOX_KEYS = ("bbox", "bounds", "box", "region", "rectangle", "rect", "area", "bounding_box", "boundingBox")
WIDTH_KEYS = ("maxwidth", "width", "w", "availablewidth", "labelwidth", "regionwidth", "boxwidth", "allowedwidth", "maxWidth", "label_width", "max_label_width")
HEIGHT_KEYS = ("maxheight", "height", "h", "availableheight", "regionheight", "boxheight", "allowedheight", "maxHeight", "label_height", "max_label_height")
FONT_FAMILY_KEYS = ("fontfamily", "font", "family", "typeface", "fontname", "fontFamily", "fontName", "font_face")
FONT_SIZE_KEYS = ("fontsize", "size", "fontsz", "pt", "px", "textsize", "fontSize")
FONT_WEIGHT_KEYS = ("fontweight", "weight", "bold", "fontstyle", "style", "fontWeight")
LINE_HEIGHT_KEYS = ("lineheight", "leading", "linespacing", "lineHeight")
FIGURE_KEYS = ("figure", "figureid", "image", "imageid", "file", "filename", "svg", "sourcefile", "sourceimage", "targetimage", "figure_id", "image_id", "source_file", "source_image")
MATCH_KEYS = ("match", "matchmode", "mode", "locate", "locator", "match_mode")
RESERVED_TOP_KEYS = {
    "caseid", "title", "task", "description", "instructions", "language", "languages", "targetlanguage",
    "outputlanguage", "languageversion", "lang", "locale", "bilingual", "font", "fonts", "fontfamily",
    "fontsize", "fontrequirements", "typography", "style", "styles", "outputcontract", "requiredfields",
    "requiredfiles", "schema", "schemaversion", "images", "figures", "sourcefiles", "outputfiles",
    "notes", "notes", "version", "metadata", "inputmanifest", "environment", "readme", "manifest",
}


def _alias_get(mapping: Mapping[str, Any], aliases: Sequence[str]) -> tuple[Any, str | None]:
    index = {_norm_key(k): (k, v) for k, v in mapping.items()}
    for alias in aliases:
        key = _norm_key(alias)
        if key in index:
            return index[key][1], index[key][0]
    return None, None


def _parse_position_value(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        x = _first_number(value.get("x", value.get("cx", value.get("center_x"))), None)
        y = _first_number(value.get("y", value.get("cy", value.get("center_y"))), None)
        w = _first_number(value.get("width", value.get("w")), None)
        h = _first_number(value.get("height", value.get("h")), None)
        if x is None or y is None:
            try:
                arr = value.get("center") or value.get("position")
            except Exception:
                arr = None
            if isinstance(arr, (list, tuple)):
                return _parse_position_value(arr)
        if x is not None and y is not None:
            out = {"x": x, "y": y}
            if w is not None:
                out["width"] = w
            if h is not None:
                out["height"] = h
            return out
        return None
    if isinstance(value, (list, tuple)):
        nums = [_first_number(v, None) for v in value]
        nums = [n for n in nums if n is not None]
        if len(nums) >= 2:
            out = {"x": nums[0], "y": nums[1]}
            if len(nums) >= 4:
                out["width"] = nums[2]
                out["height"] = nums[3]
            return out
    if isinstance(value, str):
        nums = [float(x) for x in re.findall(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", value)]
        if len(nums) >= 2:
            out = {"x": nums[0], "y": nums[1]}
            if len(nums) >= 4:
                out["width"], out["height"] = nums[2], nums[3]
            return out
    return None


def _parse_bbox_value(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        x = _first_number(value.get("x", value.get("xmin", value.get("left"))), None)
        y = _first_number(value.get("y", value.get("ymin", value.get("top"))), None)
        w = _first_number(value.get("width", value.get("w")), None)
        h = _first_number(value.get("height", value.get("h")), None)
        x2 = _first_number(value.get("xmax", value.get("x2", value.get("right"))), None)
        y2 = _first_number(value.get("ymax", value.get("y2", value.get("bottom"))), None)
        if x is not None and y is not None:
            if w is None and x2 is not None:
                w = x2 - x
            if h is None and y2 is not None:
                h = y2 - y
            if w is not None and h is not None:
                return {"x": x, "y": y, "width": w, "height": h}
        return None
    if isinstance(value, (list, tuple)):
        nums = [_first_number(v, None) for v in value]
        nums = [n for n in nums if n is not None]
        if len(nums) == 4:
            return {"x": nums[0], "y": nums[1], "width": nums[2], "height": nums[3]}
        if len(nums) == 2:
            return {"x": nums[0], "y": nums[1]}
        return None
    if isinstance(value, str):
        nums = [float(x) for x in re.findall(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", value)]
        if len(nums) == 4:
            return {"x": nums[0], "y": nums[1], "width": nums[2], "height": nums[3]}
        if len(nums) == 2:
            return {"x": nums[0], "y": nums[1]}
    return None


def _normalize_label_record(rec: Any, origin: str) -> dict[str, Any] | None:
    if not isinstance(rec, Mapping):
        return None
    # A bilingual object nested under a source key can be a dictionary; flatten.
    mapping = dict(rec)
    src_val, src_key = _alias_get(mapping, SOURCE_KEYS)
    tgt_val, tgt_key = _alias_get(mapping, TARGET_KEYS)
    zh_val, zh_key = _alias_get(mapping, ZH_KEYS)
    en_val, en_key = _alias_get(mapping, EN_KEYS)
    label_val, label_key = _alias_get(mapping, LABEL_KEYS)
    id_val, id_key = _alias_get(mapping, ID_KEYS)
    translations, trans_key = _alias_get(mapping, ("translations", "translation", "languages", "lang_texts", "langtexts"))
    if isinstance(translations, Mapping):
        if zh_val is None:
            zh_val, _ = _alias_get(translations, ZH_KEYS)
        if en_val is None:
            en_val, _ = _alias_get(translations, EN_KEYS)
        if tgt_val is None:
            tgt_val, _ = _alias_get(translations, TARGET_KEYS)
    # A target value that is itself a language mapping.
    if isinstance(tgt_val, Mapping):
        if zh_val is None:
            zh_val, _ = _alias_get(tgt_val, ZH_KEYS)
        if en_val is None:
            en_val, _ = _alias_get(tgt_val, EN_KEYS)
        tgt_val = None
    # A source field can be a language map too (rare); keep scalar only.
    if isinstance(src_val, Mapping):
        if zh_val is None:
            zh_val, _ = _alias_get(src_val, ZH_KEYS)
        if en_val is None:
            en_val, _ = _alias_get(src_val, EN_KEYS)
        src_val = None
    src_s = _scalar(src_val)
    tgt_s = _scalar(tgt_val)
    zh_s = _scalar(zh_val)
    en_s = _scalar(en_val)
    label_s = _scalar(label_val)
    id_s = _scalar(id_val)
    if not any(v is not None and str(v).strip() for v in (src_s, tgt_s, zh_s, en_s)):
        return None
    if src_s is None and label_s is not None and tgt_s is None and zh_s is None and en_s is None:
        return None
    # If there is a label value but no id/source, remember it as both a hint and
    # a possible source/ID; the matcher tries text and IDs.
    if src_s is None and label_s is not None and (tgt_s is not None or zh_s is not None or en_s is not None):
        src_s = label_s
        if id_s is None:
            id_s = label_s
    if tgt_s is None and label_s is not None and src_s is None:
        src_s = label_s
    entry: dict[str, Any] = {
        "origin": origin,
        "source": src_s,
        "target": tgt_s,
        "zh": zh_s,
        "en": en_s,
        "id": id_s,
        "label_name": label_s,
    }
    # Search/position hints (used to locate the source text, not as a new position).
    for keys, key_name in ((POSITION_KEYS, "position"), (BBOX_KEYS, "bbox")):
        val, _ = _alias_get(mapping, keys)
        if key_name == "position":
            pos = _parse_position_value(val)
        else:
            pos = _parse_bbox_value(val)
        if pos:
            entry[key_name] = pos
    width, _ = _alias_get(mapping, WIDTH_KEYS)
    height, _ = _alias_get(mapping, HEIGHT_KEYS)
    if width is not None and _first_number(width, None) is not None:
        entry["max_width"] = _first_number(width, None)
    if height is not None and _first_number(height, None) is not None:
        entry["max_height"] = _first_number(height, None)
    # If bbox / position provided width, use it for layout constraints.  This is
    # a conservative hint only; the Agent can override.
    for key in ("bbox", "position"):
        box = entry.get(key)
        if isinstance(box, Mapping):
            if "width" in box and "max_width" not in entry:
                entry["max_width"] = box.get("width")
            if "height" in box and "max_height" not in entry:
                entry["max_height"] = box.get("height")
    family, _ = _alias_get(mapping, FONT_FAMILY_KEYS)
    size, _ = _alias_get(mapping, FONT_SIZE_KEYS)
    weight, _ = _alias_get(mapping, FONT_WEIGHT_KEYS)
    lineh, _ = _alias_get(mapping, LINE_HEIGHT_KEYS)
    if family is not None and _scalar(family):
        entry["font_family"] = _scalar(family)
    if size is not None and _first_number(size, None) is not None:
        entry["font_size"] = _first_number(size, None)
        entry["font_size_raw"] = str(size)
    if weight is not None and _scalar(weight):
        entry["font_weight"] = _scalar(weight)
    if lineh is not None and _first_number(lineh, None) is not None:
        entry["line_height"] = _first_number(lineh, None)
    fig, _ = _alias_get(mapping, FIGURE_KEYS)
    if fig is not None and _scalar(fig):
        entry["figure"] = _scalar(fig)
    match, _ = _alias_get(mapping, MATCH_KEYS)
    if match is not None and _scalar(match):
        entry["match"] = _scalar(match)
    lang, _ = _alias_get(mapping, ("language", "lang", "target_language", "output_language", "target_lang", "output_lang", "language_version", "lang_version"))
    if lang is not None and _scalar(lang):
        entry["language"] = _scalar(lang)
    # Copy a few explicit layout keys.
    for key in ("x", "y", "target_x", "target_y", "new_x", "new_y", "text_anchor", "anchor", "dominant_baseline", "order", "language_order", "line_breaks", "preserve_inline"):
        val, _ = _alias_get(mapping, (key,))
        if val is not None and _scalar(val):
            entry[key] = val
    entry["_raw"] = dict(mapping)
    return entry


def _entries_from_mapping_object(obj: Mapping[str, Any], origin: str) -> list[dict[str, Any]]:
    """Interpret a source -> target/translation mapping."""
    entries: list[dict[str, Any]] = []
    for k, v in obj.items():
        if _norm_key(k) in RESERVED_TOP_KEYS:
            continue
        source = _scalar(k)
        if not source or not source.strip():
            continue
        if isinstance(v, Mapping):
            rec = dict(v)
            if not any(_norm_key(kk) in {_norm_key(x) for x in SOURCE_KEYS} for kk in rec):
                rec["source"] = source
            entry = _normalize_label_record(rec, origin)
        elif isinstance(v, (str, int, float)):
            entry = _normalize_label_record({"source": source, "target": _scalar(v)}, origin)
        else:
            entry = None
        if entry:
            entries.append(entry)
    return entries


def _container_keys() -> set[str]:
    return {
        "labels", "labelmap", "labelmapping", "textmap", "textmapping", "textcorrections",
        "corrections", "correction", "replacements", "replacement", "translations", "translation",
        "bilingual", "bilingualtable", "textfixes", "fixes", "errors", "typos", "errata",
        "texts", "targets", "targetlabels", "labeldata", "bilingualterms", "terms", "glossary",
        "languageversions", "textupdates", "textrevisions", "textchanges",
    }


def _walk_for_label_entries(obj: Any, origin: str, container: str | None = None, filename_labelish: bool = False, depth: int = 0) -> tuple[list[dict[str, Any]], str | None]:
    """Recursively find label entries in a JSON object.  Returns (entries, detected_language)."""
    entries: list[dict[str, Any]] = []
    detected_lang: str | None = None
    if depth > 8:
        return entries, detected_lang
    if isinstance(obj, list):
        for item in obj:
            sub, lang = _walk_for_label_entries(item, origin, container, filename_labelish, depth + 1)
            entries.extend(sub)
            detected_lang = detected_lang or lang
        return entries, detected_lang
    if not isinstance(obj, Mapping):
        return entries, detected_lang
    # An explicit language at this level (not per-label) is a useful hint.
    for lk in ("target_language", "output_language", "language", "languages", "language_version", "languageVersion", "target_lang", "output_lang", "lang_version", "lang", "locale"):
        val, _ = _alias_get(obj, (lk,))
        if val is not None:
            lang = _normalize_language(val)
            if lang:
                detected_lang = detected_lang or lang
    # A record itself.
    if container is not None or any(_norm_key(k) in {_norm_key(x) for x in TARGET_KEYS + ZH_KEYS + EN_KEYS} for k in obj.keys()):
        rec = _normalize_label_record(obj, origin)
        if rec:
            entries.append(rec)
            return entries, detected_lang
    # Known label containers.
    for key, value in obj.items():
        low = _norm_key(key)
        if low in _container_keys():
            if isinstance(value, Mapping):
                # Could be label->target/lang mapping or a single record.
                rec = _normalize_label_record(value, f"{origin}.{key}")
                if rec and (rec.get("source") is None and rec.get("id") is None):
                    # not useful alone; proceed to source->target interpretation
                    pass
                sub = _entries_from_mapping_object(value, f"{origin}.{key}")
                if sub:
                    entries.extend(sub)
                else:
                    sub2, lang2 = _walk_for_label_entries(value, f"{origin}.{key}", low, filename_labelish, depth + 1)
                    entries.extend(sub2)
                    detected_lang = detected_lang or lang2
            elif isinstance(value, list):
                sub, lang = _walk_for_label_entries(value, f"{origin}.{key}", low, filename_labelish, depth + 1)
                entries.extend(sub)
                detected_lang = detected_lang or lang
        if isinstance(value, (Mapping, list)) and low not in _container_keys() and low not in RESERVED_TOP_KEYS and depth < 3:
            sub, lang = _walk_for_label_entries(value, f"{origin}.{key}", None, filename_labelish, depth + 1)
            entries.extend(sub)
            detected_lang = detected_lang or lang
    # If a file is explicitly label-ish and the mapping is flat, treat it as a
    # source->target table when no entries were found structurally.
    if not entries and filename_labelish and container is None:
        candidate = _entries_from_mapping_object(obj, origin)
        if candidate:
            entries.extend(candidate)
    return entries, detected_lang


def _parse_csv_rows(path: Path) -> tuple[list[str], list[list[str]], str]:
    data = Path(path).read_bytes()
    text, enc = _decode_text(data)
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return [], [], enc
    # Pick the delimiter with the most consistent nonempty column count.
    best_delim = ","
    best_score = (-1, -1)
    for delim in (",", "\t", ";", "|"):
        try:
            rows = list(csv.reader(lines[:50], delimiter=delim))
        except Exception:
            continue
        if not rows:
            continue
        widths = [len(r) for r in rows if any(c.strip() for c in r)]
        if not widths:
            continue
        mode = max(set(widths), key=widths.count)
        score = (widths.count(mode), mode)
        if score > best_score:
            best_score, best_delim = score, delim
    rows = list(csv.reader(lines, delimiter=best_delim))
    rows = [[(_nfc(c) if i > 0 else _nfc(c).lstrip("\ufeff")) for i, c in enumerate(r)] for r in rows]
    headers = [str(h).strip() for h in rows[0]] if rows else []
    return headers, rows, enc


def _looks_like_label_header(headers: Sequence[str]) -> bool:
    known = {_norm_key(x) for x in SOURCE_KEYS + TARGET_KEYS + ZH_KEYS + EN_KEYS + ID_KEYS + LABEL_KEYS + POSITION_KEYS + BBOX_KEYS}
    return any(_norm_key(h) in known for h in headers)


def _entries_from_csv(path: Path, origin: str) -> list[dict[str, Any]]:
    headers, rows, _ = _parse_csv_rows(path)
    if not rows:
        return []
    if not headers:
        return []
    use_header = _looks_like_label_header(headers)
    if not use_header:
        # Assume two-column source,target only when the file name is label-ish.
        low_name = Path(path).stem.casefold()
        if not re.search(r"label|correct|translat|text|term|bilingual|error|typo|fix", low_name):
            return []
        data_rows = rows
        headers = ["source", "target"] + [f"col{i+3}" for i in range(max(0, max(len(r) for r in data_rows) - 2))]
    else:
        data_rows = rows[1:]
    entries: list[dict[str, Any]] = []
    for row in data_rows:
        if not any(str(c).strip() for c in row):
            continue
        rec = {headers[i] if i < len(headers) else f"col{i+1}": row[i] if i < len(row) else "" for i in range(max(len(headers), len(row)))}
        entry = _normalize_label_record(rec, origin)
        if entry:
            entries.append(entry)
    return entries


def _candidate_kind_from_name(path: Path) -> str:
    stem = path.stem.casefold()
    if re.search(r"term|glossary|terminolog", stem):
        return "terms"
    if re.search(r"bilingual|translation|label|text|correct|spell|text_map|text-fix|errata|typo|language", stem):
        return "labels"
    return "labels"


def _dedupe_entries(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str, str, str, str, str]] = set()
    out = []
    for e in entries:
        key = tuple(str(e.get(k) or "") for k in ("id", "source", "target", "zh", "en", "position"))
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(e))
    return out


def _labels_look_like_terms(entries: Sequence[Mapping[str, Any]]) -> bool:
    if not entries:
        return False
    if not all(e.get("source") and e.get("target") for e in entries):
        return False
    if any(e.get("zh") or e.get("en") or e.get("id") or e.get("position") or e.get("bbox") for e in entries):
        return False
    # Short source strings are usually terms; very long sentences are labels.
    lengths = [len(str(e.get("source") or "")) for e in entries]
    return max(lengths) <= 60 and sum(lengths) / len(lengths) <= 32


# ---------------------------------------------------------------------------
# Output-contract discovery
# ---------------------------------------------------------------------------

CONTRACT_FILE_KEYS = {
    "required_files", "required_outputs", "output_files", "artifacts", "deliverables",
    "files", "required_artifacts", "output_artifacts", "filenames", "expected_outputs",
    "outputs",
}
CONTRACT_FIELD_KEYS = {
    "required_fields", "result_fields", "top_level_fields", "fields", "required_keys",
    "required_json_keys", "required_result_fields", "result_keys", "json_keys",
    "required_sections",
}


def _contract_looks_like_file(value: Any) -> bool:
    text = str(value or "").strip()
    if not text or "\n" in text or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", text):
        return False
    return bool(re.search(r"\.[A-Za-z0-9]{1,8}$", text)) or "/" in text or "\\" in text


def required_contract_fields(contract: Any) -> list[str]:
    names: list[str] = []

    def add_names(value: Any) -> None:
        if isinstance(value, str):
            names.append(value)
        elif isinstance(value, Mapping):
            names.extend(str(k) for k in value.keys())
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, Mapping):
                    nm = item.get("name") or item.get("field") or item.get("key")
                    if nm:
                        names.append(str(nm))
                elif isinstance(item, str):
                    names.append(item)

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(node, Mapping):
            for key, value in node.items():
                low = _norm_key(key)
                if low in {_norm_key(x) for x in CONTRACT_FIELD_KEYS}:
                    add_names(value)
                    continue
                if low == "properties" and isinstance(value, Mapping):
                    names.extend(str(k) for k in value.keys())
                    continue
                if low == "required" and isinstance(value, (list, tuple)):
                    if not any(_contract_looks_like_file(x) for x in value if isinstance(x, str)):
                        add_names(value)
                    continue
                if isinstance(value, (Mapping, list, tuple)):
                    walk(value, depth + 1)
        elif isinstance(node, (list, tuple)):
            for child in node:
                walk(child, depth + 1)

    if isinstance(contract, Mapping) or isinstance(contract, (list, tuple)):
        walk(contract)
    return list(dict.fromkeys(n for n in (str(x).strip() for x in names) if n))


def required_contract_files(contract: Any) -> list[str]:
    names: list[str] = []

    def collect(value: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(value, str):
            names.append(value)
        elif isinstance(value, Mapping):
            for key, child in value.items():
                if _contract_looks_like_file(key):
                    names.append(str(key))
                collect(child, depth + 1)
        elif isinstance(value, (list, tuple)):
            for child in value:
                collect(child, depth + 1)

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(node, Mapping):
            for key, value in node.items():
                low = _norm_key(key)
                if low in {_norm_key(x) for x in CONTRACT_FILE_KEYS}:
                    collect(value)
                if isinstance(value, (Mapping, list, tuple)):
                    walk(value, depth + 1)
        elif isinstance(node, (list, tuple)):
            for child in node:
                walk(child, depth + 1)

    walk(contract)
    out: list[str] = []
    for name in names:
        s = str(name).strip()
        if not s or not _contract_looks_like_file(s):
            continue
        p = Path(s)
        if p.is_absolute() or ".." in p.parts:
            continue
        if s not in out:
            out.append(s)
    return out


def _resolve_contract_value(value: Any, base_dirs: Sequence[Path]) -> Any:
    if isinstance(value, str):
        p = Path(value)
        for base in base_dirs:
            trial = p if p.is_absolute() else base / p
            if trial.exists() and trial.is_file():
                try:
                    obj = _load_json(trial)
                except Exception:
                    continue
                if isinstance(obj, Mapping):
                    return obj
        return value
    if isinstance(value, Mapping) and set(value.keys()) <= {"path", "file", "filename"}:
        for key in ("path", "file", "filename"):
            if isinstance(value.get(key), str):
                res = _resolve_contract_value(value[key], base_dirs)
                if isinstance(res, Mapping):
                    return res
    return value


def find_contract(case_data: Any, plan: Mapping[str, Any], base_dirs: Sequence[Path]) -> Any:
    if isinstance(plan, Mapping):
        if plan.get("output_contract") is not None:
            return _resolve_contract_value(plan.get("output_contract"), base_dirs)
        if plan.get("output_contract_path") is not None:
            return _resolve_contract_value(plan.get("output_contract_path"), base_dirs)
    if isinstance(case_data, Mapping):
        if "output_contract" in case_data:
            return _resolve_contract_value(case_data["output_contract"], base_dirs)
        if "output_contract_path" in case_data:
            return _resolve_contract_value(case_data["output_contract_path"], base_dirs)
        # recursive search for output_contract / output-contract / contract keys
        def walk(node: Any, depth: int = 0) -> Any:
            if depth > 6:
                return None
            if isinstance(node, Mapping):
                for key, value in node.items():
                    low = _norm_key(key)
                    if low in {"outputcontract", "outputcontractspec", "contract"} or low.endswith("outputcontract"):
                        resolved = _resolve_contract_value(value, base_dirs)
                        if isinstance(resolved, Mapping):
                            return resolved
                    if isinstance(value, (Mapping, list)):
                        found = walk(value, depth + 1)
                        if found is not None:
                            return found
            elif isinstance(node, (list, tuple)):
                for item in node:
                    found = walk(item, depth + 1)
                    if found is not None:
                        return found
            return None
        found = walk(case_data)
        if isinstance(found, Mapping):
            return found
    # A separately supplied JSON contract file.
    candidates: list[Any] = []
    for base in base_dirs:
        if not isinstance(base, Path) or not base.exists():
            continue
        for p in sorted(base.glob("*.json")):
            low = p.name.casefold()
            if "contract" not in low or any(w in low for w in ("template", "example", "synth")):
                continue
            try:
                obj = _load_json(p)
            except Exception:
                continue
            if isinstance(obj, Mapping) and any(k in obj for k in ("required_fields", "required_files", "fields", "properties")):
                candidates.append(obj)
    if len(candidates) == 1:
        return candidates[0]
    return None


# ---------------------------------------------------------------------------
# Input discovery and profile
# ---------------------------------------------------------------------------


def _case_path_and_dir(case_path: Path) -> tuple[Path, Path, dict[str, Any]]:
    case_path = Path(case_path).expanduser().resolve()
    if case_path.is_dir():
        candidate = case_path / "case.json"
        if candidate.exists():
            case_path = candidate
        else:
            case_path = case_path / "_case_path_missing.json"
    case_data: dict[str, Any] = {}
    if case_path.exists() and case_path.suffix.lower() == ".json":
        try:
            loaded = _load_json(case_path)
            if isinstance(loaded, Mapping):
                case_data = dict(loaded)
        except Exception:
            case_data = {}
    return case_path, case_path.parent, case_data


def _input_files(case_dir: Path) -> list[Path]:
    if not case_dir.exists():
        return []
    out: list[Path] = []
    for p in sorted(case_dir.rglob("*")):
        if not p.is_file():
            continue
        try:
            rel = p.relative_to(case_dir)
        except Exception:
            continue
        if any(part in IGNORE_DIRS for part in rel.parts[:-1]):
            continue
        if any(part.startswith(".") for part in rel.parts[:-1]):
            continue
        out.append(p)
    return out


def _read_text_file(path: Path, limit: int = 240_000) -> str:
    try:
        data = Path(path).read_bytes()
    except Exception:
        return ""
    text, _ = _decode_text(data[:limit])
    return text


def _default_instruction_texts(case_data: Mapping[str, Any], case_dir: Path) -> tuple[str, list[str]]:
    chunks: list[str] = []
    sources: list[str] = []
    for key in ("task", "task_text", "task_text_zh", "prompt", "instruction", "instructions", "description", "goal", "scenario", "requirements"):
        val = case_data.get(key)
        if val is None:
            continue
        if isinstance(val, str):
            chunks.append(val)
            sources.append(f"case.json:{key}")
        elif isinstance(val, (list, tuple)):
            texts = [x for x in val if isinstance(x, str)]
            if texts:
                chunks.append("\n".join(texts))
                sources.append(f"case.json:{key}")
    candidate_files = [
        "task.md", "task.txt", "task.json", "instruction.md", "instruction.txt",
        "instructions.md", "instructions.txt", "prompt.md", "prompt.txt",
    ]
    for name in candidate_files:
        p = case_dir / name
        if p.exists():
            text = _read_text_file(p)
            if text:
                chunks.append(text)
                sources.append(name)
    # Only fall back to README when no explicit task material exists.
    if not chunks:
        for name in ("README.md", "readme.md", "README.txt"):
            p = case_dir / name
            if p.exists():
                text = _read_text_file(p)
                if text:
                    chunks.append(text)
                    sources.append(name)
    return "\n\n".join(chunks), sources


def _case_id(case_data: Mapping[str, Any], manifest: Any, case_path: Path) -> str:
    for key in ("case_id", "caseId", "caseID", "id", "task_id", "taskId"):
        val = case_data.get(key)
        if isinstance(val, (str, int)) and str(val).strip():
            return str(val).strip()
    if isinstance(manifest, Mapping):
        for key in ("case_id", "caseId", "id"):
            if isinstance(manifest.get(key), (str, int)):
                return str(manifest[key])
    text = "\n".join(str(case_data.get(k) or "") for k in ("task", "task_text", "description", "title"))
    m = re.search(r"(?:case[_ ]?id|案例编号|案例)\s*[:：]?\s*([A-Za-z0-9_.-]+)", text, re.I)
    if m:
        return m.group(1)
    return case_path.parent.name


def _find_manifest(files: Sequence[Path]) -> tuple[Any, Path | None]:
    for p in files:
        if p.name.casefold() in {"input_manifest.json", "manifest.json"}:
            try:
                obj = _load_json(p)
                return obj, p
            except Exception:
                continue
    return None, None


def _manifest_files(manifest: Any) -> list[str]:
    out: list[str] = []
    if isinstance(manifest, Mapping):
        for key, value in manifest.items():
            if _norm_key(key) in {"files", "inputs", "inputfiles", "resources", "artifacts"}:
                if isinstance(value, list):
                    for item in value:
                        if isinstance(item, str):
                            out.append(item)
                        elif isinstance(item, Mapping):
                            for kk in ("path", "file", "name", "filename"):
                                if isinstance(item.get(kk), str):
                                    out.append(item[kk]); break
                elif isinstance(value, Mapping):
                    out.extend(str(k) for k in value.keys())
    elif isinstance(manifest, list):
        for item in manifest:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, Mapping):
                for kk in ("path", "file", "name", "filename"):
                    if isinstance(item.get(kk), str):
                        out.append(item[kk]); break
    return out


def _read_manifest_files(manifest: Any, manifest_path: Path | None, case_dir: Path) -> list[str]:
    """Read files named in the manifest so we can detect figure roles if present."""
    out: list[str] = []
    if not manifest_path or not isinstance(manifest, Mapping):
        return out
    # Common manifest shapes are handled by _manifest_files for names only; we
    # also resolve paths for later role inspection.
    for name in _manifest_files(manifest):
        p = Path(name)
        candidates = [p] if p.is_absolute() else [case_dir / p, manifest_path.parent / p]
        for c in candidates:
            if c.exists() and c.is_file():
                if c.as_posix() not in out:
                    out.append(c.resolve().as_posix())
                break
    return out


def _file_rel(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except Exception:
        return path.name


def _filename_language_hint(name: str) -> str | None:
    stem = Path(name).stem.casefold()
    if re.search(r"(?:^|[_\-. ])(bilingual|zh[_-]?en|en[_-]?zh)(?:$|[_\-. ])", stem):
        return "bilingual"
    m_zh = re.search(r"(?:^|[_\-. ])(zh|zhcn|zh_cn|cntext|chinese|中文)(?:$|[_\-. ])", stem)
    m_en = re.search(r"(?:^|[_\-. ])(en|enus|en_us|english|英文)(?:$|[_\-. ])", stem)
    if m_zh and not m_en:
        return "zh"
    if m_en and not m_zh:
        return "en"
    return None


def _labelish_name(name: str) -> bool:
    stem = Path(name).stem.casefold()
    return bool(re.search(r"label|correction|correct|translat|text[_-]?map|bilingual|glossar|term|errata|typo|text[_-]?fix|text[_-]?change|language", stem))


def _terms_name(name: str) -> bool:
    return bool(re.search(r"term|glossary|terminolog", Path(name).stem.casefold()))


def _candidate_score(cand: Mapping[str, Any]) -> float:
    score = 0.0
    origin = str(cand.get("origin") or "")
    name = Path(origin.split(":", 1)[-1]).name.casefold()
    if "case.json" in name:
        score += 6
    if _labelish_name(name):
        score += 9
    if _terms_name(name):
        score += 1
    if cand.get("kind") == "labels":
        score += 4
    else:
        score += 0.5
    entries = cand.get("entries") or []
    score += min(5.0, len(entries) * 0.35)
    src = sum(1 for e in entries if e.get("source"))
    tgt = sum(1 for e in entries if e.get("target"))
    zh = sum(1 for e in entries if e.get("zh"))
    en = sum(1 for e in entries if e.get("en"))
    ids = sum(1 for e in entries if e.get("id"))
    positions = sum(1 for e in entries if e.get("position") or e.get("bbox"))
    score += min(2.0, src / max(1, len(entries)) * 2)
    score += min(2.0, tgt / max(1, len(entries)) * 2)
    score += min(1.5, (zh + en) / max(1, len(entries)) * 2)
    score += min(1.0, (ids + positions) / max(1, len(entries)) * 1.2)
    if not entries:
        score -= 20
    return round(score, 3)


def _candidate_language_fit(cand: Mapping[str, Any], language: str) -> float:
    entries = cand.get("entries") or []
    if not entries:
        return -100.0
    n = len(entries)
    src = sum(1 for e in entries if e.get("source"))
    target = sum(1 for e in entries if e.get("target"))
    zh = sum(1 for e in entries if e.get("zh"))
    en = sum(1 for e in entries if e.get("en"))
    ids = sum(1 for e in entries if e.get("id"))
    if language == "bilingual":
        both = sum(1 for e in entries if e.get("zh") and e.get("en"))
        likely_both_target = sum(1 for e in entries if isinstance(e.get("target"), str) and _has_cjk(e.get("target")) and _has_latin(e.get("target")))
        return min(4.0, both / n * 4) + min(2.0, likely_both_target / n * 2) + (1.0 if (src + ids) / n >= 0.5 else 0.0)
    if language in {"en", "zh"}:
        field = en if language == "en" else zh
        return min(4.0, field / n * 4) + min(1.0, target / n * 1) + min(1.0, (src + ids) / n * 1)
    # source/correction mode favors target/from→to tables
    return min(3.0, target / n * 3) + min(1.0, (src + ids) / n * 1)


def _load_structured(path: Path) -> Any:
    suffix = path.suffix.lower()
    try:
        if suffix in {".json"}:
            return _load_json(path)
        if suffix in {".yaml", ".yml"} and _yaml is not None:
            text, _ = _decode_text(path.read_bytes())
            return _yaml.safe_load(text)
        if suffix in {".csv", ".tsv", ".psv", ".txt"}:
            return None
    except Exception:
        return None
    return None


def _label_candidates(files: Sequence[Path], case_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    labels: list[dict[str, Any]] = []
    terms: list[dict[str, Any]] = []
    language_hints: list[dict[str, Any]] = []
    for p in files:
        rel = _file_rel(p, case_dir)
        name_low = p.name.casefold()
        if name_low in {"input_manifest.json", "manifest.json", "result.json", "verification.json"}:
            continue
        if re.search(r"output[_-]?contract|contract\.json$", name_low):
            continue
        suffix = p.suffix.lower()
        entries: list[dict[str, Any]] = []
        kind = "labels"
        detected_lang: str | None = None
        source_text = ""
        if suffix in {".json", ".yaml", ".yml"}:
            obj = _load_structured(p)
            if obj is None:
                continue
            if isinstance(obj, (list, Mapping)):
                lang_hints = _collect_language_hints(obj, rel)
                language_hints.extend(lang_hints)
                entries, detected_lang = _walk_for_label_entries(obj, rel, None, _labelish_name(p.name), 0)
                entries = _dedupe_entries(entries)
                if entries:
                    if _terms_name(p.name) and all(e.get("source") and e.get("target") for e in entries) and not any(e.get("zh") or e.get("en") or e.get("id") or e.get("position") for e in entries):
                        kind = "terms"
                    elif _terms_name(p.name) and not any(e.get("target") or e.get("zh") or e.get("en") for e in entries):
                        kind = "terms"
                    elif not _labelish_name(p.name) and _labels_look_like_terms(entries):
                        kind = "terms"
                    else:
                        kind = "labels"
                    cand = {
                        "id": f"file:{rel}",
                        "origin": rel,
                        "kind": kind,
                        "entries": entries,
                        "count": len(entries),
                        "detected_language": detected_lang,
                        "source_file": str(p.resolve()),
                    }
                    cand["score"] = _candidate_score(cand)
                    (terms if kind == "terms" else labels).append(cand)
        elif suffix in {".csv", ".tsv", ".psv"}:
            entries = _dedupe_entries(_entries_from_csv(p, rel))
            if entries:
                if _terms_name(p.name) and all(e.get("source") and e.get("target") for e in entries) and not any(e.get("zh") or e.get("en") for e in entries):
                    kind = "terms"
                elif not _labelish_name(p.name) and _labels_look_like_terms(entries):
                    kind = "terms"
                else:
                    kind = "labels"
                cand = {
                    "id": f"file:{rel}",
                    "origin": rel,
                    "kind": kind,
                    "entries": entries,
                    "count": len(entries),
                    "detected_language": None,
                    "source_file": str(p.resolve()),
                }
                cand["score"] = _candidate_score(cand)
                (terms if kind == "terms" else labels).append(cand)
            # CSV label tables sometimes carry a language column; use it as evidence.
            headers, rows, _ = _parse_csv_rows(p)
            for header, row in zip(headers, rows):
                if _norm_key(header) in {"language", "targetlanguage", "outputlanguage", "lang", "locale"}:
                    for cell in row:
                        lang = _normalize_language(cell)
                        if lang:
                            language_hints.append({"origin": rel, "path": header, "value": cell, "language": lang, "explicit": True, "depth": 1})
                            break
    # Rank; retain all candidates so the Agent can inspect alternates.
    for c in labels + terms:
        c["languages"] = {
            "zh": sum(1 for e in c.get("entries", []) if e.get("zh")),
            "en": sum(1 for e in c.get("entries", []) if e.get("en")),
            "target": sum(1 for e in c.get("entries", []) if e.get("target")),
            "source": sum(1 for e in c.get("entries", []) if e.get("source")),
        }
    labels.sort(key=lambda c: (-c.get("score", 0), c.get("origin", "")))
    terms.sort(key=lambda c: (-c.get("score", 0), c.get("origin", "")))
    return labels, terms, language_hints


def _font_candidates(files: Sequence[Path], case_data: Mapping[str, Any], task_text: str, case_dir: Path) -> list[dict[str, Any]]:
    hints: list[dict[str, Any]] = []
    hints.extend(_collect_font_hints_from_obj(case_data, "case.json"))
    for p in files:
        stem = p.stem.casefold()
        if not re.search(r"font|typograph|typeface|style", stem):
            continue
        obj = _load_structured(p)
        if obj is not None:
            hints.extend(_collect_font_hints_from_obj(obj, _file_rel(p, case_dir)))
    # A few explicit textual patterns are useful when no structured font file exists.
    text = str(task_text or "")
    family_patterns = [
        r"(?i)(?:font(?:[- ]?family)?|字体|字形)\s*[:：=]\s*([A-Za-z0-9][A-Za-z0-9 _,\-]{1,80})",
    ]
    found_family = None
    for pat in family_patterns:
        m = re.search(pat, text)
        if m:
            found_family = m.group(1).strip().strip("。.;；,，")
            break
    size_m = re.search(r"(?i)(?:font[- ]?size|字号)\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*(px|pt)?", text)
    if found_family or size_m:
        hints.append({
            "origin": "task_text",
            "font": {
                "family": found_family,
                "size": size_m.group(1) if size_m else None,
                "size_unit": size_m.group(2) if size_m else None,
            },
            "text_derived": True,
        })
    # Normalize hinted font objects and dedupe.
    out: list[dict[str, Any]] = []
    for h in hints:
        font = h.get("font") if isinstance(h, Mapping) else None
        if not isinstance(font, Mapping):
            continue
        clean: dict[str, Any] = {}
        for key in ("family", "size", "weight", "zh_family", "en_family", "zh_size", "en_size", "line_height"):
            val = font.get(key)
            if val is not None and not isinstance(val, (Mapping, list)):
                clean[key] = val
        # language-mapped family/size fields
        for key in ("family", "size"):
            val = font.get(key)
            if isinstance(val, Mapping):
                for lang_key in ("zh", "zh_cn", "zh-cn", "chinese", "en", "en_us", "en-us", "english"):
                    if val.get(lang_key) is not None and not isinstance(val.get(lang_key), (Mapping, list)):
                        norm = _normalize_language(lang_key)
                        target_key = f"{norm}_{key}" if norm in {"zh", "en"} else key
                        clean.setdefault(target_key, val.get(lang_key))
        if clean:
            item = {"origin": h.get("origin"), "font": clean}
            if h.get("text_derived"):
                item["text_derived"] = True
            out.append(item)
    return out


def _font_plan_from_hints(hints: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    plan_font: dict[str, Any] = {}
    for h in hints:
        font = h.get("font")
        if not isinstance(font, Mapping):
            continue
        for key in ("family", "size", "weight", "zh_family", "en_family", "zh_size", "en_size", "line_height"):
            if plan_font.get(key) is not None:
                continue
            val = font.get(key)
            if val is None or isinstance(val, (Mapping, list)):
                continue
            plan_font[key] = val
    return plan_font


def discover_profile(case_path: Path) -> dict[str, Any]:
    case_path, case_dir, case_data = _case_path_and_dir(Path(case_path))
    files = _input_files(case_dir)
    manifest, manifest_path = _find_manifest(files)
    manifest_resolved = _read_manifest_files(manifest, manifest_path, case_dir)
    task_text, task_sources = _default_instruction_texts(case_data, case_dir)

    # Language evidence from structured case fields.
    case_lang_hints = []
    for h in _collect_language_hints(case_data, "case.json"):
        # Top-level / near-top-level language fields are the strongest evidence.
        h = dict(h)
        h.setdefault("explicit", True)
        h["origin_kind"] = "case"
        case_lang_hints.append(h)
    labels, terms, mapping_lang_hints = _label_candidates(files, case_dir)
    for h in mapping_lang_hints:
        h = dict(h)
        h["origin_kind"] = "mapping"
        case_lang_hints.append(h)
    for cand in labels + terms:
        if cand.get("detected_language"):
            case_lang_hints.append({
                "origin_kind": "mapping", "origin": cand.get("origin"), "path": "table metadata",
                "value": cand.get("detected_language"), "language": cand.get("detected_language"),
                "explicit": False,
            })
    # Task text evidence (never the conversation/prompt language).
    task_lang_info = _detect_language_from_text(task_text)
    if task_lang_info.get("language"):
        case_lang_hints.append({
            "origin_kind": "task", "origin": ", ".join(task_sources) or "task text",
            "language": task_lang_info["language"], "reason": task_lang_info.get("reason"),
            "explicit": False, "strength": task_lang_info.get("strength"),
        })
    # Weak filename evidence.
    for p in files:
        hint = _filename_language_hint(p.name)
        if hint and re.search(r"label|correction|translat|bilingual|text", p.name.casefold()):
            case_lang_hints.append({
                "origin_kind": "filename", "origin": _file_rel(p, case_dir),
                "language": hint, "explicit": False, "strength": "weak",
            })
    # Filter and rank explicit hints: explicit language fields outrank task text,
    # task text outranks filename/coverage guesses.
    rank = {"case": 4.0, "mapping": 3.0, "task": 2.5, "filename": 1.0}
    for h in case_lang_hints:
        h["rank"] = rank.get(h.get("origin_kind"), 1.0) + (1.5 if h.get("explicit") else 0.0)
    case_lang_hints.sort(key=lambda h: -h.get("rank", 0))

    contract = find_contract(case_data, {}, [case_dir])
    required_fields = required_contract_fields(contract)
    required_files = required_contract_files(contract)

    svg_figures: list[dict[str, Any]] = []
    raster_figures: list[dict[str, Any]] = []
    other_images: list[dict[str, Any]] = []
    for p in files:
        suffix = p.suffix.lower()
        if suffix in EDITABLE_EXTS:
            info = _analyze_svg_texts(p)
            texts = info.get("texts") or []
            svg_figures.append({
                "path": str(p.resolve()),
                "rel": _file_rel(p, case_dir),
                "stem": p.stem,
                "error": info.get("error"),
                "canvas": info.get("canvas"),
                "viewBox": info.get("viewBox"),
                "texts": texts,
                "graphics_signature": _graphics_signature_root(info["root"]) if info.get("root") is not None else None,
            })
        elif suffix in RASTER_EXTS:
            raster_figures.append({
                "path": str(p.resolve()),
                "rel": _file_rel(p, case_dir),
                "stem": p.stem,
                "size": p.stat().st_size,
            })
        elif suffix in DOCUMENT_EXTS:
            other_images.append({"path": str(p.resolve()), "rel": _file_rel(p, case_dir), "stem": p.stem, "type": suffix[1:]})

    font_hints = _font_candidates(files, case_data, task_text, case_dir)
    profile = {
        "schema_version": PROFILE_SCHEMA,
        "case_path": str(case_path.resolve()),
        "case_dir": str(case_dir.resolve()),
        "case_id": _case_id(case_data, manifest, case_path),
        "case_data_keys": sorted(str(k) for k in case_data.keys()),
        "files": [str(p.resolve()) for p in files],
        "input_files": [{"rel": _file_rel(p, case_dir), "suffix": p.suffix.lower(), "size": p.stat().st_size} for p in files],
        "manifest": manifest,
        "manifest_path": str(manifest_path.resolve()) if manifest_path else None,
        "manifest_resolved_files": manifest_resolved,
        "task_text": task_text,
        "task_sources": task_sources,
        "language_hints": case_lang_hints,
        "task_language": task_lang_info,
        "label_candidates": labels,
        "terms_candidates": terms,
        "font_candidates": font_hints,
        "svg_figures": svg_figures,
        "raster_figures": raster_figures,
        "other_images": other_images,
        "contract": contract,
        "required_fields": required_fields,
        "required_files": required_files,
        "case_data": case_data,
    }
    return profile


def _task_language_present(profile: Mapping[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    hints = profile.get("language_hints") or []
    if not hints:
        return None, None
    # Explicit structural language wins over heuristic text/filename evidence.
    ranked = sorted(hints, key=lambda h: -float(h.get("rank", 0)))
    top = ranked[0]
    # If the top two are conflicting high-confidence hints, require a decision.
    for h in ranked[1:]:
        if h.get("language") != top.get("language") and float(h.get("rank", 0)) >= float(top.get("rank", 0)) - 0.5 and h.get("origin_kind") in {"case", "mapping", "task"}:
            if not (top.get("origin_kind") == "case" and h.get("origin_kind") != "case"):
                return None, {"conflict": [top, h], "reason": "conflicting language evidence"}
    return top.get("language"), top


def _selected_candidate(profile: Mapping[str, Any], language: str | None, requested: str | None = None, kind: str = "labels") -> dict[str, Any] | None:
    key = "label_candidates" if kind == "labels" else "terms_candidates"
    cands = list(profile.get(key) or [])
    if not cands:
        return None
    if requested:
        req_norm = str(requested).strip().casefold()
        for c in cands:
            if req_norm in {str(c.get("id", "")).casefold(), str(c.get("origin", "")).casefold(), Path(str(c.get("origin", ""))).name.casefold(), str(c.get("source_file", "")).casefold()}:
                return c
        for c in cands:
            if req_norm in str(c.get("id", "")).casefold() or req_norm in str(c.get("origin", "")).casefold():
                return c
        return None
    if language:
        cands.sort(key=lambda c: (-(c.get("score", 0) + _candidate_language_fit(c, language)), c.get("origin", "")))
    else:
        cands.sort(key=lambda c: (-c.get("score", 0), c.get("origin", "")))
    return cands[0]


def _detect_task_language_summary(profile: Mapping[str, Any]) -> dict[str, Any]:
    lang, top = _task_language_present(profile)
    task_lang = (profile.get("task_language") or {}).get("language")
    return {"language": lang, "evidence": top, "task_text_language": task_lang}


# ---------------------------------------------------------------------------
# Output naming / contract-aware plan helpers
# ---------------------------------------------------------------------------


def _safe_slug(value: Any) -> str:
    s = _nfc(value)
    s = re.sub(r"[^\w\-.]+", "_", s, flags=re.UNICODE).strip("._-")
    return s or "figure"


def _required_image_files(required_files: Sequence[str]) -> tuple[list[str], list[str], list[str]]:
    svg = [x for x in required_files if x.lower().endswith(".svg")]
    png = [x for x in required_files if x.lower().endswith(".png")]
    other = [x for x in required_files if x.lower().endswith((".jpg", ".jpeg", ".webp", ".pdf", ".tif", ".tiff"))]
    return svg, png, other


def _match_required_images_to_figures(required: Sequence[str], figure_sources: Sequence[Path], extension: str) -> dict[int, str]:
    """Map contract-required image files to figures when that mapping is unambiguous."""
    reqs = [r for r in required if r.lower().endswith(extension)]
    if not reqs:
        return {}
    if len(figure_sources) == 1 and len(reqs) == 1:
        return {0: reqs[0]}
    mapping: dict[int, str] = {}
    used: set[str] = set()
    # Match by source stem / basename first.
    for i, src in enumerate(figure_sources):
        stem = src.stem.casefold()
        for r in reqs:
            if r in used:
                continue
            if stem and stem in Path(r).stem.casefold():
                mapping[i] = r
                used.add(r)
                break
    # Then by explicit language tokens in required names.
    for i, src in enumerate(figure_sources):
        if i in mapping:
            continue
        for r in reqs:
            if r in used:
                continue
            if re.search(r"bilingual|en|zh|english|chinese", Path(r).stem.casefold()):
                mapping[i] = r
                used.add(r)
                break
    # If counts are equal and every remaining figure/request is unambiguous by order.
    if len(figure_sources) == len(reqs):
        rem_figs = [i for i in range(len(figure_sources)) if i not in mapping]
        rem_reqs = [r for r in reqs if r not in used]
        if len(rem_figs) == len(rem_reqs):
            for i, r in zip(rem_figs, rem_reqs):
                mapping[i] = r
    return mapping


def _semantic_artifact_alias(name: str) -> str | None:
    base = Path(name).name.casefold()
    suffix = Path(name).suffix.casefold()
    if suffix in {".svg", ".png", ".jpg", ".jpeg", ".webp", ".pdf", ".tif", ".tiff"}:
        return "image"
    if suffix in {".json", ".jsonl"}:
        if "result" in base:
            return "result_json"
        if base in {"figure_manifest.json", "manifest.json"} or "figure_manifest" in base:
            return "figure_manifest_json"
        if any(w in base for w in ("label", "check", "audit", "text_verify", "textverify")) and not any(w in base for w in ("font", "style")):
            return "label_check_json"
        if any(w in base for w in ("font", "typography", "typeface", "style_config", "styleconfig", "style")):
            return "font_config_json"
        if any(w in base for w in ("correction", "translation", "label_map", "text_map", "textchange", "text_change", "term")):
            return "corrections_json"
        if any(w in base for w in ("verify", "verification")):
            return "verification_json"
        if "label" in base:
            return "label_check_json"
        return None
    if suffix in {".csv", ".tsv", ".psv"}:
        if "label" in base or "check" in base:
            return "label_check_csv"
        if "correction" in base or "change" in base:
            return "corrections_csv"
        return None
    if suffix in {".md", ".markdown"}:
        if "report" in base or "summary" in base or "解读" in base:
            return "report_md"
        return None
    if suffix in {".log", ".txt"}:
        if "log" in base:
            return "run_log"
        if "report" in base:
            return "report_txt"
    return None


def _suggest_plan_outputs(required_files: Sequence[str]) -> dict[str, Any]:
    outputs: dict[str, Any] = {
        "result_json": "result.json",
        "verification_json": "verification.json",
        "label_check_json": "label_check.json",
        "label_check_csv": "label_check.csv",
        "font_config_json": "font_config.json",
        "corrections_json": "corrections_applied.json",
        "corrections_csv": "corrections_applied.csv",
        "figure_manifest_json": "figure_manifest.json",
        "report_md": "report.md",
        "run_log": "run.log",
    }
    # Prefer requested canonical file names for semantic artifacts when they are
    # unambiguous.  Extra aliases are materialized by apply as well.
    for rel in required_files:
        alias = _semantic_artifact_alias(rel)
        if alias and alias in outputs:
            # Keep root result.json; nested/renamed result files remain aliases.
            if alias == "result_json" and Path(rel).name == "result.json" and Path(rel).parent == Path("."):
                continue
            if alias == "verification_json" and Path(rel).name in {"verification.json", "verification.json"}:
                outputs[alias] = rel.replace("\\", "/")
            elif alias in {"label_check_json", "label_check_csv", "font_config_json", "corrections_json", "corrections_csv", "figure_manifest_json", "report_md", "run_log"}:
                outputs[alias] = rel.replace("\\", "/")
    return outputs


def _plan_figure_defaults(profile: Mapping[str, Any], target_language: str, required_files: Sequence[str], use_images: bool = True) -> list[dict[str, Any]]:
    figures: list[dict[str, Any]] = []
    svg_paths = [Path(f["path"]) for f in profile.get("svg_figures") or []]
    if use_images:
        svg_req, png_req, other_req = _required_image_files(required_files)
        svg_map = _match_required_images_to_figures(svg_req, svg_paths, ".svg")
        png_map = _match_required_images_to_figures(png_req, svg_paths, ".png")
    else:
        svg_map, png_map = {}, {}
    seen: Counter = Counter()
    for i, f in enumerate(profile.get("svg_figures") or []):
        src = Path(f["path"])
        base = _safe_slug(f.get("stem") or src.stem)
        if seen[base]:
            seen[base] += 1
            fig_id = f"{base}_{seen[base]}"
        else:
            seen[base] += 1
            fig_id = base
        out_svg = svg_map.get(i) or f"figures/{base}.svg"
        out_png = png_map.get(i) or (str(Path(out_svg).with_suffix(".png")) if out_svg.lower().endswith(".svg") else f"figures/{base}.png")
        figures.append({
            "id": fig_id,
            "mode": "svg",
            "input": str(src.resolve()),
            "source_svg": str(src.resolve()),
            "output_svg": out_svg,
            "output_png": out_png,
        })
    if not figures:
        # Raster fallback: the Agent must use the runtime image model/edit tool.
        for i, f in enumerate(profile.get("raster_figures") or []):
            src = Path(f["path"])
            base = _safe_slug(src.stem)
            png_req, _, other_req = _required_image_files(required_files)
            # For raster sources the default output is an image, not an SVG.
            out_png = f"figures/{base}.png"
            figures.append({
                "id": base,
                "mode": "external",
                "input": str(src.resolve()),
                "source_image": str(src.resolve()),
                "output_png": out_png,
                "requires_external_edit": True,
                "target_language": target_language,
            })
        for i, f in enumerate(profile.get("other_images") or []):
            src = Path(f["path"])
            base = _safe_slug(src.stem)
            figures.append({
                "id": base,
                "mode": "external",
                "input": str(src.resolve()),
                "source_image": str(src.resolve()),
                "output_png": f"figures/{base}.png",
                "output_pdf": f"figures/{base}.pdf",
                "requires_external_edit": True,
                "target_language": target_language,
            })
    return figures


def _plan_language(profile: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    lang, top = _task_language_present(profile)
    if lang:
        return lang, {"language": lang, "evidence": top, "source": "language_hints"}
    # If language evidence is absent, use available language columns as a
    # conservative cue.  This is never based on the user prompt language.
    cands = profile.get("label_candidates") or []
    if cands:
        c = cands[0]
        entries = c.get("entries") or []
        n = max(1, len(entries))
        zh = sum(1 for e in entries if e.get("zh"))
        en = sum(1 for e in entries if e.get("en"))
        tgt = sum(1 for e in entries if e.get("target"))
        if zh >= n * 0.5 and en >= n * 0.5:
            return "bilingual", {"language": "bilingual", "reason": "label table contains both Chinese and English for most labels", "source": "language_columns", "candidate": c.get("origin")}
        if en >= n * 0.5 and zh == 0:
            return "en", {"language": "en", "reason": "label table contains English targets", "source": "language_columns", "candidate": c.get("origin")}
        if zh >= n * 0.5 and en == 0:
            return "zh", {"language": "zh", "reason": "label table contains Chinese targets", "source": "language_columns", "candidate": c.get("origin")}
        if tgt >= n * 0.5:
            return "source", {"language": "source", "reason": "label table provides corrected text without a language switch", "source": "language_columns", "candidate": c.get("origin")}
    return "source", {"language": "source", "reason": "no target language found in case data/task; defaulting to corrections only", "source": "default"}


def _plan_label_from_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Turn a discovered mapping entry into a plan-level label instruction."""
    out: dict[str, Any] = {}
    for key in ("id", "source", "target", "zh", "en", "label_name", "figure", "language", "match", "origin", "font_family", "font_size", "font_weight", "line_height", "max_width", "max_height", "position", "bbox", "x", "y"):
        if entry.get(key) is not None:
            out[key] = entry[key]
    # Preserve raw hints not covered above.
    for key, val in entry.items():
        if key.startswith("_") or key in out:
            continue
        if key in {"x", "y"}:
            continue
        out[key] = val
    # Position fields from a mapping locate the source; they are search hints,
    # not automatic target positions.  Keep the intent explicit.
    for key in ("position", "bbox", "x", "y"):
        if key in out and key not in {"position", "bbox"}:
            out.setdefault("search_" + key, out[key])
    return out


def _plan_labels_from_candidate(candidate: Mapping[str, Any]) -> list[dict[str, Any]]:
    labels: list[dict[str, Any]] = []
    for entry in candidate.get("entries") or []:
        labels.append(_plan_label_from_entry(entry))
    return labels


def _plan_terms_from_candidate(candidate: Mapping[str, Any]) -> list[dict[str, Any]]:
    terms: list[dict[str, Any]] = []
    for entry in candidate.get("entries") or []:
        if not entry.get("source") or not entry.get("target"):
            continue
        terms.append({
            "source": entry.get("source"),
            "target": entry.get("target"),
            "zh": entry.get("zh"),
            "en": entry.get("en"),
            "origin": entry.get("origin"),
            "language": entry.get("language"),
        })
    return terms


def _draft_plan(profile: Mapping[str, Any], requested_map: str | None = None, language_override: str | None = None) -> dict[str, Any]:
    notes: list[str] = []
    lang_reco = _plan_language(profile)
    target_language = _normalize_language(language_override) if language_override else lang_reco[0]
    if language_override and not _normalize_language(language_override):
        notes.append(f" --language value {language_override!r} was not recognized; using detected default.")
        target_language = lang_reco[0]
    if language_override:
        language_evidence = {"language": target_language, "source": "cli override", "evidence": None}
    else:
        language_evidence = lang_reco[1]
    evidence_origin = (language_evidence.get("evidence") or {}).get("origin_kind") if isinstance(language_evidence, Mapping) else None
    evidence_source = language_evidence.get("source") if isinstance(language_evidence, Mapping) else None
    if evidence_source == "language_hints" and evidence_origin in {"case", "mapping"}:
        pass
    elif language_override:
        notes.append("Target language was explicitly overridden with --language; verify this matches the case input.")
    elif evidence_source == "language_hints" and evidence_origin == "task":
        notes.append("Target language was inferred from task.md directives. Confirm it against the case-specific target_language field before apply; the conversation language is never used.")
    elif evidence_source == "language_columns":
        notes.append("Target language was inferred from label-table columns. Confirm the case requirement before apply; set plan.target_language explicitly if different.")
    else:
        notes.append("Target language fell back to corrections-only/source. Confirm the case requirement before apply; set plan.target_language explicitly if a specific language version is required.")
    label_candidate = _selected_candidate(profile, target_language, requested_map, "labels")
    terms_candidate = None
    # Avoid treating the selected label table as a separate terms table.
    for c in profile.get("terms_candidates") or []:
        if label_candidate and c.get("id") == label_candidate.get("id"):
            continue
        terms_candidate = c
        break
    # If the label candidate itself is term-like and only has from→to pairs, use
    # it as terms when no labels table is available.
    labels: list[dict[str, Any]] = []
    terms: list[dict[str, Any]] = []
    if label_candidate is not None:
        if label_candidate.get("kind") == "terms":
            terms = _plan_terms_from_candidate(label_candidate)
            notes.append(f"Using {label_candidate.get('origin')} as a terminology/substring correction table.")
        else:
            labels = _plan_labels_from_candidate(label_candidate)
            notes.append(f"Labels selected from {label_candidate.get('origin')} ({len(labels)} entries).")
    if terms_candidate is not None:
        terms.extend(_plan_terms_from_candidate(terms_candidate))
        notes.append(f"Terms selected from {terms_candidate.get('origin')} ({len(terms)} entries).")
    # If the only candidate is a term table, there may be no separate labels.
    if not label_candidate and terms:
        notes.append("No label table found; only term-level corrections are available. Confirm that this matches the task.")
    if not labels and not terms:
        notes.append("No label/term table could be parsed. Read task.md/case.json and add labels manually to the plan; do not invent translations.")
    # Figure discovery.
    required_files = profile.get("required_files") or []
    figures = _plan_figure_defaults(profile, target_language, required_files, use_images=True)
    if not figures:
        notes.append("No SVG or raster figure found under the input directory.")
    # Fonts: simple global hints only; per-label fonts are already preserved.
    font_hints = profile.get("font_candidates") or []
    plan_font = _font_plan_from_hints(font_hints)
    if plan_font:
        notes.append(f"Font hints applied: {json.dumps(plan_font, ensure_ascii=False)}")
    # Bilingual missing-language fallback: only if exactly one side is present
    # and the existing source text supplies the other language.  This is an
    # explicit heuristic, marked in the plan and reported by apply.
    if target_language == "bilingual":
        for lab in labels:
            has_zh = bool(lab.get("zh"))
            has_en = bool(lab.get("en"))
            if has_zh != has_en and not lab.get("target"):
                source = lab.get("source") or lab.get("label_name") or ""
                missing = "en" if has_zh and not has_en else "zh"
                if (missing == "en" and _has_latin(source)) or (missing == "zh" and _has_cjk(source)):
                    lab["use_source_for_missing"] = True
                    notes.append("Bilingual label with one missing language: will preserve the existing source for that language; verify it is the approved wording.")
    if not profile.get("label_candidates") and not profile.get("terms_candidates"):
        notes.append("No usable label mapping table was discovered; inspect candidate files." if profile.get("files") else "No input files were discovered.")
    # Output/contract hints.
    outputs = _suggest_plan_outputs(required_files)
    plan = {
        "schema_version": PLAN_SCHEMA,
        "case_id": profile.get("case_id"),
        "target_language": target_language,
        "language_order": ["zh", "en"],
        "font": plan_font,
        "figures": figures,
        "labels": labels,
        "terms": terms,
        "terms_apply_to": "non_target",
        "outputs": outputs,
        "result_extra": {},
        "contract_map": {},
        "notes": notes,
        "language_evidence": language_evidence,
        "target_language_source": "draft_plan",
        "generated_at": _now(),
        "tool_version": VERSION,
    }
    return plan


def _profile_for_json(profile: Mapping[str, Any]) -> dict[str, Any]:
    def clean(v: Any, depth: int = 0) -> Any:
        if depth > 8:
            return str(v)
        if isinstance(v, Path):
            return str(v)
        if isinstance(v, ET.Element):
            return f"<{v.tag}>"
        if isinstance(v, Mapping):
            return {str(k): clean(x, depth + 1) for k, x in v.items() if k not in {"element", "root", "case_data"}}
        if isinstance(v, (list, tuple)):
            return [clean(x, depth + 1) for x in v]
        return v
    out: dict[str, Any] = {}
    for key in ("schema_version", "case_path", "case_dir", "case_id", "files", "input_files", "manifest", "manifest_path", "task_text", "task_sources", "language_hints", "task_language", "label_candidates", "terms_candidates", "font_candidates", "contract", "required_fields", "required_files", "raster_figures", "other_images"):
        if key in profile:
            out[key] = clean(profile.get(key))
    out["figures"] = []
    for f in profile.get("svg_figures") or []:
        out["figures"].append({
            "path": f.get("path"),
            "rel": f.get("rel"),
            "stem": f.get("stem"),
            "error": f.get("error"),
            "canvas": f.get("canvas"),
            "viewBox": f.get("viewBox"),
            "text_count": len(f.get("texts") or []),
            "texts": [
                {k: t.get(k) for k in ("index", "id", "text", "x", "y", "font_size", "font_family", "text_anchor", "visible", "tspan_count", "role")}
                for t in (f.get("texts") or [])
            ],
            "graphics_signature": f.get("graphics_signature"),
        })
    return out


# ---------------------------------------------------------------------------
# Text matching and target derivation
# ---------------------------------------------------------------------------


def _id_tokens(info: Mapping[str, Any]) -> set[str]:
    tokens: set[str] = set()
    for val in [info.get("id"), info.get("data_label")] + list(info.get("classes") or []) + list(info.get("ancestor_ids") or []):
        if val:
            tokens.add(_norm_key(val))
    return {t for t in tokens if t}


def _figure_aliases(fig: Mapping[str, Any]) -> set[str]:
    vals: set[str] = set()
    for key in ("id", "source_svg", "input", "source_image", "output_svg"):
        v = fig.get(key)
        if v:
            vals.add(_norm_key(v))
            vals.add(_norm_key(Path(str(v)).name))
            vals.add(_norm_key(Path(str(v)).stem))
    return {x for x in vals if x}


def _label_figure_filter(label: Mapping[str, Any]) -> str | None:
    for key in ("figure", "figure_id", "image", "image_id", "source_svg", "source_image", "file", "filename", "svg"):
        val = label.get(key)
        if val is not None and _scalar(val):
            return _norm_key(Path(str(val)).name)
    return None


def _estimated_bbox(info: Mapping[str, Any], font_size: float | None = None, lines: int | None = None) -> dict[str, float]:
    fs = float(font_size or info.get("font_size") or 16.0)
    text = str(info.get("text") or "")
    width = _estimate_text_width(text, fs)
    nlines = lines if lines is not None else max(1, int(info.get("line_count") or 1))
    height = fs * 1.2 * nlines
    anchor = str(info.get("text_anchor") or "start").lower()
    x = float(info.get("x") or 0.0)
    y = float(info.get("y") or 0.0)
    if anchor == "middle":
        xmin = x - width / 2
    elif anchor == "end":
        xmin = x - width
    else:
        xmin = x
    ymin = y - fs * 0.82
    # Transform the four corners for a robust approximate screen-space bbox.
    ctm = None
    try:
        # The CTM is not stored; fall back to the absolute anchor translation.
        dx = float(info.get("abs_x") or x) - x
        dy = float(info.get("abs_y") or y) - y
        xmin += dx; xmax = xmin + width
        ymin += dy; ymax = ymin + height
    except Exception:
        xmax = xmin + width; ymax = ymin + height
    return {"x": xmin, "y": ymin, "x2": xmax, "y2": ymax, "width": width, "height": height}


def _label_position_constraints(label: Mapping[str, Any]) -> tuple[float | None, float | None, float | None, float | None]:
    """Return search x/y/width/height from position/bbox/search_* fields."""
    x = y = None
    w = h = None
    for key in ("position", "search_position", "search_pos", "center"):
        pos = _parse_position_value(label.get(key))
        if pos:
            x, y = pos.get("x"), pos.get("y")
            w = pos.get("width") if w is None else w
            h = pos.get("height") if h is None else h
            break
    if x is None or y is None:
        for key in ("bbox", "search_bbox", "bounds", "box", "region"):
            box = _parse_bbox_value(label.get(key))
            if box:
                x = box.get("x", 0) + box.get("width", 0) / 2
                y = box.get("y", 0) + box.get("height", 0) / 2
                w = box.get("width") if w is None else w
                h = box.get("height") if h is None else h
                break
    sx = _first_number(label.get("search_x"), None)
    sy = _first_number(label.get("search_y"), None)
    if sx is None:
        sx = _first_number(label.get("x"), None)
    if sy is None:
        sy = _first_number(label.get("y"), None)
    if sx is not None:
        x = sx
    if sy is not None:
        y = sy
    return x, y, w, h


def _match_one_label(infos: Sequence[Mapping[str, Any]], label: Mapping[str, Any], figure: Mapping[str, Any], allow_substring: bool = True) -> list[tuple[Mapping[str, Any], str]]:
    """Find visible source text elements for a label instruction.

    Returns [(info, method)].  The matcher is deliberately ordered:
    element/object ID → exact source text → position/bbox → target/translation
    text (when the source is already the desired language) → case-insensitive
    text.  Substring/regex modes are only used when explicitly requested.
    """
    visible = [i for i in infos if i.get("visible")]
    scoped: list[Mapping[str, Any]] = []
    wanted_fig = _label_figure_filter(label)
    if wanted_fig:
        aliases = _figure_aliases(figure)
        if wanted_fig not in aliases and not any(wanted_fig in a or a in wanted_fig for a in aliases if a):
            return []
        scoped = visible
    else:
        scoped = visible
    if not visible:
        return []
    results: list[tuple[Mapping[str, Any], str]] = []
    scope_infos = scoped or visible
    # 1) element/object IDs and label names used as IDs.
    id_vals = []
    for key in ("id", "element_id", "object", "object_id", "target_id", "label_name", "label"):
        val = label.get(key)
        if isinstance(val, (str, int)) and str(val).strip():
            id_vals.append(str(val))
    if id_vals:
        for info in scope_infos:
            tokens = _id_tokens(info)
            if any(_norm_key(v) in tokens for v in id_vals if _norm_key(v)):
                results.append((info, "id"))
        if results:
            return _unique_matches(results)
    match_mode = str(label.get("match") or "").strip().casefold()
    source = label.get("source")
    source_norm = _collapse(source) if source is not None else None
    if match_mode == "regex" and source_norm:
        try:
            pat = re.compile(str(source))
        except re.error:
            pat = None
        if pat is not None:
            for info in scope_infos:
                if pat.search(str(info.get("text") or "")):
                    results.append((info, "regex"))
            if results:
                return _unique_matches(results)
    # 2) exact source text.
    if source_norm is not None:
        if match_mode not in {"id", "position", "nearest"}:
            for info in scope_infos:
                if _collapse(info.get("text")) == source_norm:
                    results.append((info, "exact"))
            if results:
                return _unique_matches(results)
        if allow_substring and match_mode in {"substring", "contains", "term", "auto", "", "regex"}:
            for info in scope_infos:
                if source_norm and source_norm in _collapse(info.get("text")):
                    results.append((info, "substring"))
            if results:
                return _unique_matches(results)
    # 3) position/bbox hints.
    px, py, pw, ph = _label_position_constraints(label)
    if px is not None and py is not None:
        toler = _first_number(label.get("position_tolerance"), None)
        if toler is None:
            # Scale tolerance with the estimated font size; 2.5 × font size is
            # generous enough for anchor-vs-center differences but still local.
            toler = max(36.0, float(next((i.get("font_size") for i in scope_infos if i.get("font_size")), 16.0)) * 2.5)
        scored: list[tuple[float, Mapping[str, Any]]] = []
        for info in scope_infos:
            bbox = _estimated_bbox(info)
            cx = (bbox["x"] + bbox["x2"]) / 2
            cy = (bbox["y"] + bbox["y2"]) / 2
            dist = math.hypot(cx - px, cy - py)
            if dist <= toler or (pw and ph and bbox["x"] <= px + pw and bbox["x2"] >= px and bbox["y"] <= py + ph and bbox["y2"] >= py):
                scored.append((dist, info))
        if scored:
            scored.sort(key=lambda t: t[0])
            best = scored[0][0]
            near = [info for dist, info in scored if dist <= best + max(3.0, toler * 0.12)]
            if len(near) == 1:
                return [(near[0], "position")]
            # Ambiguous position: do not guess; return candidates for diagnostics.
            return [(info, "position_ambiguous") for info in near]
    # 4) If the table has no source text, an existing label may already be in
    # one of the target languages; use that language's exact text to locate it.
    fallback_texts: list[str] = []
    for key in ("zh", "en", "target"):
        val = label.get(key)
        if isinstance(val, str) and val.strip():
            fallback_texts.extend(_split_multiline(val))
    for fb in fallback_texts:
        fb_norm = _collapse(fb)
        for info in scope_infos:
            if _collapse(info.get("text")) == fb_norm:
                results.append((info, "language_text"))
        if results:
            return _unique_matches(results)
    # 5) Case-insensitive exact fallback.
    if source_norm is not None and match_mode in {"auto", "exact_ci", "case_insensitive", ""}:
        for info in scope_infos:
            if _collapse(info.get("text")).casefold() == source_norm.casefold():
                results.append((info, "exact_ci"))
        if results:
            return _unique_matches(results)
    return []


def _unique_matches(items: Sequence[tuple[Mapping[str, Any], str]]) -> list[tuple[Mapping[str, Any], str]]:
    seen: set[int] = set()
    out: list[tuple[Mapping[str, Any], str]] = []
    for info, method in items:
        idx = int(info.get("index", -1))
        if idx in seen:
            continue
        seen.add(idx)
        out.append((info, method))
    return out


def _is_wrapped_line_target(label: Mapping[str, Any]) -> bool:
    val = label.get("wrap")
    if isinstance(val, bool):
        return val
    mode = str(label.get("match") or "").casefold()
    return mode in {"substring", "contains", "term", "regex"}


def _derive_target_blocks(label: Mapping[str, Any], info: Mapping[str, Any], language: str, order: Sequence[str], plan_font: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Return (blocks, used_languages, issues).

    A block is {lang, text, font_family, font_size, font_weight, line_height}.
    Translation strings are only taken from the case mapping or the plan.
    """
    issues: list[str] = []
    used: list[str] = []
    canonical = {"bilingual": "bilingual", "en": "en", "zh": "zh", "source": "source"}.get(language, "source")
    source_text = str(label.get("source") if label.get("source") is not None else (info.get("text") or ""))
    zh = label.get("zh") if isinstance(label.get("zh"), str) and label.get("zh").strip() else None
    en = label.get("en") if isinstance(label.get("en"), str) and label.get("en").strip() else None
    target = label.get("target") if isinstance(label.get("target"), str) and label.get("target").strip() else None
    use_source_for_missing = bool(label.get("use_source_for_missing"))
    plan_family = plan_font.get("family")
    plan_size = plan_font.get("size")
    plan_weight = plan_font.get("weight")
    plan_zoom = plan_font.get("zh_size")
    plan_zen = plan_font.get("en_size")
    plan_zfam = plan_font.get("zh_family")
    plan_efam = plan_font.get("en_family")
    label_family = label.get("font_family")
    label_size = label.get("font_size")
    label_weight = label.get("font_weight")
    label_line_height = label.get("line_height")
    base_fs = label_size if label_size is not None else (info.get("font_size") or plan_size or 16.0)
    base_fs_num = _first_number(base_fs, 16.0) or 16.0

    def block(lang: str, text: str) -> dict[str, Any]:
        # Keep explicit font requirements separate from the source baseline:
        # when nothing was requested, new lines must inherit the original SVG
        # typography instead of being rewritten with a guessed size/family.
        fam = label_family
        size = label_size
        if lang == "zh":
            fam = fam or plan_zfam
            size = size if size is not None else plan_zoom
        elif lang == "en":
            fam = fam or plan_efam
            size = size if size is not None else plan_zen
        fam = fam or plan_family
        size = size if size is not None else plan_size
        weight = label_weight or plan_weight
        lh = label_line_height if label_line_height is not None else (plan_font.get("line_height") or 1.2)
        effective_size = _first_number(size, None) if size is not None else base_fs_num
        return {
            "lang": lang,
            "text": text,
            "font_family": fam,
            "font_size": size,
            "font_weight": weight,
            "line_height": lh,
            "source_size": base_fs_num,
            "effective_font_size": effective_size or base_fs_num,
        }

    def add_single(lang: str, texts: Sequence[str], used_lang: str) -> list[dict[str, Any]]:
        out = [block(lang, t) for t in texts if str(t).strip()]
        if out:
            used.append(used_lang)
        return out

    if canonical == "bilingual":
        if zh and en:
            ordered: list[tuple[str, str]] = []
            for lang_key in (order or ("zh", "en")):
                if lang_key == "zh" and zh:
                    ordered.append(("zh", zh))
                elif lang_key == "en" and en:
                    ordered.append(("en", en))
            # Include any language not present in order to avoid silently dropping supplied text.
            for lang_name, val in (("zh", zh), ("en", en)):
                if val and not any(l == lang_name for l, _ in ordered):
                    ordered.append((lang_name, val))
            blocks: list[dict[str, Any]] = []
            for lang_name, val in ordered:
                lines = _split_multiline(val) or [val]
                blocks.extend(add_single(lang_name, lines, lang_name))
            if not blocks:
                issues.append("bilingual target has empty lines")
            return blocks, used, issues
        # A single target string may already contain both languages, especially
        # when the case supplies bilingual labels in one column.
        if target:
            lines = _split_multiline(target) or [target]
            if _has_cjk(target) and _has_latin(target):
                # Tag each line by its dominant script when possible.
                blocks = []
                for line in lines:
                    l = _script_label(line)
                    lang_name = "zh" if l == "zh" else ("en" if l == "en" else "bilingual")
                    blocks.append(block(lang_name, line))
                    if lang_name not in used:
                        used.append(lang_name)
                return blocks, used, issues
            if len(lines) >= 2 and any(_has_cjk(x) for x in lines) and any(_has_latin(x) for x in lines):
                blocks = []
                for line in lines:
                    l = _script_label(line)
                    lang_name = "zh" if l == "zh" else ("en" if l == "en" else "bilingual")
                    blocks.append(block(lang_name, line))
                    if lang_name not in used:
                        used.append(lang_name)
                return blocks, used, issues
            issues.append("bilingual target requires both Chinese and English strings; only one language was supplied")
            return [], used, issues
        # Optional controlled fallback: use existing source for the missing side.
        if zh and not en and use_source_for_missing and _has_latin(source_text):
            en = source_text
        if en and not zh and use_source_for_missing and _has_cjk(source_text):
            zh = source_text
        if zh and en:
            blocks = []
            for lang_name in (order or ("zh", "en")):
                val = zh if lang_name == "zh" else en
                if val:
                    blocks.extend(add_single(lang_name, _split_multiline(val) or [val], lang_name))
            for lang_name, val in (("zh", zh), ("en", en)):
                if val and not any(l == lang_name for l in used):
                    blocks.extend(add_single(lang_name, _split_multiline(val) or [val], lang_name))
            return blocks, used, issues
        issues.append("bilingual target is missing one language string")
        return [], used, issues

    if canonical == "en":
        if en:
            return add_single("en", _split_multiline(en) or [en], "en"), used, issues
        if target:
            if _has_cjk(target) and not _has_latin(target):
                issues.append("English target requested but only Chinese text was supplied")
                return [], used, issues
            return add_single("en", _split_multiline(target) or [target], "en"), used, issues
        if use_source_for_missing and _has_latin(source_text) and not _has_cjk(source_text):
            return add_single("en", _split_multiline(source_text) or [source_text], "en-source-fallback"), used, issues
        issues.append("English target requested but no English string was supplied")
        return [], used, issues

    if canonical == "zh":
        if zh:
            return add_single("zh", _split_multiline(zh) or [zh], "zh"), used, issues
        if target:
            if _has_latin(target) and not _has_cjk(target):
                issues.append("Chinese target requested but only English text was supplied")
                return [], used, issues
            return add_single("zh", _split_multiline(target) or [target], "zh"), used, issues
        if use_source_for_missing and _has_cjk(source_text):
            return add_single("zh", _split_multiline(source_text) or [source_text], "zh-source-fallback"), used, issues
        issues.append("Chinese target requested but no Chinese string was supplied")
        return [], used, issues

    # source / corrections-only mode
    if target:
        return add_single(_script_label(target) if _script_label(target) in {"zh", "en"} else "source", _split_multiline(target) or [target], "source"), used, issues
    if zh and en:
        # Choose the language already used by the source label.
        use = "zh" if _has_cjk(source_text) and not _has_latin(source_text) else "en"
        val = zh if use == "zh" else en
        return add_single(use, _split_multiline(val) or [val], "source"), used, issues
    if en:
        return add_single("en", _split_multiline(en) or [en], "source"), used, issues
    if zh:
        return add_single("zh", _split_multiline(zh) or [zh], "source"), used, issues
    issues.append("no target text supplied for this label")
    return [], used, issues


def _wrap_text(text: str, max_width: float | None, font_size: float, letter_spacing: float = 0.0) -> list[str]:
    """Wrap text to an approximate pixel width, respecting Latin words and CJK breaks."""
    if max_width is None or max_width <= 0:
        return _split_multiline(text) or [str(text)]
    explicit = _split_multiline(text)
    if not explicit:
        return []
    out: list[str] = []
    for part in explicit:
        if not part.strip():
            continue
        if _estimate_text_width(part, font_size, letter_spacing) <= max_width:
            out.append(part)
            continue
        # Tokenize into Latin words/numbers, whitespace, and single other chars.
        tokens = re.findall(r"[A-Za-z0-9]+(?:[._+\-/%][A-Za-z0-9]+)*|\s+|[^\s]", part)
        line = ""
        for tok in tokens:
            if tok.isspace():
                if line:
                    line += " "
                continue
            if _estimate_text_width(line + tok, font_size, letter_spacing) <= max_width or not line:
                line += tok
            else:
                if line.strip():
                    out.append(line.rstrip())
                line = tok
                # A single Latin token longer than the available width is split.
                while _estimate_text_width(line, font_size, letter_spacing) > max_width and len(line) > 1:
                    cut = max(1, len(line) // 2)
                    # prefer a natural cut at a hyphen or slash
                    for sep in ("-", "/", "_"):
                        idx = line.rfind(sep, 0, cut + 1)
                        if idx > 0:
                            cut = idx + 1
                            break
                    if _estimate_text_width(line[:cut], font_size, letter_spacing) <= max_width:
                        out.append(line[:cut].rstrip())
                        line = line[cut:].lstrip()
                    else:
                        out.append(line[: max(1, cut - 1)].rstrip())
                        line = line[max(1, cut - 1):].lstrip()
        if line.strip():
            out.append(line.rstrip())
    return [line for line in out if line.strip()]


def _ensure_suffix(value: Any, suffix: str = "") -> Any:
    return value


def _apply_font_style(el: ET.Element, family: Any = None, size: Any = None, weight: Any = None) -> None:
    if family is None and size is None and weight is None:
        return
    style = _parse_style_declarations(el.get("style"))
    if family is not None:
        style["font-family"] = str(family)
        el.set("font-family", str(family))
    if size is not None:
        size_str = str(size).strip()
        if re.fullmatch(r"[-+]?(?:\d*\.\d+|\d+\.?)", size_str):
            size_str = _fmt_num(size_str)
        style["font-size"] = size_str
        el.set("font-size", size_str)
    if weight is not None:
        style["font-weight"] = str(weight)
        el.set("font-weight", str(weight))
    _set_style_declarations(el, style)


def _parse_style_declarations(raw: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if not raw:
        return out
    for part in str(raw).split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            k = k.strip()
            if k:
                out[k] = v.strip()
    return out


def _set_style_declarations(el: ET.Element, style: Mapping[str, str]) -> None:
    if not style:
        return
    text = ";".join(f"{k}:{v}" for k, v in style.items())
    el.set("style", text)


def _remove_own_attributes(el: ET.Element, names: Sequence[str]) -> None:
    for name in names:
        if name in el.attrib:
            del el.attrib[name]


def _clear_text_children(el: ET.Element) -> None:
    for child in list(el):
        el.remove(child)
    el.text = None


def _tspan_tag_for(root: ET.Element) -> str:
    ns = _root_namespace(root)
    return _qname(ns, "tspan")


def _replace_text_nodes(el: ET.Element, source: str, target: str) -> bool:
    """Replace an exact substring inside existing text/tail nodes, preserving style."""
    if not source or source not in "".join(el.itertext()):
        return False
    changed = False
    if el.text and source in el.text:
        el.text = el.text.replace(source, target)
        changed = True
    for child in list(el):
        if child.text and source in child.text:
            child.text = child.text.replace(source, target)
            changed = True
        if child.tail and source in child.tail:
            child.tail = child.tail.replace(source, target)
            changed = True
    return changed


def _apply_terms_to_text_nodes(el: ET.Element, terms: Sequence[Mapping[str, str]], apply_all_occurrences: bool = True) -> list[dict[str, str]]:
    events: list[dict[str, str]] = []
    def replace_in(value: str) -> str:
        out = value
        for term in terms:
            src = str(term.get("source") or "")
            tgt = str(term.get("target") or "")
            if not src or src not in out:
                continue
            n = out.count(src)
            if not apply_all_occurrences:
                n = 1
            if n:
                out = out.replace(src, tgt, n if not apply_all_occurrences else -1)
                events.append({"source": src, "target": tgt, "count": n})
        return out
    if el.text:
        el.text = replace_in(el.text)
    for child in list(el):
        if child.text:
            child.text = replace_in(child.text)
        if child.tail:
            child.tail = replace_in(child.tail)
    return events


# ---------------------------------------------------------------------------
# Core SVG text replacement and layout
# ---------------------------------------------------------------------------


def _element_base_typography(info: Mapping[str, Any]) -> dict[str, Any]:
    """Capture typography that may live on the first child tspan."""
    el = info.get("element")
    result = {"family": info.get("font_family"), "size": info.get("font_size"), "weight": info.get("font_weight")}
    if el is None:
        return result
    for child in list(el):
        if svg._local(child.tag) != "tspan":
            continue
        style = _parse_style_declarations(child.get("style"))
        for key, out_key in (("font-family", "family"), ("font-size", "size"), ("font-weight", "weight")):
            val = style.get(key) or child.get(key)
            if val and not result.get(out_key):
                result[out_key] = val
        # font-size on a tspan can be the only size definition.
        if not result.get("size") and child.get("font-size"):
            result["size"] = child.get("font-size")
        break
    return result


def _font_stack_for_block(block: Mapping[str, Any], info: Mapping[str, Any]) -> tuple[Any, Any, Any]:
    """Return (family, size, weight) to apply, or None to preserve original."""
    base = _element_base_typography(info)
    family = block.get("font_family")
    size = block.get("font_size")
    weight = block.get("font_weight")
    # Explicit block font fields are derived from plan/font requirements.  If
    # none were provided we should preserve the source typography rather than
    # forcing a modern default.
    if family is None and size is None and weight is None:
        return None, None, None
    # Return only explicit requirements.  In particular, a font-family request
    # must not silently rewrite a source font-size or font-weight.
    return family, size, weight


def _add_fallback_family(family: Any, text: str) -> Any:
    if not family:
        return family
    fam = str(family)
    if not any(_has_cjk(token) for token in [text]):
        return fam
    fallback = ["Noto Sans CJK SC", "Source Han Sans SC", "Microsoft YaHei", "SimSun", "sans-serif"]
    parts = [p.strip() for p in fam.split(",") if p.strip()]
    lower = {p.strip("'\" ").casefold() for p in parts}
    # If a known CJK family is already present, leave the stack untouched.
    if any(any(k.casefold() in p for k in ("CJK", "YaHei", "SimSun", "Source Han", "PingFang", "Songti", "Heiti")) for p in lower):
        return fam
    for f in fallback:
        if f.casefold() not in lower:
            parts.append(f)
    return ", ".join(parts)


def _wrap_blocks(blocks: Sequence[Mapping[str, Any]], max_width: float | None, letter_spacing: float = 0.0) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for b in blocks:
        fs = _first_number(b.get("effective_font_size"), _first_number(b.get("font_size"), 16.0)) or 16.0
        for line in _wrap_text(str(b.get("text") or ""), max_width, fs, letter_spacing):
            lb = dict(b)
            lb["text"] = line
            lines.append(lb)
    return lines


def _replace_text_element(
    info: Mapping[str, Any],
    root: ET.Element,
    target_blocks: Sequence[Mapping[str, Any]],
    options: Mapping[str, Any],
) -> dict[str, Any]:
    """Replace a text element's content with target lines; preserve non-text content."""
    el = info["element"]
    target_lines_text = [str(b.get("text") or "") for b in target_blocks]
    mode_bilingual = bool(options.get("bilingual"))
    # Single-line, single-block target: replace in place when possible, keeping
    # original inline/tspans styles, and use direct text when no per-line font
    # override is required.
    if len(target_blocks) == 1:
        b = target_blocks[0]
        text = str(b.get("text") or "")
        base_family = _element_base_typography(info).get("family")
        family, size, weight = _font_stack_for_block(b, info)
        fam_final = _add_fallback_family(family, text) if family is not None else family
        # If we are not changing typography and the target has no newline, try a
        # typo-style in-place replacement first.  For a full-label change we
        # can still replace a single node if that node exactly equals the source.
        if not mode_bilingual and options.get("preserve_inline", True) and not any(ch in text for ch in "\n\r"):
            src = options.get("source_text")
            if src is not None:
                if _replace_text_nodes(el, str(src), text):
                    if family is not None or size is not None or weight is not None:
                        _apply_font_style(el, fam_final, size, weight)
                    return {"mode": "inline", "lines": [text]}
        # If the element has one simple text node and no line break, direct
        # assignment preserves the element's attributes and tspan style.
        simple = not list(el) or (len(list(el)) == 1 and svg._local(list(el)[0].tag) == "tspan" and not list(list(el)[0]))
        if not any(ch in text for ch in "\n\r") and simple and not mode_bilingual:
            _clear_text_children(el)
            el.text = text
            if family is not None or size is not None or weight is not None:
                _apply_font_style(el, fam_final, size, weight)
            return {"mode": "direct", "lines": [text]}
    # General block path: compute all geometry first; only clear the old
    # content after this has succeeded so an exception cannot leave a target
    # label empty.
    el_text = "\n".join(target_lines_text)
    if len(target_blocks) == 1 and not any(ch in el_text for ch in "\n\r") and not options.get("force_tspans"):
        # Use direct text for a single remaining line if the element had a
        # simple structure; the parent attributes/styles are preserved.
        _clear_text_children(el)
        _remove_own_attributes(el, ("dx", "dy", "textLength", "lengthAdjust"))
        el.text = target_lines_text[0]
        family, size, weight = _font_stack_for_block(target_blocks[0], info)
        _apply_font_style(el, _add_fallback_family(family, target_lines_text[0]) if family is not None else family, size, weight)
        return {"mode": "direct", "lines": target_lines_text}
    # Determine base coordinates.
    orig_x, orig_y, x_attr, y_attr = info.get("x"), info.get("y"), info.get("x_attr"), info.get("y_attr")
    x_val = options.get("target_x")
    if x_val is None:
        x_val = orig_x if orig_x is not None else 0.0
    y_val = options.get("target_y")
    if y_val is None:
        y_val = orig_y if orig_y is not None else 0.0
    # Explicit target coordinates override the source position.
    if options.get("target_x") is not None:
        el.set("x", _fmt_num(options.get("target_x")))
    if options.get("target_y") is not None:
        el.set("y", _fmt_num(options.get("target_y")))
    # Prefer preserving a nonnumeric x/y attribute when the plan did not move
    # the label; otherwise use the derived numeric positions.
    x_out: Any
    if options.get("target_x") is None and isinstance(x_attr, str) and x_attr and _first_number(x_attr, None) is None:
        x_out = x_attr.split()[0] if x_attr.split() else "0"
    else:
        x_out = _fmt_num(x_val)
    y_out_present = options.get("target_y") is not None or (isinstance(y_attr, str) and _first_number(y_attr, None) is not None)
    # line metrics
    line_specs: list[dict[str, Any]] = []
    for b in target_blocks:
        fs_num, fs_raw = _parse_size(b.get("effective_font_size") if b.get("effective_font_size") is not None else (b.get("font_size") if b.get("font_size") is not None else info.get("font_size")), 16.0)
        fs = fs_num or 16.0
        lh_factor = _first_number(b.get("line_height") if b.get("line_height") is not None else options.get("line_height"), 1.2) or 1.2
        line_specs.append({"block": b, "fs": fs, "fs_raw": fs_raw, "lh": max(0.8, lh_factor)})
    # total line box height and baselines.
    heights = [spec["fs"] * spec["lh"] for spec in line_specs]
    total_h = sum(heights)
    orig_fs = float(info.get("font_size") or line_specs[0]["fs"] or 16.0)
    dominant = str(info.get("dominant_baseline") or "").lower()
    anchor_mode = str(options.get("vertical_anchor") or "center").lower()
    if anchor_mode in {"top", "start", "first", "keep"}:
        start_top = y_val
    elif anchor_mode in {"bottom", "last", "end"}:
        start_top = y_val - total_h
    elif anchor_mode in {"below", "below_original"}:
        start_top = y_val + heights[0] if heights else y_val
    else:
        # Center the block around the visual center of the original single line.
        if dominant in {"middle", "central"}:
            center_y = y_val
        else:
            center_y = y_val - orig_fs * 0.35
        start_top = center_y - total_h / 2
    # Baseline of each line: top + ascent (approx 0.8 em).
    baselines: list[float] = []
    cur = start_top
    for spec in line_specs:
        baselines.append(cur + spec["fs"] * 0.8)
        cur += spec["fs"] * spec["lh"]
    # Build tspans with explicit positions so each line anchors correctly.
    _clear_text_children(el)
    _remove_own_attributes(el, ("dx", "dy", "textLength", "lengthAdjust"))
    tspan_tag = _tspan_tag_for(root)
    for i, (spec, line_text) in enumerate(zip(line_specs, target_lines_text)):
        b = spec["block"]
        t = ET.SubElement(el, tspan_tag)
        t.text = line_text
        # Set x on every line; this makes centered/right/left text-anchor work
        # for each line independently.
        t.set("x", _fmt_num(x_val) if _first_number(x_out, None) is not None else str(x_out))
        if y_out_present:
            t.set("y", _fmt_num(baselines[i]))
        else:
            # If the original y was nonnumeric use relative dy spacing.
            if i == 0:
                t.set("dy", _fmt_num(baselines[0] - y_val))
            else:
                t.set("dy", _fmt_num((baselines[i] - baselines[i - 1])))
        family, size, weight = _font_stack_for_block(b, info)
        if family is not None:
            family = _add_fallback_family(family, line_text)
        if family is not None or size is not None or weight is not None:
            _apply_font_style(t, family, size, weight)
    return {"mode": "tspans", "lines": target_lines_text, "baselines": baselines, "top": start_top, "total_height": total_h}


def _fmt_num(value: Any) -> str:
    n = _first_number(value, None)
    if n is None:
        return str(value)
    if abs(n - round(n)) < 1e-6:
        return str(int(round(n)))
    return f"{n:.4f}".rstrip("0").rstrip(".")


def _write_svg(root: ET.Element, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Register the source namespace so an ordinary SVG stays unprefixed.
    ns = _root_namespace(root)
    if ns:
        try:
            ET.register_namespace("", ns)
        except Exception:
            pass
    try:
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    except Exception:
        pass
    tree = ET.ElementTree(root)
    with path.open("wb") as fh:
        tree.write(fh, encoding="utf-8", xml_declaration=True, short_empty_elements=True)


# ---------------------------------------------------------------------------
# Plan normalization, label application and layout fitting
# ---------------------------------------------------------------------------


def _standardize_language_order(value: Any, fallback: Sequence[str] | None = None) -> list[str]:
    out: list[str] = []
    if isinstance(value, str):
        parts = re.split(r"[,/|>\s+]+", value)
    elif isinstance(value, (list, tuple)):
        parts = [str(v) for v in value]
    else:
        parts = []
    for part in parts:
        lang = _normalize_language(part)
        if lang in {"zh", "en"} and lang not in out:
            out.append(lang)
    if not out:
        out = [str(x) for x in (fallback or ["zh", "en"]) if str(x) in {"zh", "en"}]
    return out or ["zh", "en"]


def _norm_plan_label(raw: Any, origin: str) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    data = dict(raw)
    rec = _normalize_label_record(data, origin)
    if rec is None:
        return None
    # Preserve all original plan fields (target positions, flags, etc.).
    for key, val in data.items():
        if key not in rec:
            rec[key] = val
    # Explicit target-language keys on a plan label.
    for key in ("target_language", "targetLanguage", "output_language", "target_lang", "output_lang", "language_version", "language"):
        if key in data and data.get(key) is not None:
            norm = _normalize_language(data.get(key))
            if norm:
                rec["target_language"] = norm
                break
    # Store target placement explicitly.  x/y/position remain source-search
    # hints unless a target_* / new_* / target_position key is used.
    for key in ("target_position", "new_position", "output_position", "place", "place_at"):
        pos = _parse_position_value(data.get(key))
        if pos and pos.get("x") is not None and pos.get("y") is not None:
            rec["target_x"] = pos["x"]
            rec["target_y"] = pos["y"]
            break
    for key in ("target_x", "new_x", "output_x", "out_x", "targetx"):
        if data.get(key) is not None and _first_number(data.get(key), None) is not None:
            rec["target_x"] = _first_number(data.get(key), None)
            break
    for key in ("target_y", "new_y", "output_y", "out_y", "targety"):
        if data.get(key) is not None and _first_number(data.get(key), None) is not None:
            rec["target_y"] = _first_number(data.get(key), None)
            break
    # Search location aliases.
    for key in ("search_position", "search_bbox", "search_x", "search_y"):
        if data.get(key) is not None:
            rec[key] = data.get(key)
    return rec


def _raw_plan_labels_from_value(value: Any, origin: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if value is None:
        return out
    if isinstance(value, str):
        # A label may be supplied as a two-column pair string; rarely; ignore.
        return out
    if isinstance(value, Mapping):
        # Single record?
        key_set = {_norm_key(k) for k in value.keys()}
        target_like = {_norm_key(x) for x in TARGET_KEYS + ZH_KEYS + EN_KEYS}
        single = bool(key_set & target_like) and not (len(value) <= 2 and all(_scalar(v) is not None for v in value.values()) and not any(_norm_key(k) in {"id", "source", "old", "from", "original", "text"} for k in value.keys()))
        if single:
            out.append(dict(value))
            return out
        for key, val in value.items():
            if _norm_key(key) in RESERVED_TOP_KEYS:
                continue
            if isinstance(val, Mapping):
                rec = dict(val)
                rec.setdefault("source", _scalar(key))
                out.append(rec)
            elif isinstance(val, (str, int, float)):
                out.append({"source": _scalar(key), "target": _scalar(val)})
            elif isinstance(val, list):
                # A list value plus a source key; rare.  Keep the list as
                # multiple target variants only if records are mappings.
                for item in val:
                    if isinstance(item, Mapping):
                        rec = dict(item)
                        rec.setdefault("source", _scalar(key))
                        out.append(rec)
        return out
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, Mapping):
                out.append(dict(item))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                out.append({"source": _scalar(item[0]), "target": _scalar(item[1])})
    return out


def _collect_plan_labels(plan: Mapping[str, Any], figures: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    raw_items: list[tuple[Any, str, str | None]] = []
    global_keys = ("labels", "corrections", "replacements", "text_map", "label_map", "text_corrections", "label_corrections", "translations", "annotations")
    for key in global_keys:
        if key in plan and plan.get(key) is not None:
            for item in _raw_plan_labels_from_value(plan.get(key), f"plan.{key}"):
                raw_items.append((item, f"plan.{key}", None))
    for fig in figures:
        fig_id = str(fig.get("id") or "")
        for key in global_keys:
            if key in fig and fig.get(key) is not None:
                for item in _raw_plan_labels_from_value(fig.get(key), f"plan.figure[{fig_id}].{key}"):
                    raw_items.append((item, f"plan.figure[{fig_id}].{key}", fig_id or None))
    labels: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str, str, str]] = set()
    for raw, origin, fig_id in raw_items:
        label = _norm_plan_label(raw, origin)
        if label is None:
            continue
        if fig_id and not label.get("figure"):
            label["figure"] = fig_id
        key = (
            str(label.get("figure") or ""),
            str(label.get("element_id") or label.get("id") or ""),
            str(label.get("source") or ""),
            str(label.get("target") or ""),
            str(label.get("zh") or ""),
            str(label.get("en") or ""),
            json.dumps(label.get("position") or label.get("bbox") or label.get("search_x") or "", ensure_ascii=False, default=str),
        )
        if key in seen:
            continue
        seen.add(key)
        label["_plan_index"] = len(labels)
        labels.append(label)
    return labels


def _term_records_from_value(value: Any, origin: str, base_dirs: Sequence[Path]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if value is None:
        return out
    if isinstance(value, str):
        p = _resolve(value, base_dirs)
        if p is not None:
            if p.suffix.lower() in {".csv", ".tsv", ".psv"}:
                out.extend(_entries_from_csv(p, _file_rel(p, base_dirs[0]) if base_dirs else str(p)))
            elif p.suffix.lower() in {".json", ".yaml", ".yml"}:
                obj = _load_structured(p)
                if isinstance(obj, (Mapping, list)):
                    entries, _ = _walk_for_label_entries(obj, str(p), None, _terms_name(p.name), 0)
                    out.extend(entries)
        return out
    if isinstance(value, Mapping):
        if any(_norm_key(k) in {_norm_key(x) for x in TARGET_KEYS + ZH_KEYS + EN_KEYS + SOURCE_KEYS} for k in value.keys()):
            raw = _normalize_label_record(value, origin)
            if raw:
                out.append(raw)
            return out
        for key, val in value.items():
            if isinstance(val, (str, int, float)):
                out.append({"source": _scalar(key), "target": _scalar(val), "origin": origin})
            elif isinstance(val, Mapping):
                rec = dict(val)
                rec.setdefault("source", _scalar(key))
                normalized = _normalize_label_record(rec, origin)
                if normalized:
                    out.append(normalized)
        return out
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, Mapping):
                normalized = _normalize_label_record(item, origin)
                if normalized:
                    normalized["origin"] = origin
                    out.append(normalized)
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                rec = {"source": _scalar(item[0]), "target": _scalar(item[1])}
                normalized = _normalize_label_record(rec, origin)
                if normalized:
                    out.append(normalized)
    return out


def _collect_plan_terms(plan: Mapping[str, Any], base_dirs: Sequence[Path]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for key in ("terms", "terms_map", "glossary", "terminology"):
        if plan.get(key) is not None:
            records.extend(_term_records_from_value(plan.get(key), f"plan.{key}", base_dirs))
    # Deduplicate terms.
    seen: set[tuple[str, str, str, str]] = set()
    out: list[dict[str, Any]] = []
    for t in records:
        key = (str(t.get("source") or ""), str(t.get("target") or ""), str(t.get("zh") or ""), str(t.get("en") or ""))
        if not key[0] or not any(key[1:]) or key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


def _label_target_language(label: Mapping[str, Any], figure: Mapping[str, Any], plan_default: str) -> str:
    for source in (
        label.get("target_language"), label.get("language"), label.get("target_lang"), label.get("output_language"), label.get("language_version"),
        figure.get("target_language"), figure.get("language"), figure.get("target_lang"), figure.get("output_language"), figure.get("language_version"),
    ):
        if source is None:
            continue
        lang = _normalize_language(source)
        if lang:
            return lang
    return plan_default or "source"


def _label_order(label: Mapping[str, Any], figure: Mapping[str, Any], plan: Mapping[str, Any]) -> list[str]:
    for source in (label.get("language_order"), label.get("order"), figure.get("language_order"), plan.get("language_order")):
        if source is not None:
            order = _standardize_language_order(source)
            if order:
                return order
    return ["zh", "en"]


def _label_constraint(label: Mapping[str, Any], figure: Mapping[str, Any], plan: Mapping[str, Any], key: str, default: Any = None) -> Any:
    for source in (label, figure, plan):
        if source.get(key) is not None:
            return source.get(key)
    return default


def _term_target_for_language(term: Mapping[str, Any], language: str, source_text: str = "") -> str | None:
    target = term.get("target") if isinstance(term.get("target"), str) and term.get("target").strip() else None
    en = term.get("en") if isinstance(term.get("en"), str) and term.get("en").strip() else None
    zh = term.get("zh") if isinstance(term.get("zh"), str) and term.get("zh").strip() else None
    if language in {"en", "en-source-fallback"}:
        return en or target
    if language in {"zh", "zh-source-fallback"}:
        return zh or target
    if language == "bilingual":
        if target and _has_cjk(target) and _has_latin(target):
            return target
        if target:
            return target
        # A bilingual table may be used for non-target labels whose language is
        # already fixed; keep that language rather than inserting mixed text.
        if zh and en:
            return zh if _has_cjk(source_text) and not _has_latin(source_text) else en
        return zh or en
    # source / correction-only: prefer the explicit target, else use the same
    # script as the source label.
    if target:
        return target
    if zh and en:
        return zh if _has_cjk(source_text) and not _has_latin(source_text) else en
    return zh or en


def _apply_terms_to_blocks(blocks: Sequence[Mapping[str, Any]], terms: Sequence[Mapping[str, Any]], plan: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    out = [dict(b) for b in blocks]
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    for b in out:
        lang = str(b.get("lang") or "source")
        text = str(b.get("text") or "")
        for term in terms:
            src = term.get("source")
            if not isinstance(src, str) or not src or src not in text:
                continue
            tgt = _term_target_for_language(term, lang, text)
            if not tgt:
                warnings.append(f"term {src!r} has no target string for language {lang}; skipped")
                continue
            n = text.count(src)
            text = text.replace(src, tgt)
            events.append({"source": src, "target": tgt, "count": n, "language": lang, "where": "target"})
        b["text"] = text
    return out, events, warnings


def _auto_fit_flag(label: Mapping[str, Any], figure: Mapping[str, Any], plan: Mapping[str, Any], max_height: Any, plan_font: Mapping[str, Any]) -> bool:
    for source in (label, figure, plan):
        if "auto_fit" in source and isinstance(source.get("auto_fit"), bool):
            return bool(source.get("auto_fit"))
    if max_height is None:
        return False
    explicit_size = any(x is not None for x in (label.get("font_size"), plan_font.get("size"), plan_font.get("zh_size"), plan_font.get("en_size")))
    return not explicit_size


def _fit_and_wrap_blocks(
    blocks: Sequence[Mapping[str, Any]],
    *,
    max_width: Any,
    max_height: Any,
    auto_fit: bool,
    min_font_size: Any,
    letter_spacing: float,
    label: Mapping[str, Any],
    figure: Mapping[str, Any],
    plan: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    warnings: list[str] = []
    base_blocks = [dict(b) for b in blocks]
    for b in base_blocks:
        fs = _first_number(b.get("effective_font_size"), _first_number(b.get("font_size"), 16.0)) or 16.0
        b["_base_effective"] = fs
    base_sizes = [float(b["_base_effective"]) for b in base_blocks] or [16.0]
    min_default = max(7.0, min(base_sizes) * 0.65)
    min_size_num = _first_number(min_font_size, None)
    if min_size_num is None:
        min_size_num = _first_number(_label_constraint(label, figure, plan, "min_font_size", None), None)
    if min_size_num is None:
        min_size_num = _first_number(plan.get("min_font_size"), None)
    if min_size_num is None:
        min_size_num = min_default
    min_size_num = max(1.0, min_size_num)
    max_width_num = _first_number(max_width, None)
    max_height_num = _first_number(max_height, None)

    def layout(scale: float, apply_size: bool) -> tuple[list[dict[str, Any]], float, float]:
        tmp: list[dict[str, Any]] = []
        for b in base_blocks:
            c = dict(b)
            fs = float(c["_base_effective"]) * scale
            c["effective_font_size"] = fs
            if apply_size:
                c["font_size"] = f"{fs:.3f}".rstrip("0").rstrip(".")
            tmp.append(c)
        lines = _wrap_blocks(tmp, max_width_num, letter_spacing)
        total_h = 0.0
        for ln in lines:
            fs = _first_number(ln.get("effective_font_size"), 16.0) or 16.0
            factor = _first_number(ln.get("line_height"), 1.2) or 1.2
            total_h += fs * max(0.8, factor)
        return lines, total_h, scale

    chosen: list[dict[str, Any]] | None = None
    chosen_scale = 1.0
    chosen_h = 0.0
    if max_height_num is not None and auto_fit:
        min_scale = min(1.0, max(0.05, min_size_num / max(1e-6, min(base_sizes))))
        scales: list[float] = []
        s = 1.0
        while s > min_scale + 1e-9:
            scales.append(s)
            s -= 0.05
        scales.append(min_scale)
        for sc in scales:
            lines, total_h, _ = layout(sc, sc < 0.999)
            if total_h <= max_height_num + 1e-6:
                chosen, chosen_scale, chosen_h = lines, sc, total_h
                break
        if chosen is None:
            lines, total_h, _ = layout(min_scale, True)
            chosen, chosen_scale, chosen_h = lines, min_scale, total_h
            warnings.append(f"text still exceeds max_height after auto-fit (required {total_h:.1f}px > {max_height_num:.1f}px)")
    else:
        lines, total_h, _ = layout(1.0, False)
        chosen, chosen_scale, chosen_h = lines, 1.0, total_h
        if max_height_num is not None and total_h > max_height_num + 1e-6:
            warnings.append(f"text height {total_h:.1f}px exceeds max_height {max_height_num:.1f}px; enable auto_fit or reduce line_height/font_size")
    if chosen is None:
        chosen = []
    # Remove helper keys from blocks returned for rendering.
    for b in chosen:
        b.pop("_base_effective", None)
    meta = {
        "max_width": max_width_num,
        "max_height": max_height_num,
        "auto_fit": bool(auto_fit),
        "scale": round(chosen_scale, 4),
        "total_height": round(chosen_h, 3),
        "wrapped": bool(max_width_num is not None),
        "lines": len(chosen),
    }
    if chosen_scale < 0.999:
        meta["auto_fit_applied"] = True
        warnings.append(f"auto-fit scaled label typography to {round(chosen_scale * 100, 1)}%")
    return chosen, meta, warnings


def _target_position_from_label(label: Mapping[str, Any]) -> tuple[Any, Any]:
    x = label.get("target_x")
    y = label.get("target_y")
    if x is None and y is None:
        for key in ("target_position", "new_position", "output_position", "place"):
            pos = _parse_position_value(label.get(key))
            if pos:
                x, y = pos.get("x"), pos.get("y")
                break
    x = _first_number(x, None)
    y = _first_number(y, None)
    return x, y


def _prepare_label_occurrence(
    label: Mapping[str, Any],
    info: Mapping[str, Any],
    method: str,
    figure: Mapping[str, Any],
    plan: Mapping[str, Any],
    plan_font: Mapping[str, Any],
    terms: Sequence[Mapping[str, Any]],
    figure_language: str,
    label_index: int,
) -> dict[str, Any]:
    language = _label_target_language(label, figure, figure_language)
    order = _label_order(label, figure, plan)
    blocks, used, issues = _derive_target_blocks(label, info, language, order, plan_font)
    result: dict[str, Any] = {
        "label": label,
        "info": info,
        "method": method,
        "language": language,
        "order": order,
        "label_index": label_index,
        "blocks": blocks,
        "languages_used": list(used),
        "issues": list(issues),
        "term_events": [],
        "warnings": [],
        "language_ok": True,
        "target_mode": "blocks",
        "expected_text": "",
        "expected_extracted": "",
        "target_options": {},
        "inline_replacement": None,
        "font_meta": {},
    }
    if issues:
        result["passed"] = False
        return result
    if not blocks:
        result["issues"].append("no target lines were produced")
        result["passed"] = False
        return result
    terms_apply_to = str(plan.get("terms_apply_to") or "non_target").casefold()
    apply_terms_to_target = terms_apply_to in {"all", "target"} and bool(terms)
    if apply_terms_to_target:
        blocks, term_events, term_warnings = _apply_terms_to_blocks(blocks, terms, plan)
        result["blocks"] = blocks
        result["term_events"] = term_events
        result["warnings"].extend(term_warnings)
    # Inline substring correction is used for whole-label source matches that
    # actually refer to a word/phrase inside the label.  For language version
    # conversions (en/zh/bilingual) substring fallback is deliberately disabled
    # by the matcher; only explicit substring/regex instructions or correction
    # mode reach this branch.
    explicit_sub = str(label.get("match") or "").strip().casefold() in {"substring", "contains", "term"}
    label_has_language_fields = bool(label.get("zh") or label.get("en"))
    can_inline = (
        method == "substring"
        and label.get("source") is not None
        and (
            explicit_sub
            or (not label_has_language_fields and language in {"source", "en", "zh"})
        )
        and len(blocks) == 1
        and "\n" not in str(blocks[0].get("text") or "")
    )
    if can_inline:
        source = str(label.get("source") or "")
        replacement = str(blocks[0].get("text") or "")
        original = str(info.get("text") or "")
        if source and source in original and original.replace(source, replacement) != original:
            expected = original.replace(source, replacement)
            result["target_mode"] = "inline_substring"
            result["inline_replacement"] = replacement
            result["expected_text"] = expected
            result["expected_extracted"] = expected
            result["target_options"] = {
                "source_text": source,
                "bilingual": False,
                "preserve_inline": True,
                "font_blocks": [dict(blocks[0])],
            }
            used_langs = {str(x).split("-source")[0] for x in used}
            if language == "en":
                result["language_ok"] = "en" in used_langs
            elif language == "zh":
                result["language_ok"] = "zh" in used_langs
            elif language == "bilingual":
                result["language_ok"] = False
            else:
                result["language_ok"] = True
            if not result["language_ok"]:
                result["issues"].append(f"target language {language} was not represented in the inline replacement")
                result["passed"] = False
            else:
                result["passed"] = True
            return result
    # Normal block layout.  Determine constraints and typography.
    max_width = _label_constraint(label, figure, plan, "max_width", None)
    max_height = _label_constraint(label, figure, plan, "max_height", None)
    letter_spacing = _first_number(_label_constraint(label, figure, plan, "letter_spacing", 0.0), 0.0) or 0.0
    auto_fit = _auto_fit_flag(label, figure, plan, max_height, plan_font)
    min_font_size = _label_constraint(label, figure, plan, "min_font_size", None)
    lines, font_meta, fit_warnings = _fit_and_wrap_blocks(
        blocks,
        max_width=max_width,
        max_height=max_height,
        auto_fit=auto_fit,
        min_font_size=min_font_size,
        letter_spacing=letter_spacing,
        label=label,
        figure=figure,
        plan=plan,
    )
    result["warnings"].extend(fit_warnings)
    result["font_meta"] = font_meta
    result["blocks"] = lines
    if not lines:
        result["issues"].append("layout produced no lines")
        result["passed"] = False
        return result
    expected_extracted = "".join(str(b.get("text") or "") for b in lines)
    result["expected_extracted"] = expected_extracted
    result["expected_text"] = "\n".join(str(b.get("text") or "") for b in lines)
    # Build render options.
    target_x, target_y = _target_position_from_label(label)
    options: dict[str, Any] = {
        "source_text": label.get("source"),
        "bilingual": language == "bilingual",
        "preserve_inline": bool(label.get("preserve_inline", True)),
        "vertical_anchor": _label_constraint(label, figure, plan, "vertical_anchor", "center"),
        "target_x": target_x,
        "target_y": target_y,
        "line_height": _label_constraint(label, figure, plan, "line_height", None),
        "text_anchor": _label_constraint(label, figure, plan, "text_anchor", None) or _label_constraint(label, figure, plan, "anchor", None),
        "dominant_baseline": _label_constraint(label, figure, plan, "dominant_baseline", None),
        "letter_spacing": letter_spacing,
        "force_tspans": bool(label.get("force_tspans", False)),
    }
    result["target_options"] = options
    result["passed"] = True
    # Language sanity: when a language version was explicitly requested, the
    # derived blocks must include it.  Numeric-only labels are language-neutral;
    # we trust the supplied field in that case.
    used_langs = {str(x).split("-source")[0] for x in used}
    language_ok = True
    if language == "en":
        language_ok = "en" in used_langs
    elif language == "zh":
        language_ok = "zh" in used_langs
    elif language == "bilingual":
        language_ok = ("zh" in used_langs and "en" in used_langs) or any(str(x).startswith("bilingual") for x in used)
    result["language_ok"] = language_ok
    if not language_ok:
        result["issues"].append(f"target language {language} was not fully represented in the rendered lines")
        result["passed"] = False
    return result


def _resolved_label_figure_filter(label: Mapping[str, Any], figure: Mapping[str, Any]) -> bool:
    wanted = _label_figure_filter(label)
    if not wanted:
        return True
    aliases = _figure_aliases(figure)
    return wanted in aliases or any(wanted in a or a in wanted for a in aliases if a)


# ---------------------------------------------------------------------------
# Figure specs and external raster handling
# ---------------------------------------------------------------------------


def _out_rel_path(out_dir: Path, value: Any, default: str) -> str:
    raw = str(value if value not in (None, "") else default).replace("\\", "/")
    p = Path(raw)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(out_dir.resolve())
        except Exception:
            p = Path("_named_outputs") / p.name
    parts = [part for part in p.parts if part not in ("", ".")]
    if any(part == ".." for part in parts):
        parts = [part for part in parts if part != ".."]
        parts.insert(0, "_sanitized")
    if not parts:
        parts = [default]
    return Path(*parts).as_posix()


def _source_candidate_paths(fig: Mapping[str, Any], mode: str) -> list[Any]:
    keys: list[str]
    if mode in {"external", "image", "raster", "image_edit", "external_image"}:
        keys = ["source_image", "source_png", "source_pdf", "input", "image", "input_image", "source", "source_file", "source_svg"]
    else:
        keys = ["source_svg", "input", "source", "svg", "source_file", "source_path"]
    out: list[Any] = []
    for key in keys:
        val = fig.get(key)
        if val:
            out.append(val)
    return out


def _find_profile_figure(profile: Mapping[str, Any], fig: Mapping[str, Any], mode: str) -> Path | None:
    raw = str(fig.get("input") or fig.get("source_svg") or fig.get("source_image") or fig.get("source") or "")
    base = Path(raw).name.casefold()
    stem = Path(raw).stem.casefold()
    for key in ("svg_figures", "raster_figures", "other_images"):
        for f in profile.get(key) or []:
            p = Path(f.get("path") or "")
            if base and p.name.casefold() == base:
                return p
            if stem and p.stem.casefold() == stem and (mode == "svg") == (key == "svg_figures"):
                return p
    return None


def _resolve_figure_specs(
    plan: Mapping[str, Any],
    profile: Mapping[str, Any],
    case_dir: Path,
    plan_dir: Path,
    work_dir: Path,
    out_dir: Path,
    plan_language: str,
) -> list[dict[str, Any]]:
    raw_figures = plan.get("figures") or []
    if not raw_figures:
        # A plan with no figure list: fall back to the automatic figure list.
        auto = _plan_figure_defaults(profile, plan_language, profile.get("required_files") or [])
        raw_figures = auto
    specs: list[dict[str, Any]] = []
    used_ids: Counter = Counter()
    for i, raw in enumerate(raw_figures):
        if not isinstance(raw, Mapping):
            continue
        mode = str(raw.get("mode") or ("svg" if raw.get("source_svg") or raw.get("input") else "external")).lower()
        if mode in {"image", "image_edit", "raster"}:
            mode = "external"
        if mode not in {"svg", "external"}:
            mode = "svg" if "svg" in mode else "external"
        fig_id = _safe_slug(raw.get("id") or f"figure_{i+1}")
        used_ids[fig_id] += 1
        if used_ids[fig_id] > 1:
            fig_id = f"{fig_id}_{used_ids[fig_id]}"
        # Source resolution.
        source_path: Path | None = None
        search_dirs = [case_dir, plan_dir, work_dir, out_dir]
        for val in _source_candidate_paths(raw, mode):
            source_path = _resolve(val, search_dirs)
            if source_path is not None:
                break
        if source_path is None:
            source_path = _find_profile_figure(profile, raw, mode)
        source_svg = raw.get("source_svg") or raw.get("input") or raw.get("source")
        if mode == "svg":
            if source_path is None or source_path.suffix.lower() != ".svg":
                # An SVG source may be named by another key; try profile again.
                maybe = _resolve(source_svg, search_dirs) if source_svg else None
                if maybe is not None and maybe.suffix.lower() == ".svg":
                    source_path = maybe
        out_svg_rel = _out_rel_path(out_dir, raw.get("output_svg"), f"figures/{fig_id}.svg") if mode == "svg" or raw.get("output_svg") else None
        # An external raster result can still name an output_png/output_pdf; use
        # raw keys if supplied.
        out_png_val = raw.get("output_png")
        if out_png_val is False or (isinstance(raw, Mapping) and "output_png" in raw and raw.get("output_png") is None):
            out_png_rel = None
        else:
            out_png_rel = _out_rel_path(out_dir, out_png_val, f"figures/{fig_id}.png")
        if mode == "external" and raw.get("output_svg"):
            out_svg_rel = _out_rel_path(out_dir, raw.get("output_svg"), f"figures/{fig_id}.svg")
        if mode == "external" and raw.get("output_pdf"):
            out_pdf_rel = _out_rel_path(out_dir, raw.get("output_pdf"), f"figures/{fig_id}.pdf")
        else:
            out_pdf_rel = None
        target_language = _normalize_language(raw.get("target_language") or raw.get("language") or raw.get("target_lang") or raw.get("output_language") or raw.get("language_version")) or plan_language
        specs.append({
            "id": fig_id,
            "raw": dict(raw),
            "mode": mode,
            "source_path": source_path,
            "source_svg_path": source_path if (source_path and source_path.suffix.lower() == ".svg") else None,
            "source_image_path": source_path if (source_path and source_path.suffix.lower() != ".svg") else None,
            "target_language": target_language,
            "output_svg": out_svg_rel,
            "output_png": out_png_rel,
            "output_pdf": out_pdf_rel,
            "index": i,
        })
    return specs


# ---------------------------------------------------------------------------
# External image prompts (used only when the source is raster/flattened)
# ---------------------------------------------------------------------------


def _prompt_text_for_figure(spec: Mapping[str, Any], labels: Sequence[Mapping[str, Any]], terms: Sequence[Mapping[str, Any]], plan: Mapping[str, Any], plan_font: Mapping[str, Any]) -> str:
    lang = _normalize_language(spec.get("target_language") or plan.get("target_language") or "source") or "source"
    lines: list[str] = []
    lines.append("Edit the scientific figure using the provided source image as the strict visual reference.")
    lines.append("Replace ONLY the listed text labels. Preserve every other object, color, arrow, line, panel, symbol, legend, layout, and scientific relationship unchanged.")
    lines.append("Do not add, remove, or reinterpret any scientific content. Do not introduce any watermark or extra language version not requested.")
    if lang == "source":
        lines.append("Requested language treatment: keep the existing label language; correct only the listed spelling/unit/symbol text.")
    else:
        lines.append(f"Requested label language version: {lang}.")
    font_bits: list[str] = []
    if plan_font.get("zh_family") or plan_font.get("zh_size"):
        font_bits.append(f"Chinese: {plan_font.get('zh_family') or 'same as source'} {plan_font.get('zh_size') or ''}".rstrip())
    if plan_font.get("en_family") or plan_font.get("en_size"):
        font_bits.append(f"English: {plan_font.get('en_family') or 'same as source'} {plan_font.get('en_size') or ''}".rstrip())
    if plan_font.get("family") or plan_font.get("size"):
        font_bits.append(f"Required font: {plan_font.get('family') or ''} {plan_font.get('size') or ''}".rstrip())
    if font_bits:
        lines.append("Font requirements: " + "; ".join(font_bits) + ".")
    lines.append("")
    for i, lab in enumerate(labels, start=1):
        source = lab.get("source") or lab.get("label_name") or lab.get("id") or "target label"
        label_lang = _label_target_language(lab, spec, lang)
        label_order = _label_order(lab, spec, plan)
        pseudo = {"text": str(lab.get("source") or ""), "font_size": 16}
        blocks, _used, _issues = _derive_target_blocks(lab, pseudo, label_lang, label_order, plan_font)
        if blocks and terms and str(plan.get("terms_apply_to") or "non_target").casefold() in {"all", "target"}:
            blocks, _ev, _warn = _apply_terms_to_blocks(blocks, terms, plan)
        if blocks:
            target_lines = [str(b.get("text") or "") for b in blocks]
        elif isinstance(lab.get("target"), str) and lab.get("target").strip():
            target_lines = [lab["target"]]
        else:
            target_lines = []
        position = lab.get("position") or lab.get("bbox")
        lines.append(f"{i}. Current label text: {source}")
        if not target_lines:
            lines.append("   New text: [MISSING in the case table for the requested language; do not invent]")
        elif len(target_lines) == 1:
            lines.append(f"   New text: {target_lines[0]}")
        else:
            lines.append(f"   New text ({len(target_lines)} lines — render these lines in this order):")
            for j, tl in enumerate(target_lines, start=1):
                lines.append(f"      {j}. {tl}")
        if position is not None:
            lines.append(f"   Location hint (source coordinates): {json.dumps(position, ensure_ascii=False)}")
        if lab.get("font_family") or lab.get("font_size"):
            lines.append(f"   Font: {(lab.get('font_family') or '')} {(lab.get('font_size') or '')}".rstrip())
    if terms:
        lines.append("")
        lines.append("Terminology corrections from the case table (apply consistently where those source terms appear):")
        for t in terms:
            src = t.get("source")
            if lang == "en":
                tgt = t.get("en") or t.get("target")
            elif lang == "zh":
                tgt = t.get("zh") or t.get("target")
            elif lang == "bilingual":
                if t.get("zh") and t.get("en"):
                    tgt = f"Chinese: {t['zh']}; English: {t['en']}"
                else:
                    tgt = t.get("target") or t.get("zh") or t.get("en")
            else:
                tgt = t.get("target")
            if src and tgt:
                lines.append(f"- {src} -> {tgt}")
    lines.append("")
    lines.append("Render only the 'New text' lines in the image; do not render the words 'Current', 'New', numbering, tags, or these instructions. Use clear, readable typography with sufficient spacing and no overlap/occlusion. Keep all labels inside the figure. Return a high-resolution image matching the original canvas, content, and aspect ratio exactly.")
    return "\n".join(lines)


def _write_external_requests(out_dir: Path, specs: Sequence[Mapping[str, Any]], labels: Sequence[Mapping[str, Any]], terms: Sequence[Mapping[str, Any]], plan: Mapping[str, Any], plan_font: Mapping[str, Any]) -> list[str]:
    requests = []
    for spec in specs:
        if spec.get("mode") != "external":
            continue
        label_set = []
        for lab in labels:
            if _resolved_label_figure_filter(lab, spec):
                label_set.append(lab)
        prompt = str(spec.get("raw", {}).get("image_model_prompt") or "") or _prompt_text_for_figure(spec, label_set, terms, plan, plan_font)
        requests.append({
            "figure_id": spec.get("id"),
            "source_image": str(spec.get("source_path") or ""),
            "target_language": spec.get("target_language"),
            "output_png": spec.get("output_png") or spec.get("output_pdf"),
            "prompt": prompt,
            "instructions": "Call the runtime image generation/editing tool with the source image and this prompt. Inspect the result visually, verify every target label against the case table, save the edited image, then add edited_image to this figure in the plan and rerun apply. Label checks for raster edits are recorded as agent-visual verification, not automatic OCR.",
        })
    paths: list[str] = []
    if requests:
        p = out_dir / "image_edit_requests.json"
        _write_json(p, {"schema_version": "figure-text-image-requests/1", "case_id": plan.get("case_id"), "requests": requests})
        paths.append("image_edit_requests.json")
    return paths


# ---------------------------------------------------------------------------
# Label checking, output artifact builders
# ---------------------------------------------------------------------------


def _label_check_record(
    label: Mapping[str, Any],
    info: Mapping[str, Any],
    output_info: Mapping[str, Any] | None,
    occurrence: Mapping[str, Any],
    figure_id: str,
    label_index: int,
) -> dict[str, Any]:
    issues = list(occurrence.get("issues") or [])
    expected = str(occurrence.get("expected_text") or "")
    expected_extracted = str(occurrence.get("expected_extracted") or "")
    actual_text = str(output_info.get("text") or "") if output_info else ""
    actual_norm = _nfc(actual_text)
    expected_norm = _nfc(expected_extracted)
    passed = bool(occurrence.get("passed"))
    if output_info is None:
        passed = False
        issues.append("output text element was not found after writing")
    elif actual_norm != expected_norm:
        if _collapse(actual_text) == _collapse(expected_extracted):
            # Whitespace-only difference: preserve the label check pass but
            # flag the exact discrepancy for the Agent.
            issues.append("whitespace differs between expected and output text")
        else:
            passed = False
            issues.append("output text does not match the expected target label")
            issues.append(f"expected={expected_extracted!r}; actual={actual_text!r}")
    if occurrence.get("language_ok") is False:
        passed = False
    if occurrence.get("target_mode") == "blocks" and len(occurrence.get("blocks") or []) > 1:
        actual_lines = int(output_info.get("line_count") or 1) if output_info else 0
        expected_lines = len(occurrence.get("blocks") or [])
        if actual_lines < expected_lines:
            passed = False
            issues.append(f"expected {expected_lines} lines but output has {actual_lines}")
    font_used = None
    for b in occurrence.get("blocks") or []:
        if b.get("font_family") or b.get("font_size"):
            font_used = {k: b.get(k) for k in ("font_family", "font_size", "font_weight", "line_height")}
            break
    expected_lines = [str(b.get("text") or "") for b in (occurrence.get("blocks") or [])]
    actual_lines: list[str] = []
    try:
        el_out = output_info.get("element") if output_info else None
        if el_out is not None:
            direct_tspans = [c for c in list(el_out) if svg._local(c.tag) == "tspan"]
            if direct_tspans:
                actual_lines = ["".join(c.itertext()) for c in direct_tspans]
    except Exception:
        actual_lines = []
    if not actual_lines:
        actual_lines = [actual_text] if actual_text else []
    record = {
        "kind": "label",
        "label_id": label.get("id") or label.get("label_name") or f"label_{label_index}",
        "label_name": label.get("label_name"),
        "origin": label.get("origin"),
        "figure_id": figure_id,
        "input_index": info.get("index"),
        "output_index": output_info.get("index") if output_info else None,
        "element_id": info.get("id") or info.get("data_label") or None,
        "source_text": info.get("text"),
        "expected_text": expected,
        "expected_extracted_text": expected_extracted,
        "expected_lines": expected_lines,
        "actual_text": actual_text,
        "actual_extracted_text": actual_text,
        "actual_lines": actual_lines,
        "passed": passed,
        "issues": issues,
        "match_method": occurrence.get("method"),
        "target_mode": occurrence.get("target_mode"),
        "target_language": occurrence.get("language"),
        "languages_used": occurrence.get("languages_used") or [],
        "language_ok": occurrence.get("language_ok"),
        "line_count": len(occurrence.get("blocks") or []) if occurrence.get("target_mode") == "blocks" else None,
        "font_used": font_used,
        "term_events": occurrence.get("term_events") or [],
        "warnings": occurrence.get("warnings") or [],
        "font_meta": occurrence.get("font_meta") or {},
        "bbox_estimate": _estimated_bbox(output_info) if output_info else None,
        "target_position": {
            "x": occurrence.get("target_options", {}).get("target_x"),
            "y": occurrence.get("target_options", {}).get("target_y"),
        },
    }
    return record


def _build_label_check_object(
    case_id: str,
    target_language: str,
    figures: Sequence[Mapping[str, Any]],
    failures: Sequence[Mapping[str, Any]],
    unmatched: Sequence[Mapping[str, Any]],
    terms_summary: Mapping[str, Any],
    language_evidence: Any,
) -> dict[str, Any]:
    all_records: list[dict[str, Any]] = []
    for f in figures:
        all_records.extend(f.get("labels") or [])
        all_records.extend(f.get("term_changes") or [])
    passed = bool(all_records) and not failures and not unmatched and all(bool(r.get("passed")) for r in all_records)
    # Term-only cases are covered by the term records; an empty record set means
    # no label or term instruction produced a verifiable output.
    summary = {
        "labels_total": len(all_records),
        "labels_passed": sum(1 for r in all_records if r.get("passed")),
        "labels_failed": sum(1 for r in all_records if not r.get("passed")),
        "explicit_labels_total": sum(1 for r in all_records if r.get("kind") == "label"),
        "term_changes": sum(1 for r in all_records if r.get("kind") == "term"),
        "unmatched_label_instructions": len(unmatched),
        "failures": len(failures),
        "figures_checked": len(figures),
    }
    return {
        "schema_version": LABEL_SCHEMA,
        "case_id": case_id,
        "target_language": target_language,
        "language_evidence": language_evidence,
        "passed": bool(passed),
        "summary": summary,
        "figures": [dict(f) for f in figures],
        "labels": all_records,
        "label_records": [r for r in all_records if r.get("kind") == "label"],
        "term_changes": [r for r in all_records if r.get("kind") == "term"],
        "unmatched_labels": [dict(x) for x in unmatched],
        "failures": [dict(x) for x in failures],
        "terms": dict(terms_summary or {}),
    }


def _label_check_csv_rows(label_check: Mapping[str, Any]) -> list[list[Any]]:
    headers = ["kind", "label_id", "figure_id", "element_id", "source_text", "expected_text", "actual_text", "passed", "match_method", "target_mode", "target_language", "issues"]
    rows: list[list[Any]] = [headers]
    for fig in label_check.get("figures") or []:
        for rec in (fig.get("labels") or []):
            rows.append([
                rec.get("kind", "label"), rec.get("label_id"), rec.get("figure_id"), rec.get("element_id"),
                rec.get("source_text"), rec.get("expected_text"), rec.get("actual_text"), rec.get("passed"),
                rec.get("match_method"), rec.get("target_mode"), rec.get("target_language"),
                "; ".join(str(x) for x in (rec.get("issues") or [])),
            ])
        for rec in (fig.get("term_changes") or []):
            rows.append([
                "term", rec.get("label_id"), rec.get("figure_id"), rec.get("element_id"),
                rec.get("source_text"), rec.get("expected_text"), rec.get("actual_text"), rec.get("passed"),
                rec.get("match_method", "term_scan"), "term", rec.get("target_language"),
                "; ".join(str(x) for x in (rec.get("issues") or [])),
            ])
    for rec in label_check.get("unmatched_labels") or []:
        rows.append(["unmatched_label", rec.get("label_id"), rec.get("figure_id") or "", "", rec.get("source_text"), rec.get("expected_text"), "", False, "", "", rec.get("target_language"), "; ".join(str(x) for x in (rec.get("issues") or []))])
    return rows


def _write_csv_file(path: Path, rows: Sequence[Sequence[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerows(rows)


def _build_font_config(
    case_id: str,
    target_language: str,
    plan: Mapping[str, Any],
    plan_font: Mapping[str, Any],
    profile: Mapping[str, Any],
    figure_checks: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    label_fonts: list[dict[str, Any]] = []
    for fig in figure_checks:
        for rec in fig.get("labels") or []:
            if rec.get("font_used"):
                label_fonts.append({
                    "figure_id": rec.get("figure_id"), "label_id": rec.get("label_id"),
                    "target_language": rec.get("target_language"), "font": rec.get("font_used"),
                })
    return {
        "schema_version": FONT_SCHEMA,
        "case_id": case_id,
        "target_language": target_language,
        "language_order": plan.get("language_order") or ["zh", "en"],
        "plan_font": dict(plan_font or {}),
        "font_hints": profile.get("font_candidates") or [],
        "label_fonts": label_fonts,
        "notes": [
            "Only target labels were restyled; non-target graphics and text were left untouched.",
            "If a font family is absent on the rendering system, SVG/CSS fallback may be used; add the requested font file to the runtime environment for exact glyph matching.",
        ],
    }


def _semantic_contract_alias(name: str) -> str | None:
    return _semantic_artifact_alias(name)


def _copy_if_needed(src: Path, dst: Path) -> bool:
    try:
        if not src.exists() or not src.is_file():
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.resolve() == dst.resolve():
            return True
        shutil.copy2(src, dst)
        return True
    except Exception:
        return False


def _contract_file_alias_source(required: str, out_dir: Path, figure_specs: Sequence[Mapping[str, Any]], primary_outputs: Mapping[str, str]) -> Path | None:
    """Find a generated artifact for a contract-required path."""
    rel = str(required).replace("\\", "/")
    suffix = Path(rel).suffix.casefold()
    # Exact or basename match first.
    target = out_dir / rel
    if target.exists():
        return target
    base = Path(rel).name.casefold()
    for p in out_dir.rglob("*"):
        if p.is_file() and p.name.casefold() == base:
            return p
    alias = _semantic_artifact_alias(rel)
    if alias in primary_outputs:
        src = out_dir / primary_outputs[alias]
        if src.exists():
            return src
    if suffix in {".svg", ".png", ".jpg", ".jpeg", ".webp", ".pdf", ".tif", ".tiff"}:
        # Try matching by source stem, language token, or order.
        gen_paths: list[Path] = []
        for spec in figure_specs:
            for key in ("output_svg", "output_png", "output_pdf"):
                v = spec.get(key)
                if v:
                    p = out_dir / v
                    if p.exists():
                        gen_paths.append(p)
        typed = [p for p in gen_paths if p.suffix.casefold() == suffix]
        if not typed and suffix in {".jpg", ".jpeg", ".webp", ".tif", ".tiff"}:
            # A PNG can be converted to these formats if Pillow is available.
            typed = [p for p in gen_paths if p.suffix.casefold() == ".png"]
        if len(typed) == 1:
            return typed[0]
        if typed:
            req_stem = Path(rel).stem.casefold()
            req_tokens = {t for t in re.split(r"[_\-.]+", req_stem) if t}
            for p in typed:
                toks = {t for t in re.split(r"[_\-.]+", p.stem.casefold()) if t}
                if req_tokens and toks and (req_tokens & toks):
                    return p
            # Order fallback only when counts are equal and no better mapping.
            return typed[0] if len(typed) == 1 else None
    return None


def _maybe_convert_image(src: Path, dst: Path) -> bool:
    if src.suffix.casefold() == dst.suffix.casefold():
        return _copy_if_needed(src, dst)
    try:
        from PIL import Image  # type: ignore
        dst.parent.mkdir(parents=True, exist_ok=True)
        img = Image.open(src)
        if dst.suffix.casefold() in {".jpg", ".jpeg"}:
            img = img.convert("RGB")
        img.save(dst)
        return True
    except Exception:
        pass
    # ImageMagick fallback.
    exe = shutil.which("magick")
    if exe:
        try:
            p = __import__("subprocess").run([exe, str(src), str(dst)], stdout=__import__("subprocess").DEVNULL, stderr=__import__("subprocess").DEVNULL, timeout=120)
            if p.returncode == 0 and dst.exists():
                return True
        except Exception:
            pass
    return False


# ---------------------------------------------------------------------------
# Per-figure processing
# ---------------------------------------------------------------------------


def _figure_view(spec: Mapping[str, Any]) -> dict[str, Any]:
    raw = dict(spec.get("raw") or {})
    raw.update({
        "id": spec.get("id"),
        "mode": spec.get("mode"),
        "target_language": spec.get("target_language"),
        "source_svg": str(spec.get("source_svg_path") or spec.get("source_path") or "") or None,
        "input": str(spec.get("source_path") or "") or None,
        "output_svg": spec.get("output_svg"),
        "output_png": spec.get("output_png"),
        "output_pdf": spec.get("output_pdf"),
    })
    return raw


def _allow_substring_for_label(label: Mapping[str, Any], language: str) -> bool:
    explicit = str(label.get("match") or "").strip().casefold()
    if explicit in {"substring", "contains", "term"}:
        return True
    if label.get("zh") or label.get("en"):
        return False
    return language in {"source", "en", "zh"}


def _occurrence_signature(occ: Mapping[str, Any]) -> str:
    opts = occ.get("target_options") or {}
    blocks = [
        {k: b.get(k) for k in ("lang", "text", "font_family", "font_size", "font_weight", "line_height")}
        for b in (occ.get("blocks") or [])
    ]
    payload = {
        "expected": occ.get("expected_extracted"),
        "mode": occ.get("target_mode"),
        "blocks": blocks,
        "target_x": opts.get("target_x"),
        "target_y": opts.get("target_y"),
        "text_anchor": opts.get("text_anchor"),
        "dominant_baseline": opts.get("dominant_baseline"),
        "vertical_anchor": opts.get("vertical_anchor"),
        "letter_spacing": opts.get("letter_spacing"),
        "bilingual": opts.get("bilingual"),
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _apply_extra_layout_options(el: ET.Element, options: Mapping[str, Any], info: Mapping[str, Any]) -> None:
    if options.get("text_anchor"):
        el.set("text-anchor", str(options.get("text_anchor")))
    if options.get("dominant_baseline"):
        el.set("dominant-baseline", str(options.get("dominant_baseline")))
    if options.get("letter_spacing") not in (None, 0, 0.0):
        style = _parse_style_declarations(el.get("style"))
        style["letter-spacing"] = str(options.get("letter_spacing"))
        _set_style_declarations(el, style)
    if options.get("target_x") is not None:
        # Do not override a coordinate that was already written for tspans;
        # this is mainly for inline replacements.
        children = [c for c in list(el) if svg._local(c.tag) == "tspan"]
        if not children:
            el.set("x", _fmt_num(options.get("target_x")))
    if options.get("target_y") is not None:
        children = [c for c in list(el) if svg._local(c.tag) == "tspan"]
        if not children:
            el.set("y", _fmt_num(options.get("target_y")))


def _apply_inline_occurrence(occ: Mapping[str, Any], info: Mapping[str, Any], root: ET.Element) -> None:
    el = info["element"]
    source = str(occ.get("target_options", {}).get("source_text") or occ.get("label", {}).get("source") or "")
    replacement = str(occ.get("inline_replacement") or "")
    expected = str(occ.get("expected_extracted") or "")
    ok = bool(source and replacement and _replace_text_nodes(el, source, replacement))
    if not ok or _nfc("".join(el.itertext())) != _nfc(expected):
        # Content-preserving fallback: rebuild with the complete expected string
        # when the source spanned multiple text nodes.
        if expected:
            _clear_text_children(el)
            el.text = expected
        else:
            raise RuntimeError("inline replacement could not be applied")
    blocks = occ.get("blocks") or []
    if blocks:
        family, size, weight = _font_stack_for_block(blocks[0], info)
        if family is not None:
            family = _add_fallback_family(family, expected)
        if family is not None or size is not None or weight is not None:
            _apply_font_style(el, family, size, weight)
    _apply_extra_layout_options(el, occ.get("target_options") or {}, info)


def _apply_occurrence(occ: Mapping[str, Any], info: Mapping[str, Any], root: ET.Element) -> None:
    if occ.get("target_mode") == "inline_substring":
        _apply_inline_occurrence(occ, info, root)
        return
    options = dict(occ.get("target_options") or {})
    _replace_text_element(info, root, occ.get("blocks") or [], options)
    _apply_extra_layout_options(info["element"], options, info)


def _visual_layout_warnings(out_infos: Sequence[Mapping[str, Any]], out_info: Mapping[str, Any]) -> list[str]:
    warnings: list[str] = []
    view = out_info.get("viewBox")
    canvas = out_info.get("canvas") or {}
    width = height = None
    if isinstance(view, (list, tuple)) and len(view) == 4:
        width, height = view[2], view[3]
    elif canvas:
        width, height = canvas.get("width"), canvas.get("height")
    bboxes: list[tuple[int, dict[str, float]]] = []
    for info in out_infos:
        if not info.get("visible"):
            continue
        bbox = _estimated_bbox(info)
        bboxes.append((int(info.get("index", -1)), bbox))
        if width and height:
            if bbox["x"] < -2 or bbox["y"] < -2 or bbox["x2"] > float(width) + 2 or bbox["y2"] > float(height) + 2:
                warnings.append(f"text element {info.get('id') or info.get('index')} may extend beyond the canvas ({bbox['x']:.0f},{bbox['y']:.0f})-({bbox['x2']:.0f},{bbox['y2']:.0f})")
        fs = _first_number(info.get("font_size"), 0.0) or 0.0
        if 0 < fs < 7.5:
            warnings.append(f"text element {info.get('id') or info.get('index')} has an estimated font size of {fs:.1f}px")
    # Text-text overlaps.  These are estimates; flag only substantial overlap.
    for i in range(len(bboxes)):
        ai, a = bboxes[i]
        for j in range(i + 1, len(bboxes)):
            bj, b = bboxes[j]
            ix = min(a["x2"], b["x2"]) - max(a["x"], b["x"])
            iy = min(a["y2"], b["y2"]) - max(a["y"], b["y"])
            if ix > 2 and iy > 2:
                smaller = max(1.0, min(a["width"] * a["height"], b["width"] * b["height"]))
                if ix * iy / smaller > 0.25:
                    warnings.append(f"estimated text overlap between elements {ai} and {bj}")
    return list(dict.fromkeys(warnings))


def _figure_failure(message: str) -> str:
    return str(message or "unknown failure")


def _output_lookup(infos_in: Sequence[Mapping[str, Any]], infos_out: Sequence[Mapping[str, Any]]) -> tuple[dict[int, Mapping[str, Any]], bool]:
    if len(infos_in) == len(infos_out):
        return {int(i.get("index")): i for i in infos_out}, True
    by_id: dict[int, Mapping[str, Any]] = {}
    out_ids = {str(i.get("id")): i for i in infos_out if i.get("id")}
    for i in infos_in:
        if i.get("id") and str(i.get("id")) in out_ids:
            by_id[int(i.get("index"))] = out_ids[str(i.get("id"))]
    return by_id, False


def _process_svg_spec(
    spec: Mapping[str, Any],
    profile: Mapping[str, Any],
    plan: Mapping[str, Any],
    labels: Sequence[Mapping[str, Any]],
    terms: Sequence[Mapping[str, Any]],
    plan_font: Mapping[str, Any],
    plan_language: str,
    out_dir: Path,
    work_dir: Path,
) -> dict[str, Any]:
    fig_id = str(spec.get("id"))
    source_path = Path(spec["source_path"]) if spec.get("source_path") else None
    out_svg = out_dir / spec["output_svg"] if spec.get("output_svg") else None
    out_png = out_dir / spec["output_png"] if spec.get("output_png") else None
    fig_view = _figure_view(spec)
    fig_font = dict(plan_font or {})
    raw_font = (spec.get("raw") or {}).get("font")
    if isinstance(raw_font, Mapping):
        for k, v in raw_font.items():
            if v is not None:
                fig_font[k] = v
    base_entry: dict[str, Any] = {
        "id": fig_id,
        "mode": "svg",
        "input": str(source_path) if source_path else None,
        "source_svg": str(source_path) if source_path else None,
        "svg": spec.get("output_svg"),
        "png": spec.get("output_png"),
        "target_language": spec.get("target_language"),
        "status": "pending",
        "labels": [],
        "term_changes": [],
        "warnings": [],
        "issues": [],
    }
    empty_check: dict[str, Any] = {
        "figure_id": fig_id,
        "source_svg": str(source_path) if source_path else None,
        "output_svg": spec.get("output_svg"),
        "output_png": spec.get("output_png"),
        "target_language": spec.get("target_language"),
        "labels": [],
        "term_changes": [],
        "graphics_preserved": None,
        "non_target_text_preserved": None,
        "viewbox_preserved": None,
        "warnings": [],
    }
    if source_path is None or not source_path.exists():
        base_entry["status"] = "failed"
        base_entry["issues"].append("source SVG not found")
        return {"figure_entry": base_entry, "label_check_figure": empty_check, "failures": [], "seen": set(), "primary_outputs": []}
    if source_path.suffix.lower() != ".svg":
        base_entry["status"] = "failed"
        base_entry["issues"].append(f"source is not an SVG: {source_path.suffix}")
        return {"figure_entry": base_entry, "label_check_figure": empty_check, "failures": [], "seen": set(), "primary_outputs": []}
    try:
        src_info = _analyze_svg_texts(source_path)
        if src_info.get("error"):
            raise RuntimeError(str(src_info.get("error")))
        root = src_info["root"]
        infos_in: list[dict[str, Any]] = list(src_info.get("texts") or [])
        sig_in = _graphics_signature_root(root)
        viewbox_in = src_info.get("viewBox")
    except Exception as exc:
        base_entry["status"] = "failed"
        base_entry["issues"].append(f"cannot parse source SVG: {type(exc).__name__}: {exc}")
        return {"figure_entry": base_entry, "label_check_figure": empty_check, "failures": [], "seen": set(), "primary_outputs": []}
    seen: set[int] = set()
    failures: list[dict[str, Any]] = []
    occurrences: list[dict[str, Any]] = []
    target_indices: set[int] = set()
    labels_for_fig = [lab for lab in labels if _resolved_label_figure_filter(lab, fig_view)]
    for lab in labels_for_fig:
        _plan_index = int(lab.get("_plan_index", 0))
        target_lang = _label_target_language(lab, fig_view, spec.get("target_language") or plan_language)
        allow_sub = _allow_substring_for_label(lab, target_lang)
        matches = _match_one_label(infos_in, lab, fig_view, allow_substring=allow_sub)
        if not matches:
            continue
        seen.add(_plan_index)
        ambiguous = [m for m in matches if m[1] == "position_ambiguous"]
        if ambiguous:
            failures.append({
                "kind": "label", "label_id": lab.get("id") or lab.get("label_name") or f"label_{_plan_index}",
                "figure_id": fig_id, "source_text": lab.get("source"), "expected_text": lab.get("target"),
                "target_language": target_lang, "issues": ["position/bbox matched multiple text elements; disambiguate with id or exact source text"],
                "element_ids": [i.get("id") or i.get("index") for i, _ in ambiguous],
            })
            continue
        for info, method in matches:
            occ = _prepare_label_occurrence(lab, info, method, fig_view, plan, fig_font, terms, spec.get("target_language") or plan_language, _plan_index)
            occ["info_index"] = int(info.get("index"))
            occ["info"] = info
            occ["label"] = lab
            occurrences.append(occ)
            target_indices.add(int(info.get("index")))
    # Group occurrences targeting the same element; identical targets coalesce.
    grouped: dict[int, list[dict[str, Any]]] = {}
    for occ in occurrences:
        grouped.setdefault(int(occ["info_index"]), []).append(occ)
    apply_map: dict[int, dict[str, Any]] = {}
    for idx, group in grouped.items():
        sigs = {_occurrence_signature(o) for o in group}
        if len(sigs) > 1:
            for o in group:
                o["passed"] = False
                o["issues"].append("conflicting target instructions for the same text element")
            failures.append({
                "kind": "label", "label_id": "; ".join(str(o.get("label", {}).get("id") or o.get("label", {}).get("label_name") or "") for o in group),
                "figure_id": fig_id, "source_text": group[0].get("info", {}).get("text"), "expected_text": "; ".join(str(o.get("expected_text")) for o in group),
                "target_language": group[0].get("language"), "issues": ["conflicting target instructions for the same text element"],
            })
            continue
        if not any(o.get("passed") for o in group):
            continue
        # If two instructions are identical, apply once but keep both checks.
        chosen = next(o for o in group if o.get("passed"))
        apply_map[idx] = chosen
    applied: set[int] = set()
    for idx, occ in apply_map.items():
        info = occ["info"]
        try:
            _apply_occurrence(occ, info, root)
            applied.add(idx)
        except Exception as exc:
            occ["passed"] = False
            occ["issues"].append(f"text replacement failed: {type(exc).__name__}: {exc}")
    # Global term corrections on non-target labels (target labels are handled in blocks).
    terms_apply_to = str(plan.get("terms_apply_to") or "non_target").casefold()
    term_changes: list[dict[str, Any]] = []
    term_indices: set[int] = set()
    term_events_all: list[dict[str, Any]] = []
    if terms and terms_apply_to not in {"none", "target"}:
        for info in infos_in:
            if not info.get("visible") or int(info.get("index")) in target_indices:
                continue
            before_text = str(info.get("text") or "")
            effective_terms: list[dict[str, str]] = []
            skipped_terms: list[str] = []
            for term in terms:
                src = term.get("source")
                if not isinstance(src, str) or not src or src not in _nfc(info.get("text") or ""):
                    continue
                tgt = _term_target_for_language(term, spec.get("target_language") or plan_language, before_text)
                if tgt:
                    effective_terms.append({"source": src, "target": tgt})
                else:
                    skipped_terms.append(src)
            if not effective_terms:
                continue
            events = _apply_terms_to_text_nodes(info["element"], effective_terms)
            if events:
                after_text = "".join(info["element"].itertext())
                term_changes.append({
                    "kind": "term",
                    "figure_id": fig_id,
                    "input_index": int(info.get("index")),
                    "element_id": info.get("id") or None,
                    "source_text": before_text,
                    "expected_text": after_text,
                    "events": events,
                    "skipped_terms": skipped_terms,
                    "target_language": spec.get("target_language"),
                })
                term_indices.add(int(info.get("index")))
                term_events_all.extend(events)
    # Write the edited SVG.
    if out_svg is None:
        base_entry["status"] = "failed"
        base_entry["issues"].append("no output_svg path was specified")
        return {"figure_entry": base_entry, "label_check_figure": empty_check, "failures": failures, "seen": seen, "primary_outputs": []}
    try:
        _write_svg(root, out_svg)
    except Exception as exc:
        base_entry["status"] = "failed"
        base_entry["issues"].append(f"cannot write output SVG: {type(exc).__name__}: {exc}")
        return {"figure_entry": base_entry, "label_check_figure": empty_check, "failures": failures, "seen": seen, "primary_outputs": []}
    # Render PNG.
    png_error = None
    png_renderer = None
    if out_png is not None:
        try:
            raw = spec.get("raw") or {}
            ok, how = svg.render_png(out_svg, out_png, raw.get("png_width"), raw.get("png_height"))
            if not ok:
                png_error = str(how)
                base_entry["warnings"].append(f"PNG preview rendering failed: {how}")
            else:
                png_renderer = str(how)
        except Exception as exc:
            png_error = f"{type(exc).__name__}: {exc}"
            base_entry["warnings"].append(f"PNG preview rendering error: {png_error}")
    # Parse output and run checks.
    try:
        out_info_bundle = _analyze_svg_texts(out_svg)
        if out_info_bundle.get("error"):
            raise RuntimeError(str(out_info_bundle.get("error")))
        infos_out: list[dict[str, Any]] = list(out_info_bundle.get("texts") or [])
        sig_out = _graphics_signature_file(out_svg)
        viewbox_out = out_info_bundle.get("viewBox")
    except Exception as exc:
        base_entry["status"] = "failed"
        base_entry["issues"].append(f"cannot re-parse output SVG: {type(exc).__name__}: {exc}")
        return {"figure_entry": base_entry, "label_check_figure": empty_check, "failures": failures, "seen": seen, "primary_outputs": [spec.get("output_svg")] if spec.get("output_svg") else []}
    out_lookup, counts_match = _output_lookup(infos_in, infos_out)
    # Label check records.
    records: list[dict[str, Any]] = []
    for occ in occurrences:
        out_i = out_lookup.get(int(occ["info_index"])) if counts_match else None
        rec = _label_check_record(occ["label"], occ["info"], out_i, occ, fig_id, int(occ["label"].get("_plan_index", 0)))
        records.append(rec)
    # Term records.
    term_records: list[dict[str, Any]] = []
    for tc in term_changes:
        out_i = out_lookup.get(int(tc["input_index"])) if counts_match else None
        actual = str(out_i.get("text") or "") if out_i else ""
        expected = str(tc.get("expected_text") or "")
        passed = bool(out_i is not None and _nfc(actual) == _nfc(expected))
        term_records.append({
            "kind": "term",
            "label_id": f"term_change_{tc['input_index']}",
            "figure_id": fig_id,
            "input_index": tc["input_index"],
            "output_index": out_i.get("index") if out_i else None,
            "element_id": tc.get("element_id"),
            "source_text": tc.get("source_text"),
            "expected_text": expected,
            "actual_text": actual,
            "passed": passed,
            "issues": [] if passed else ["output text does not match the expected post-term text"],
            "match_method": "term_scan",
            "target_mode": "term",
            "target_language": tc.get("target_language"),
            "events": tc.get("events") or [],
            "warnings": [],
        })
    # Non-target text preservation.
    targeted_all = target_indices | term_indices
    non_target_preserved = True
    text_diffs: list[dict[str, Any]] = []
    if not counts_match:
        non_target_preserved = False
        text_diffs.append({"issue": "text element count changed"})
    else:
        for info in infos_in:
            idx = int(info.get("index"))
            if idx in targeted_all:
                continue
            out_i = out_lookup.get(idx)
            before = _nfc(info.get("text") or "")
            after = _nfc(out_i.get("text") or "") if out_i else ""
            if before != after:
                non_target_preserved = False
                text_diffs.append({"index": idx, "before": before, "after": after})
    graphics_preserved = sig_out == sig_in
    viewbox_preserved = viewbox_in == viewbox_out
    # Figure status and extra warnings.
    warnings = list(base_entry.get("warnings") or [])
    for rec in records + term_records:
        warnings.extend(rec.get("warnings") or [])
    warnings.extend(_visual_layout_warnings(infos_out, {
        "viewBox": viewbox_out, "canvas": out_info_bundle.get("canvas") or {},
    }))
    warnings = list(dict.fromkeys(warnings))
    labels_failed_here = any(not r.get("passed") for r in records) or any(not r.get("passed") for r in term_records)
    extra_failures_here = [f for f in failures if f.get("figure_id") == fig_id]
    if labels_failed_here or extra_failures_here or not graphics_preserved or not non_target_preserved or not viewbox_preserved or png_error:
        status = "partial"
    else:
        status = "completed"
    # Build figure entry.
    entry = dict(base_entry)
    entry.update({
        "status": status,
        "svg_renderer": "python-elementtree",
        "output_svg": spec.get("output_svg"),
        "output_png": spec.get("output_png"),
        "png": spec.get("output_png"),
        "png_renderer": png_renderer,
        "png_error": png_error,
        "labels": records,
        "term_changes": term_records,
        "graphics_preserved": graphics_preserved,
        "non_target_text_preserved": non_target_preserved,
        "viewbox_preserved": viewbox_preserved,
        "text_count_before": len(infos_in),
        "text_count_after": len(infos_out),
        "non_target_text_diffs": text_diffs[:20],
        "target_indices": sorted(target_indices),
        "term_target_indices": sorted(term_indices),
        "warnings": warnings,
        "issues": list(base_entry.get("issues") or []) + [f.get("issues") for f in extra_failures_here],
        "source_sha256": _sha256(source_path) if source_path.exists() else None,
        "output_sha256": _sha256(out_svg) if out_svg.exists() else None,
        "png_sha256": _sha256(out_png) if (out_png is not None and out_png.exists()) else None,
        "label_count": len(records),
        "term_change_count": len(term_records),
        "term_events": term_events_all,
    })
    # label_check figure view
    check_fig = {
        "figure_id": fig_id,
        "source_svg": str(source_path),
        "output_svg": spec.get("output_svg"),
        "output_png": spec.get("output_png"),
        "target_language": spec.get("target_language"),
        "labels": records,
        "term_changes": term_records,
        "graphics_preserved": graphics_preserved,
        "non_target_text_preserved": non_target_preserved,
        "viewbox_preserved": viewbox_preserved,
        "warnings": warnings,
        "failures": extra_failures_here,
    }
    primary: list[str] = []
    if spec.get("output_svg"):
        primary.append(str(spec.get("output_svg")))
    if spec.get("output_png") and (out_png is not None and out_png.exists()):
        primary.append(str(spec.get("output_png")))
    return {"figure_entry": entry, "label_check_figure": check_fig, "failures": failures, "seen": seen, "primary_outputs": primary}


def _find_edited_image(raw: Mapping[str, Any], dirs: Sequence[Path]) -> Path | None:
    for key in ("edited_image", "edited_png", "edited_svg", "edited_pdf", "external_image", "external_svg", "external_pdf", "generated_image", "output_image", "edited_path", "final_image", "result_image"):
        val = raw.get(key)
        if val:
            p = _resolve(val, dirs)
            if p is not None and p.is_file():
                return p
    return None


def _external_visual_verified(raw: Mapping[str, Any], plan: Mapping[str, Any]) -> bool:
    for key in ("visual_verified", "agent_visual_verified", "labels_verified", "external_visual_verified", "visual_check_passed"):
        if isinstance(raw.get(key), bool):
            return bool(raw.get(key))
    for key in ("visual_verified", "agent_visual_verified", "external_visual_verified"):
        if isinstance(plan.get(key), bool):
            return bool(plan.get(key))
    return False


def _image_size(path: Path) -> tuple[int, int] | None:
    try:
        from PIL import Image  # type: ignore
        with Image.open(path) as im:
            return im.width, im.height
    except Exception:
        return None


def _process_external_spec(
    spec: Mapping[str, Any],
    profile: Mapping[str, Any],
    plan: Mapping[str, Any],
    labels: Sequence[Mapping[str, Any]],
    terms: Sequence[Mapping[str, Any]],
    plan_font: Mapping[str, Any],
    plan_language: str,
    out_dir: Path,
    work_dir: Path,
    case_dir: Path,
    plan_dir: Path,
) -> dict[str, Any]:
    fig_id = str(spec.get("id"))
    source_path = Path(spec["source_path"]) if spec.get("source_path") else None
    raw = dict(spec.get("raw") or {})
    fig_view = _figure_view(spec)
    fig_font = dict(plan_font or {})
    if isinstance(raw.get("font"), Mapping):
        fig_font.update({k: v for k, v in raw["font"].items() if v is not None})
    visual_verified = _external_visual_verified(raw, plan)
    labels_for_fig = [lab for lab in labels if _resolved_label_figure_filter(lab, fig_view)]
    # Build expected target strings from the labels/terms (no source matching is
    # possible for an image, so use a neutral pseudo text element).
    planned: list[dict[str, Any]] = []
    for lab in labels_for_fig:
        target_lang = _label_target_language(lab, fig_view, spec.get("target_language") or plan_language)
        pseudo = {"index": len(planned), "id": lab.get("element_id") or lab.get("id"), "text": lab.get("source") or "", "font_size": 16, "font_weight": None, "font_family": None, "visible": True, "line_count": 1}
        occ = _prepare_label_occurrence(lab, pseudo, "external", fig_view, plan, fig_font, terms, spec.get("target_language") or plan_language, int(lab.get("_plan_index", 0)))
        occ["label"] = lab
        occ["info"] = pseudo
        planned.append(occ)
    seen = {int(lab.get("_plan_index", 0)) for lab in labels_for_fig}
    dirs = [case_dir, plan_dir, work_dir, out_dir]
    edited = _find_edited_image(raw, dirs)
    base_entry: dict[str, Any] = {
        "id": fig_id,
        "mode": "external",
        "input": str(source_path) if source_path else None,
        "source_image": str(source_path) if source_path else None,
        "svg": None,
        "png": None,
        "target_language": spec.get("target_language") or plan_language,
        "visual_verified": visual_verified,
        "verification_method": "agent_visual_check" if visual_verified else None,
        "labels": [],
        "term_changes": [],
        "warnings": [],
        "issues": [],
        "status": "pending",
    }
    empty_check = {
        "figure_id": fig_id,
        "source_image": str(source_path) if source_path else None,
        "output_svg": None,
        "output_png": None,
        "target_language": base_entry["target_language"],
        "labels": [],
        "term_changes": [],
        "graphics_preserved": None,
        "non_target_text_preserved": None,
        "viewbox_preserved": None,
        "warnings": [],
        "visual_verified": visual_verified,
    }

    def label_record(lab: Mapping[str, Any], occ: Mapping[str, Any], actual: str, found: bool, method: str, extra_issues: list[str] | None = None) -> dict[str, Any]:
        issues = list(occ.get("issues") or []) + list(extra_issues or [])
        passed = bool(occ.get("passed")) and (found or visual_verified)
        if not passed:
            if not found:
                issues.append("target label text could not be verified in the external image")
            if not visual_verified:
                issues.append("external image requires agent visual verification (set visual_verified=true after inspection)")
        elif not found and visual_verified:
            issues.append("automatic text check was inconclusive for the external image; agent visual verification used")
        expected_lines = [str(b.get("text") or "") for b in (occ.get("blocks") or [])]
        actual_lines = [x for x in str(actual).split("\n") if x] if actual else []
        if passed and visual_verified and not actual:
            # The Agent asserted a visual check; record the confirmed label text
            # explicitly with its provenance so the label check is not mistaken
            # for an OCR/vector extraction.
            actual = str(occ.get("expected_text") or "")
            actual_lines = expected_lines
        return {
            "kind": "label",
            "label_id": lab.get("id") or lab.get("label_name") or f"label_{occ.get('label_index')}",
            "label_name": lab.get("label_name"),
            "origin": lab.get("origin"),
            "figure_id": fig_id,
            "input_index": occ["info"].get("index"),
            "output_index": None,
            "element_id": lab.get("element_id") or lab.get("id"),
            "source_text": occ["info"].get("text") if isinstance(occ.get("info"), Mapping) else lab.get("source_text"),
            "expected_text": occ.get("expected_text"),
            "expected_extracted_text": occ.get("expected_extracted"),
            "expected_lines": expected_lines,
            "actual_text": actual,
            "actual_extracted_text": occ.get("expected_extracted") if passed and visual_verified and not actual_lines else actual,
            "actual_lines": actual_lines,
            "text_source": "agent_visual_check" if passed and visual_verified else None,
            "passed": passed,
            "issues": list(dict.fromkeys(issues)),
            "match_method": method,
            "target_mode": occ.get("target_mode"),
            "target_language": occ.get("language"),
            "languages_used": occ.get("languages_used") or [],
            "language_ok": occ.get("language_ok"),
            "line_count": len(occ.get("blocks") or []) if occ.get("target_mode") == "blocks" else None,
            "font_used": None,
            "term_events": occ.get("term_events") or [],
            "warnings": occ.get("warnings") or [],
            "verification_method": "external_svg_text_check" if edited and edited.suffix.lower() == ".svg" else ("agent_visual_check" if visual_verified else "unverified"),
        }

    if edited is None:
        records = []
        for occ in planned:
            records.append(label_record(occ["label"], occ, "", False, "external_image"))
        # If no labels were supplied, the label loop is empty; the figure still
        # cannot be completed automatically.
        label_check_fig = {
            "figure_id": fig_id,
            "source_image": str(source_path) if source_path else None,
            "output_svg": None,
            "output_png": None,
            "target_language": base_entry["target_language"],
            "labels": records,
            "term_changes": [],
            "graphics_preserved": None,
            "non_target_text_preserved": None,
            "viewbox_preserved": None,
            "warnings": ["edited image not supplied; runtime image model step required"],
            "visual_verified": visual_verified,
        }
        base_entry.update({
            "labels": records,
            "status": "pending",
            "issues": ["edited image not supplied; use the runtime image generation/editing tool with image_edit_requests.json, inspect the result, then set edited_image in the plan and rerun apply"],
        })
        return {
            "figure_entry": base_entry,
            "label_check_figure": label_check_fig,
            "failures": [],
            "seen": seen,
            "primary_outputs": [],
            "image_edit_needed": True,
        }
    if source_path is None:
        base_entry["status"] = "failed"
        base_entry["issues"].append("source image not found")
        return {"figure_entry": base_entry, "label_check_figure": empty_check, "failures": [], "seen": seen, "primary_outputs": [], "image_edit_needed": False}
    is_svg = edited.suffix.lower() == ".svg"
    output_svg_rel = None
    output_png_rel = None
    output_pdf_rel = None
    warnings: list[str] = []
    png_renderer = None
    png_error = None
    actual_infos: list[Mapping[str, Any]] = []
    if is_svg:
        output_svg_rel = spec.get("output_svg") or f"figures/{_safe_slug(fig_id)}.svg"
        out_svg = out_dir / output_svg_rel
        try:
            out_svg.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(edited, out_svg)
        except Exception as exc:
            base_entry["status"] = "failed"; base_entry["issues"].append(f"cannot copy edited SVG: {type(exc).__name__}: {exc}")
            return {"figure_entry": base_entry, "label_check_figure": empty_check, "failures": [], "seen": seen, "primary_outputs": [], "image_edit_needed": False}
        if spec.get("output_png"):
            output_png_rel = spec.get("output_png")
            ok, how = svg.render_png(out_svg, out_dir / output_png_rel, raw.get("png_width"), raw.get("png_height"))
            if ok:
                png_renderer = str(how)
            else:
                png_error = str(how); warnings.append(f"edited SVG could not be rendered to PNG: {how}")
        try:
            bundle = _analyze_svg_texts(out_svg)
            actual_infos = list(bundle.get("texts") or [])
        except Exception as exc:
            warnings.append(f"cannot parse edited SVG text: {type(exc).__name__}: {exc}")
        records: list[dict[str, Any]] = []
        for occ in planned:
            lab = occ["label"]
            expected_lines = [str(b.get("text") or "") for b in (occ.get("blocks") or [])]
            expected_full = str(occ.get("expected_extracted") or "")
            found = False
            actual = ""
            if actual_infos:
                output_texts = [_collapse(i.get("text") or "") for i in actual_infos]
                if occ.get("target_mode") == "inline_substring" and expected_full:
                    hit = next((t for t in output_texts if _collapse(expected_full) in t), None)
                    if hit is not None:
                        found = True; actual = hit
                else:
                    if expected_lines:
                        found = all(any(_collapse(line) in t for t in output_texts) for line in expected_lines if str(line).strip())
                    if not found and expected_full:
                        hit = next((t for t in output_texts if _collapse(expected_full) in t), None)
                        if hit is not None:
                            found = True; actual = hit
                    if found and not actual:
                        actual = " | ".join(expected_lines)
            rec = label_record(lab, occ, actual, found, "external_svg")
            records.append(rec)
        labels_failed = any(not r.get("passed") for r in records)
        graphics_preserved = True if visual_verified else None
        non_target_preserved = True if visual_verified else None
        status = "completed" if (not labels_failed and visual_verified and not png_error) else "partial"
        entry = dict(base_entry)
        entry.update({
            "status": status, "svg": output_svg_rel, "png": output_png_rel, "output_svg": output_svg_rel, "output_png": output_png_rel,
            "labels": records, "term_changes": [], "graphics_preserved": graphics_preserved, "non_target_text_preserved": non_target_preserved,
            "viewbox_preserved": None, "png_renderer": png_renderer, "png_error": png_error, "warnings": warnings,
            "visual_verified": visual_verified, "verification_method": "agent_visual_check" if visual_verified else "external_svg_text_check",
            "source_sha256": _sha256(source_path), "output_sha256": _sha256(out_dir / output_svg_rel),
            "edited_image": str(edited),
        })
        check_fig = {
            "figure_id": fig_id, "source_image": str(source_path), "output_svg": output_svg_rel, "output_png": output_png_rel,
            "target_language": entry["target_language"], "labels": records, "term_changes": [],
            "graphics_preserved": graphics_preserved, "non_target_text_preserved": non_target_preserved,
            "viewbox_preserved": None, "warnings": warnings, "visual_verified": visual_verified,
        }
        primary = [x for x in (output_svg_rel, output_png_rel) if x]
        return {"figure_entry": entry, "label_check_figure": check_fig, "failures": [], "seen": seen, "primary_outputs": primary, "image_edit_needed": False}
    # Raster/PDF edited result.
    edited_suffix = edited.suffix.lower()
    destination_rel = None
    destination = None
    if edited_suffix in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}:
        output_png_rel = spec.get("output_png") or f"figures/{_safe_slug(fig_id)}.png"
        destination_rel = output_png_rel
        destination = out_dir / output_png_rel
    elif edited_suffix == ".pdf":
        output_pdf_rel = spec.get("output_pdf") or f"figures/{_safe_slug(fig_id)}.pdf"
        destination_rel = output_pdf_rel
        destination = out_dir / output_pdf_rel
    else:
        warnings.append(f"edited image has unsupported extension {edited_suffix}; copied as-is")
        output_png_rel = spec.get("output_png") or f"figures/{_safe_slug(fig_id)}{edited_suffix}"
        destination_rel = output_png_rel
        destination = out_dir / output_png_rel
    if destination is not None:
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            if edited_suffix == ".pdf" or destination.suffix.casefold() == edited_suffix:
                shutil.copy2(edited, destination)
            else:
                if not _maybe_convert_image(edited, destination):
                    shutil.copy2(edited, destination)
                    warnings.append("edited image extension differed from the output path and no converter was available; copied bytes as-is")
        except Exception as exc:
            base_entry["status"] = "failed"; base_entry["issues"].append(f"cannot copy edited image: {type(exc).__name__}: {exc}")
            return {"figure_entry": base_entry, "label_check_figure": empty_check, "failures": [], "seen": seen, "primary_outputs": [], "image_edit_needed": False}
    src_size = _image_size(source_path) if source_path else None
    dst_size = _image_size(destination) if destination else None
    if src_size and dst_size and src_size != dst_size:
        warnings.append(f"edited image dimensions {dst_size[0]}x{dst_size[1]} differ from source {src_size[0]}x{src_size[1]}; verify layout fidelity visually")
    records = []
    for occ in planned:
        rec = label_record(occ["label"], occ, "", False, "external_image")
        # For a raster edit, only an Agent visual check can verify text.
        rec["passed"] = bool(occ.get("passed")) and visual_verified
        rec["verification_method"] = "agent_visual_check" if visual_verified else "unverified"
        if rec["passed"]:
            rec["issues"] = [x for x in rec["issues"] if "visual verification" not in x and "could not be verified" not in x]
        records.append(rec)
    labels_failed = any(not r.get("passed") for r in records)
    graphics_preserved = True if visual_verified else None
    non_target_preserved = True if visual_verified else None
    status = "completed" if (not labels_failed and visual_verified) else "partial"
    entry = dict(base_entry)
    entry.update({
        "status": status, "svg": None, "png": output_png_rel, "output_png": output_png_rel, "output_pdf": output_pdf_rel,
        "labels": records, "term_changes": [], "graphics_preserved": graphics_preserved, "non_target_text_preserved": non_target_preserved,
        "viewbox_preserved": None, "warnings": warnings, "visual_verified": visual_verified,
        "verification_method": "agent_visual_check" if visual_verified else "unverified",
        "source_sha256": _sha256(source_path), "output_sha256": _sha256(destination) if destination and destination.exists() else None,
        "edited_image": str(edited), "dimensions": {"source": src_size, "edited": dst_size},
    })
    check_fig = {
        "figure_id": fig_id, "source_image": str(source_path), "output_svg": None, "output_png": output_png_rel,
        "target_language": entry["target_language"], "labels": records, "term_changes": [],
        "graphics_preserved": graphics_preserved, "non_target_text_preserved": non_target_preserved,
        "viewbox_preserved": None, "warnings": warnings, "visual_verified": visual_verified,
    }
    primary = [x for x in (output_png_rel, output_pdf_rel, output_svg_rel) if x]
    return {"figure_entry": entry, "label_check_figure": check_fig, "failures": [], "seen": seen, "primary_outputs": primary, "image_edit_needed": False}


# ---------------------------------------------------------------------------
# Artifact paths, contract adaptation, report, result, verify and CLI
# ---------------------------------------------------------------------------


def _artifact_paths(plan: Mapping[str, Any], out_dir: Path) -> dict[str, str]:
    defaults = {
        "result_json": "result.json",
        "verification_json": "verification.json",
        "label_check_json": "label_check.json",
        "label_check_csv": "label_check.csv",
        "font_config_json": "font_config.json",
        "corrections_json": "corrections_applied.json",
        "corrections_csv": "corrections_applied.csv",
        "figure_manifest_json": "figure_manifest.json",
        "report_md": "report.md",
        "run_log": "run.log",
    }
    chosen = dict(defaults)
    raw = plan.get("outputs")
    if isinstance(raw, Mapping):
        for key, val in raw.items():
            if isinstance(val, Mapping):
                val = val.get("path") or val.get("file") or val.get("filename")
            if not val:
                continue
            nk = _norm_key(key)
            target = None
            if nk in {"resultjson", "result", "resultpath", "resultfile"}:
                target = "result_json"
            elif nk in {"verificationjson", "verification", "verificationpath", "verificationfile", "verify"}:
                target = "verification_json"
            elif "label" in nk and "csv" in nk:
                target = "label_check_csv"
            elif "label" in nk and ("check" in nk or "verify" in nk or "result" in nk) or nk in {"labelcheckjson"}:
                target = "label_check_json"
            elif "font" in nk or "typography" in nk or "typeface" in nk:
                target = "font_config_json"
            elif ("correction" in nk or "translation" in nk or "textmap" in nk or "labelmap" in nk) and "csv" in nk:
                target = "corrections_csv"
            elif "correction" in nk or "translation" in nk or "textmap" in nk or "labelmap" in nk:
                target = "corrections_json"
            elif "manifest" in nk:
                target = "figure_manifest_json"
            elif "report" in nk:
                target = "report_md"
            elif "log" in nk:
                target = "run_log"
            elif "label" in nk:
                target = "label_check_json"
            if target:
                chosen[target] = _out_rel_path(out_dir, val, defaults[target])
    return chosen


def _write_json_pair(out_dir: Path, canonical_rel: str, preferred_rel: str, value: Any) -> None:
    _write_json(out_dir / preferred_rel, value)
    if preferred_rel != canonical_rel:
        _write_json(out_dir / canonical_rel, value)


def _write_text_pair(out_dir: Path, canonical_rel: str, preferred_rel: str, text: str) -> None:
    _write_text(out_dir / preferred_rel, text)
    if preferred_rel != canonical_rel:
        _write_text(out_dir / canonical_rel, text)


def _write_csv_pair(out_dir: Path, canonical_rel: str, preferred_rel: str, rows: Sequence[Sequence[Any]]) -> None:
    _write_csv_file(out_dir / preferred_rel, rows)
    if preferred_rel != canonical_rel:
        _write_csv_file(out_dir / canonical_rel, rows)


def _contract_alias_semantic_key(rel: str) -> str | None:
    alias = _semantic_artifact_alias(rel)
    return alias


def _materialize_required_files(
    out_dir: Path,
    required_files: Sequence[str],
    artifact_paths: Mapping[str, str],
    figure_specs: Sequence[Mapping[str, Any]],
    figure_entries: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Copy or convert generated artifacts to contract-required file names."""
    aliases: list[dict[str, Any]] = []
    gaps: list[str] = []
    # Generated images available for image aliases.
    generated_images: list[Path] = []
    for spec in figure_specs:
        for key in ("output_svg", "output_png", "output_pdf"):
            rel = spec.get(key)
            if rel:
                p = out_dir / rel
                if p.exists():
                    generated_images.append(p)
    for entry in figure_entries:
        for key in ("svg", "png", "output_pdf"):
            rel = entry.get(key)
            if rel:
                p = out_dir / rel
                if p.exists():
                    generated_images.append(p)
    generated_images = list(dict.fromkeys(generated_images))
    for rel in required_files:
        rel_posix = str(rel).replace("\\", "/")
        target = out_dir / rel_posix
        if target.exists():
            continue
        # result.json / verification.json are written at the very end; any
        # nested aliases for them are materialized after those writes.
        if Path(rel_posix).name.casefold() in {"result.json", "verification.json"}:
            continue
        source: Path | None = None
        # 1) Semantic artifact alias (label check, font config, report, ...).
        src_key = _contract_alias_semantic_key(rel_posix)
        if src_key and src_key in artifact_paths:
            if src_key in {"result_json", "verification_json"}:
                continue
            candidate = out_dir / artifact_paths[src_key]
            if candidate.exists():
                source = candidate
        # 2) Image alias by extension/order/name.
        if source is None and Path(rel_posix).suffix.lower() in {".svg", ".png", ".jpg", ".jpeg", ".webp", ".pdf", ".bmp", ".tif", ".tiff"}:
            req_suffix = Path(rel_posix).suffix.lower()
            typed = [p for p in generated_images if p.suffix.lower() == req_suffix]
            if not typed and req_suffix == ".png":
                # A required PNG can be rendered on demand from a generated SVG.
                typed = [p for p in generated_images if p.suffix.lower() == ".svg"]
            if not typed:
                # Try a generated PNG for conversions.
                typed = [p for p in generated_images if p.suffix.lower() == ".png"] if req_suffix in {".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"} else []
            if len(typed) == 1:
                source = typed[0]
            elif typed:
                req_stem = Path(rel_posix).stem.casefold()
                req_tokens = {t for t in re.split(r"[_\-.]+", req_stem) if t}
                for p in typed:
                    toks = {t for t in re.split(r"[_\-.]+", p.stem.casefold()) if t}
                    if req_tokens and toks and (req_tokens & toks):
                        source = p
                        break
                if source is None and len(typed) == 1:
                    source = typed[0]
        # 3) Any file with the same basename.
        if source is None:
            base = Path(rel_posix).name.casefold()
            for p in out_dir.rglob("*"):
                if p.is_file() and p.name.casefold() == base:
                    source = p
                    break
        if source is not None:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if Path(rel_posix).suffix.lower() in {".svg", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}:
                    if source.suffix.lower() == target.suffix.lower():
                        shutil.copy2(source, target)
                    else:
                        if not _maybe_convert_image(source, target):
                            # SVG -> PNG rendering fallback
                            rendered = False
                            if source.suffix.lower() == ".svg" and target.suffix.lower() == ".png":
                                ok, _ = svg.render_png(source, target)
                                rendered = ok
                            if not rendered:
                                gaps.append(f"required_file:{rel} (cannot convert {source.suffix} to {target.suffix})")
                                continue
                else:
                    shutil.copy2(source, target)
                aliases.append({"required": rel_posix, "source": source.relative_to(out_dir).as_posix(), "target": rel_posix})
            except Exception as exc:
                gaps.append(f"required_file:{rel} (copy failed: {type(exc).__name__}: {exc})")
        else:
            if rel_posix in {"result.json", "verification.json"}:
                continue
            gaps.append(f"required_file:{rel}")
    return aliases, gaps


def _required_field_alias_value(field: str, result: Mapping[str, Any], aliases: Mapping[str, Any]) -> Any:
    if field in aliases and aliases[field] is not None:
        return aliases[field]
    low = field.casefold()
    if field in result and result.get(field) is not None:
        return result[field]
    if "language" in low:
        return result.get("target_language")
    if "label" in low and ("check" in low or "verif" in low or "audit" in low):
        if "path" in low or "file" in low:
            return result.get("label_check")
        return result.get("label_check_results")
    if low in {"labels", "label_list", "target_labels", "label_items"}:
        return result.get("labels")
    if "label" in low:
        return result.get("labels")
    if "font" in low or "typography" in low or "typeface" in low or "style" in low:
        if any(w in low for w in ("path", "file", "config")) and not any(w in low for w in ("data", "requirement", "setting", "detail")):
            return result.get("font_config")
        return result.get("font_config_data")
    if any(w in low for w in ("image", "figure", "visual", "svg", "png")):
        if "file" in low or "path" in low or "list" in low or "images" in low or "figures" in low:
            return result.get("figure_files")
        return result.get("figures")
    if any(w in low for w in ("output", "artifact", "deliverable", "files")):
        return result.get("outputs")
    if any(w in low for w in ("verify", "verification", "check")) and "label" not in low:
        return result.get("verification")
    if "correction" in low or "change" in low or "text_map" in low or "label_map" in low or "replacement" in low:
        return result.get("corrections")
    if any(w in low for w in ("translat", "bilingual", "term", "glossary", "text_pair")):
        return result.get("label_map") or result.get("label_records") or result.get("labels")
    if low in {"texts", "text", "label_texts", "target_texts"}:
        return result.get("labels")
    if "source" in low or "input" in low or "origin" in low:
        return result.get("sources")
    if "summary" in low or "stat" in low:
        return result.get("summary")
    if "status" in low:
        return result.get("status")
    if "case" in low and "id" in low:
        return result.get("case_id")
    if "uncertain" in low or "warning" in low or "limitation" in low or "note" in low:
        return result.get("uncertainties") if "limitation" not in low else result.get("limitations")
    if "contract" in low:
        return result.get("output_contract")
    if "manifest" in low:
        return result.get("figure_manifest")
    if "report" in low:
        return result.get("report")
    return None


def _fill_required_fields(result: dict[str, Any], required_fields: Sequence[str], plan: Mapping[str, Any]) -> None:
    # User-provided extras first (do not replace existing canonical values).
    extra = plan.get("result_extra")
    if isinstance(extra, Mapping):
        for k, v in extra.items():
            result.setdefault(str(k), v)
    gaps: list[str] = list(result.get("contract_gaps") or [])
    aliases = {
        "language": result.get("target_language"),
        "target_language": result.get("target_language"),
        "output_language": result.get("target_language"),
        "language_version": result.get("target_language"),
        "labels": result.get("labels"),
        "label_check": result.get("label_check"),
        "label_check_path": result.get("label_check_path"),
        "label_check_results": result.get("label_check_results"),
        "label_check_file": result.get("label_check"),
        "fonts": result.get("font_config_data"),
        "font_config": result.get("font_config"),
        "font_config_path": result.get("font_config"),
        "font_config_data": result.get("font_config_data"),
        "figure_files": result.get("figure_files"),
        "figures": result.get("figures"),
        "images": result.get("image_files"),
        "image_files": result.get("image_files"),
        "updated_images": result.get("image_files"),
        "updated_figures": result.get("figure_files"),
        "outputs": result.get("outputs"),
        "output_files": result.get("output_files"),
        "output_contract": result.get("output_contract"),
        "required_fields": result.get("required_fields"),
        "required_files": result.get("required_files"),
        "summary": result.get("summary"),
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "corrections": result.get("corrections"),
        "verification": result.get("verification"),
        "sources": result.get("sources"),
        "report": result.get("report"),
        "report_path": result.get("report"),
        "figure_manifest": result.get("figure_manifest"),
        "label_check_file_path": result.get("label_check"),
    }
    for field in required_fields:
        if field in result and result.get(field) is not None:
            continue
        val = _required_field_alias_value(field, result, aliases)
        if val is not None:
            result[field] = val
    # contract_map values may be direct values or dotted paths in {{...}} form.
    for field, spec in (plan.get("contract_map") or {}).items():
        if isinstance(spec, str) and spec.startswith("{{") and spec.endswith("}}"):
            path = spec[2:-2].strip()
            cur: Any = result
            ok = True
            for part in path.split("."):
                if isinstance(cur, Mapping) and part in cur:
                    cur = cur[part]
                else:
                    ok = False
                    break
            if ok:
                result[str(field)] = cur
            else:
                gaps.append(f"contract_map:{field} unresolved {spec}")
        else:
            result[str(field)] = spec
    for field in required_fields:
        if field not in result or result.get(field) is None:
            val = _required_field_alias_value(field, result, {})
            if val is not None:
                result[field] = val
    for field in required_fields:
        if field not in result or result.get(field) is None:
            gaps.append(f"required_field:{field} missing")
    # Deduplicate and store.
    result["contract_gaps"] = list(dict.fromkeys(str(g) for g in gaps if g))


def _render_report(result: Mapping[str, Any]) -> str:
    lines: list[str] = []
    case_id = result.get("case_id")
    target = result.get("target_language") or result.get("language")
    status = result.get("status")
    lines.append(f"# 科研绘图文字修正与语言版本排版报告 / Figure Text Report")
    lines.append("")
    lines.append(f"- 案例 / Case: `{case_id}`")
    lines.append(f"- 目标语言版本 / Target language: **{target}**")
    lines.append(f"- 状态 / Status: **{status}**")
    if result.get("language_evidence"):
        ev = result.get("language_evidence")
        if isinstance(ev, Mapping):
            lines.append(f"- 语言判定依据 / Language evidence: {json.dumps(ev, ensure_ascii=False, default=str)}")
    lines.append("")
    lines.append("## 1. 图稿 / Figures")
    lines.append("")
    for fig in result.get("figures") or []:
        lines.append(f"### {fig.get('id')} ({fig.get('status')})")
        lines.append(f"- 输入 / Source: `{fig.get('input') or fig.get('source_image') or 'n/a'}`")
        if fig.get("svg"):
            lines.append(f"- 输出 SVG / Output SVG: `{fig.get('svg')}`")
        if fig.get("png"):
            lines.append(f"- 输出 PNG / Output PNG: `{fig.get('png')}`")
        if fig.get("visual_verified") is not None:
            lines.append(f"- Agent 目视核对 / Visual check: {fig.get('visual_verified')}")
        lines.append(f"- 非目标图元保持 / Graphics preserved: {fig.get('graphics_preserved')}")
        lines.append(f"- 非目标文字保持 / Non-target text preserved: {fig.get('non_target_text_preserved')}")
        if fig.get("issues"):
            lines.append(f"- 问题 / Issues: {json.dumps(fig.get('issues'), ensure_ascii=False, default=str)}")
        lines.append("")
    lines.append("## 2. 标签 / Labels")
    lines.append("")
    labels = result.get("labels") or []
    if labels:
        lines.append("| Figure | Label | Source | Expected | Actual | Passed |")
        lines.append("|---|---|---|---|---|---|")
        for rec in labels:
            src = str(rec.get("source_text") or "").replace("|", "\\|").replace("\n", "<br>")
            exp = str(rec.get("expected_text") or "").replace("|", "\\|").replace("\n", "<br>")
            act = str(rec.get("actual_text") or "").replace("|", "\\|").replace("\n", "<br>")
            lines.append(f"| {rec.get('figure_id','')} | {rec.get('label_id','')} | {src} | {exp} | {act} | {rec.get('passed')} |")
    else:
        lines.append("（无标签核对记录 / no label check records）")
    lines.append("")
    lines.append("## 3. 字体 / Typography")
    lines.append("")
    fc = result.get("font_config_data") or {}
    lines.append("```json")
    lines.append(json.dumps({"plan_font": fc.get("plan_font"), "label_fonts": fc.get("label_fonts")}, ensure_ascii=False, indent=2, default=str))
    lines.append("```")
    lines.append("")
    lines.append("## 4. 校验 / Verification")
    lines.append("")
    verification = result.get("verification") or {}
    for chk in verification.get("checks") or []:
        lines.append(f"- [{'x' if chk.get('passed') else ' '}] {chk.get('id')}: {chk.get('detail')}")
    lines.append("")
    lines.append("## 5. 不确定性与限制 / Uncertainties & limitations")
    lines.append("")
    for u in result.get("uncertainties") or []:
        lines.append(f"- {json.dumps(u, ensure_ascii=False, default=str) if isinstance(u, Mapping) else u}")
    for l in result.get("limitations") or []:
        lines.append(f"- {l}")
    lines.append("")
    lines.append("## 6. 契约 / Contract")
    lines.append("")
    lines.append(f"- Required fields: {result.get('required_fields')}")
    lines.append(f"- Required files: {result.get('required_files')}")
    lines.append(f"- Contract gaps: {result.get('contract_gaps')}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main apply workflow
# ---------------------------------------------------------------------------


def _flatten_label_records(check_figures: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    label_records: list[dict[str, Any]] = []
    term_records: list[dict[str, Any]] = []
    for fig in check_figures:
        for rec in fig.get("labels") or []:
            rec = dict(rec)
            rec.setdefault("kind", "label")
            label_records.append(rec)
        for rec in fig.get("term_changes") or []:
            rec = dict(rec)
            rec.setdefault("kind", "term")
            term_records.append(rec)
    return label_records, term_records


def _collect_extra_failures(check_figures: Sequence[Mapping[str, Any]], label_records: Sequence[Mapping[str, Any]], term_records: Sequence[Mapping[str, Any]], extra: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    for f in extra:
        failures.append(dict(f))
    for rec in list(label_records) + list(term_records):
        if rec.get("passed"):
            continue
        failures.append({
            "kind": rec.get("kind"),
            "label_id": rec.get("label_id"),
            "figure_id": rec.get("figure_id"),
            "source_text": rec.get("source_text"),
            "expected_text": rec.get("expected_text"),
            "actual_text": rec.get("actual_text"),
            "target_language": rec.get("target_language"),
            "issues": list(rec.get("issues") or []),
            "match_method": rec.get("match_method"),
        })
    seen_keys: set[str] = set()
    uniq: list[dict[str, Any]] = []
    for f in failures:
        key = json.dumps(f, ensure_ascii=False, sort_keys=True, default=str)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        uniq.append(f)
    return uniq


def _summarize_terms(terms: Sequence[Mapping[str, Any]], label_records: Sequence[Mapping[str, Any]], term_records: Sequence[Mapping[str, Any]], plan: Mapping[str, Any]) -> dict[str, Any]:
    target_events: list[dict[str, Any]] = []
    for rec in label_records:
        target_events.extend(rec.get("term_events") or [])
    non_target_events: list[dict[str, Any]] = []
    for rec in term_records:
        non_target_events.extend(rec.get("events") or [])
    return {
        "available": len(terms),
        "terms_apply_to": plan.get("terms_apply_to") or "non_target",
        "target_label_events": target_events,
        "non_target_label_events": non_target_events,
        "target_event_count": len(target_events),
        "non_target_label_changes": len(term_records),
    }


def apply_plan(case_path: Path, plan_path: Path, out_dir: Path, work_dir: Path) -> dict[str, Any]:
    case_path, case_dir, case_data = _case_path_and_dir(Path(case_path))
    profile = discover_profile(case_path)
    plan_path = Path(plan_path).expanduser().resolve()
    if not plan_path.exists():
        raise FileNotFoundError(f"plan not found: {plan_path}")
    plan_dir = plan_path.parent
    out_dir = Path(out_dir).expanduser().resolve()
    work_dir = Path(work_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    plan_raw = _load_json(plan_path)
    if not isinstance(plan_raw, Mapping):
        raise ValueError("plan must be a JSON object")
    plan = copy.deepcopy(dict(plan_raw))
    plan.setdefault("case_id", profile.get("case_id"))
    # Effective target language comes from the plan, otherwise task/case data.
    raw_lang = plan.get("target_language") or plan.get("output_language") or plan.get("target_lang") or plan.get("output_lang") or plan.get("language_version") or plan.get("language")
    plan_language_explicit_in_plan = bool(_normalize_language(raw_lang))
    plan_language = _normalize_language(raw_lang)
    language_evidence = plan.get("language_evidence")
    if plan_language is None:
        reco = _plan_language(profile)
        plan_language = reco[0]
        if language_evidence is None:
            language_evidence = reco[1]
    # Contract discovery and plan material.
    contract = find_contract(case_data, plan, [case_dir, plan_dir, work_dir])
    required_fields = required_contract_fields(contract)
    required_files = required_contract_files(contract)
    raw_figures = plan.get("figures") or []
    labels = _collect_plan_labels(plan, raw_figures)
    terms = _collect_plan_terms(plan, [case_dir, plan_dir, work_dir])
    plan_font_raw = plan.get("font")
    if not isinstance(plan_font_raw, Mapping):
        plan_font_raw = plan.get("fonts") if isinstance(plan.get("fonts"), Mapping) else {}
    plan_font = dict(plan_font_raw or {})
    specs = _resolve_figure_specs(plan, profile, case_dir, plan_dir, work_dir, out_dir, plan_language)
    artifact_paths = _artifact_paths(plan, out_dir)
    # Process each figure.
    figure_entries: list[dict[str, Any]] = []
    check_figures: list[dict[str, Any]] = []
    extra_failures: list[dict[str, Any]] = []
    seen: set[int] = set()
    image_edit_needed = False
    pending_external_specs: list[dict[str, Any]] = []
    for spec in specs:
        try:
            if spec.get("mode") == "svg":
                res = _process_svg_spec(spec, profile, plan, labels, terms, plan_font, plan_language, out_dir, work_dir)
            else:
                res = _process_external_spec(spec, profile, plan, labels, terms, plan_font, plan_language, out_dir, work_dir, case_dir, plan_dir)
        except Exception as exc:
            fig_entry = {
                "id": spec.get("id"), "mode": spec.get("mode"), "input": str(spec.get("source_path") or ""),
                "status": "failed", "labels": [], "term_changes": [], "warnings": [],
                "issues": [f"{type(exc).__name__}: {exc}"], "target_language": spec.get("target_language"),
            }
            check = {
                "figure_id": spec.get("id"), "source_image": str(spec.get("source_path") or ""),
                "output_svg": None, "output_png": None, "target_language": spec.get("target_language"),
                "labels": [], "term_changes": [], "graphics_preserved": None,
                "non_target_text_preserved": None, "viewbox_preserved": None, "warnings": [],
            }
            res = {"figure_entry": fig_entry, "label_check_figure": check, "failures": [], "seen": set(), "primary_outputs": [], "image_edit_needed": False}
        figure_entries.append(res["figure_entry"])
        check_figures.append(res["label_check_figure"])
        extra_failures.extend(res.get("failures") or [])
        seen.update(res.get("seen") or set())
        if res.get("image_edit_needed"):
            image_edit_needed = True
            pending_external_specs.append(spec)
    # Labels that never matched any figure / target.
    unmatched: list[dict[str, Any]] = []
    for lab in labels:
        idx = int(lab.get("_plan_index", -1))
        if idx in seen:
            continue
        unmatched.append({
            "kind": "unmatched_label",
            "label_id": lab.get("id") or lab.get("label_name") or f"label_{idx}",
            "figure_id": lab.get("figure") or lab.get("figure_id") or None,
            "origin": lab.get("origin"),
            "source_text": lab.get("source"),
            "expected_text": lab.get("target") or lab.get("zh") or lab.get("en"),
            "target_language": _label_target_language(lab, {}, plan_language),
            "issues": ["no text element matched this label instruction"],
        })
    # Flatten results.
    label_records, term_records = _flatten_label_records(check_figures)
    all_records = label_records + term_records
    failures = _collect_extra_failures(check_figures, label_records, term_records, extra_failures)
    term_summary = _summarize_terms(terms, label_records, term_records, plan)
    label_check = _build_label_check_object(
        case_id=str(plan.get("case_id") or profile.get("case_id")),
        target_language=plan_language,
        figures=check_figures,
        failures=failures,
        unmatched=unmatched,
        terms_summary=term_summary,
        language_evidence=language_evidence,
    )
    # Image-model request file (if any raster figure still needs editing).
    if pending_external_specs:
        prompt_files = _write_external_requests(out_dir, pending_external_specs, labels, terms, plan, plan_font)
    else:
        prompt_files = []
    image_edit_requests_path = prompt_files[0] if prompt_files else None
    if not prompt_files:
        stale_prompt = out_dir / "image_edit_requests.json"
        if stale_prompt.exists():
            try:
                stale_prompt.unlink()
            except Exception:
                pass
    # Font config and corrections artifacts.
    font_config = _build_font_config(
        case_id=str(plan.get("case_id") or profile.get("case_id")),
        target_language=plan_language,
        plan=plan,
        plan_font=plan_font,
        profile=profile,
        figure_checks=check_figures,
    )
    label_map: dict[str, str] = {}
    for rec in label_records:
        key = str(rec.get("source_text") or rec.get("label_id") or "")
        val = rec.get("expected_text")
        if key and val is not None and key not in label_map:
            label_map[key] = str(val)
    corrections_payload = {
        "schema_version": "figure-text-corrections/1",
        "case_id": plan.get("case_id") or profile.get("case_id"),
        "target_language": plan_language,
        "labels": label_records,
        "terms": term_records,
        "term_events": term_summary,
        "label_map": label_map,
        "unmatched_labels": unmatched,
        "failures": failures,
    }
    corrections_csv_rows = [["figure_id", "label_id", "source_text", "expected_text", "target_language", "passed", "issues"]]
    for rec in label_records + term_records:
        corrections_csv_rows.append([
            rec.get("figure_id"), rec.get("label_id"), rec.get("source_text"), rec.get("expected_text"),
            rec.get("target_language"), rec.get("passed"), "; ".join(str(x) for x in (rec.get("issues") or [])),
        ])
    # Write primary artifacts (canonical root + planned contract path).
    _write_json_pair(out_dir, "label_check.json", artifact_paths["label_check_json"], label_check)
    _write_csv_pair(out_dir, "label_check.csv", artifact_paths["label_check_csv"], _label_check_csv_rows(label_check))
    _write_json_pair(out_dir, "font_config.json", artifact_paths["font_config_json"], font_config)
    _write_json_pair(out_dir, "corrections_applied.json", artifact_paths["corrections_json"], corrections_payload)
    _write_csv_pair(out_dir, "corrections_applied.csv", artifact_paths["corrections_csv"], corrections_csv_rows)
    figure_manifest = {
        "schema_version": "figure-text-manifest/1",
        "case_id": plan.get("case_id") or profile.get("case_id"),
        "target_language": plan_language,
        "language_evidence": language_evidence,
        "figures": figure_entries,
        "label_check_summary": label_check.get("summary"),
        "label_failures": failures,
        "unmatched_labels": unmatched,
        "labels": all_records,
        "font_plan": plan_font,
        "font_config": font_config,
        "label_check_file": artifact_paths.get("label_check_json") or "label_check.json",
        "font_config_file": artifact_paths.get("font_config_json") or "font_config.json",
    }
    _write_json_pair(out_dir, "figure_manifest.json", artifact_paths["figure_manifest_json"], figure_manifest)
    # Placeholder report/log ensure required-file checks see them before final writes.
    _write_text_pair(out_dir, "report.md", artifact_paths["report_md"], "# Figure Text Report\n\nGenerating report…\n")
    run_log_lines = [
        f"Text Forge {VERSION}",
        f"case_id: {plan.get('case_id') or profile.get('case_id')}",
        f"source images: {len(specs)}",
        f"labels: {len(labels)}",
        f"terms: {len(terms)}",
        f"target_language: {plan_language}",
        f"out_dir: {out_dir}",
    ]
    _write_text_pair(out_dir, "run.log", artifact_paths["run_log"], "\n".join(run_log_lines) + "\n")
    # Materialize contract file names/aliases.
    contract_aliases, contract_file_gaps = _materialize_required_files(out_dir, required_files, artifact_paths, specs, figure_entries)
    # All output files currently present (result/verification are written last).
    for p in out_dir.rglob("*"):
        if p.is_file() and p.name != "result.json" and p.name != "verification.json":
            pass
    output_files = sorted(
        p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*")
        if p.is_file() and p.name not in {"result.json", "verification.json"}
    )
    # Figure/file summaries.
    figure_files: list[str] = []
    svg_files: list[str] = []
    png_files: list[str] = []
    image_files: list[str] = []
    for entry in figure_entries:
        for key in ("svg", "png", "output_pdf"):
            val = entry.get(key)
            if val and (out_dir / val).exists():
                if val not in image_files:
                    image_files.append(val)
        if entry.get("svg") and (out_dir / entry["svg"]).exists():
            if entry["svg"] not in svg_files:
                svg_files.append(entry["svg"])
        if entry.get("png") and (out_dir / entry["png"]).exists():
            if entry["png"] not in png_files:
                png_files.append(entry["png"])
        primary = entry.get("svg") or entry.get("png") or entry.get("output_pdf")
        if primary and (out_dir / primary).exists() and primary not in figure_files:
            figure_files.append(primary)
    inputs = profile.get("files") or []
    sources_payload = {
        "case_path": str(case_path),
        "case_sha256": _sha256(case_path) if case_path.exists() else None,
        "input_files": inputs,
        "task_sources": profile.get("task_sources") or [],
        "plan_path": str(plan_path),
        "plan_sha256": _sha256(plan_path),
        "label_candidates": [
            {"id": c.get("id"), "origin": c.get("origin"), "kind": c.get("kind"), "count": c.get("count")}
            for c in (profile.get("label_candidates") or [])
        ],
        "terms_candidates": [
            {"id": c.get("id"), "origin": c.get("origin"), "kind": c.get("kind"), "count": c.get("count")}
            for c in (profile.get("terms_candidates") or [])
        ],
        "font_candidates": profile.get("font_candidates") or [],
        "required_fields": required_fields,
        "required_files": required_files,
    }
    # Build uncertainties/limitations before result.
    uncertainties: list[dict[str, Any]] = []
    limitations: list[str] = []
    if not plan_language_explicit_in_plan:
        uncertainties.append({"code": "language_inferred", "detail": f"target_language was not explicit in the plan; used {plan_language!r} from case/task evidence"})
    if unmatched:
        uncertainties.append({"code": "unmatched_labels", "detail": f"{len(unmatched)} label instructions matched no text element"})
    if failures:
        uncertainties.append({"code": "label_failures", "detail": f"{len(failures)} label/term instructions or checks failed"})
    if image_edit_needed:
        limitations.append("One or more raster/PDF figures require the runtime image generation/editing tool; image_edit_requests.json contains exact prompts. Rerun apply with edited_image after visual verification.")
    if any(entry.get("mode") == "external" and not entry.get("visual_verified") for entry in figure_entries):
        limitations.append("External image figures that were edited manually or by an image model require Agent visual verification of labels and preservation of non-target graphics; automatic OCR/vector comparison is not claimed.")
    if any(entry.get("png_error") for entry in figure_entries):
        limitations.append("At least one PNG preview could not be rendered by the local renderer; SVG output is still present.")
    if any((entry.get("mode") == "svg") and not entry.get("graphics_preserved") for entry in figure_entries):
        uncertainties.append({"code": "graphics_changed", "detail": "non-text graphic signature differs from the source SVG"})
    for f in figure_entries:
        for issue in f.get("issues") or []:
            if issue:
                uncertainties.append({"code": "figure_issue", "detail": f"{f.get('id')}: {issue}"})
    if not labels and not terms:
        uncertainties.append({"code": "no_target_mapping", "detail": "No label/term mapping was supplied in the plan; nothing could be corrected."})
    # Base status.
    statuses = [str(e.get("status")) for e in figure_entries]
    if not figure_entries:
        status = "failed"
    elif all(s == "failed" for s in statuses):
        status = "failed"
    elif any(s != "completed" for s in statuses):
        status = "partial"
    else:
        status = "completed"
    if not label_check.get("passed") and status == "completed":
        status = "partial"
    case_id = str(plan.get("case_id") or profile.get("case_id"))
    summary = {
        "figures_total": len(figure_entries),
        "figures_completed": sum(1 for e in figure_entries if e.get("status") == "completed"),
        "figures_partial": sum(1 for e in figure_entries if e.get("status") in {"partial", "pending"}),
        "figures_failed": sum(1 for e in figure_entries if e.get("status") == "failed"),
        "labels_total": len(all_records),
        "labels_passed": sum(1 for r in all_records if r.get("passed")),
        "labels_failed": sum(1 for r in all_records if not r.get("passed")),
        "target_language": plan_language,
        "language_version": plan_language,
        "label_check_passed": bool(label_check.get("passed")),
        "graphics_preservation_passed": all(e.get("graphics_preserved") is not False for e in figure_entries),
        "non_target_text_preserved": all(e.get("non_target_text_preserved") is not False for e in figure_entries),
        "png_failures": sum(1 for e in figure_entries if e.get("png_error")),
        "image_edit_needed": bool(image_edit_needed),
        "status": status,
    }
    label_check_path = artifact_paths.get("label_check_json") or "label_check.json"
    font_config_path = artifact_paths.get("font_config_json") or "font_config.json"
    corrections_path = artifact_paths.get("corrections_json") or "corrections_applied.json"
    report_path = artifact_paths.get("report_md") or "report.md"
    verification_path = artifact_paths.get("verification_json") or "verification.json"
    result: dict[str, Any] = {
        "schema_version": RESULT_SCHEMA,
        "tool": "figure-text-forge",
        "tool_version": VERSION,
        "case_id": case_id,
        "status": status,
        "target_language": plan_language,
        "language": plan_language,
        "output_language": plan_language,
        "language_version": plan_language,
        "bilingual": plan_language == "bilingual",
        "language_evidence": language_evidence,
        "summary": summary,
        "figures": figure_entries,
        "figure_files": figure_files,
        "svg_files": svg_files,
        "png_files": png_files,
        "image_files": image_files,
        "labels": all_records,
        "label_records": label_records,
        "target_labels": label_records,
        "label_check": label_check_path,
        "label_check_path": label_check_path,
        "label_check_canonical": "label_check.json",
        "label_check_results": label_check,
        "label_check_data": label_check,
        "label_check_passed": bool(label_check.get("passed")),
        "label_check_file": label_check_path,
        "label_check_csv": artifact_paths.get("label_check_csv") or "label_check.csv",
        "figure_manifest": artifact_paths.get("figure_manifest_json") or "figure_manifest.json",
        "figure_manifest_path": artifact_paths.get("figure_manifest_json") or "figure_manifest.json",
        "figure_manifest_data": figure_manifest,
        "font_config": font_config_path,
        "font_config_path": font_config_path,
        "font_config_data": font_config,
        "fonts": font_config,
        "typography": font_config,
        "style_config": font_config_path,
        "style_config_path": font_config_path,
        "style_config_data": font_config,
        "style": font_config,
        "style_lock": font_config,
        "plan_font": plan_font,
        "corrections": all_records,
        "corrections_applied": corrections_payload,
        "corrections_applied_path": corrections_path,
        "label_map": label_map,
        "corrections_path": corrections_path,
        "unmatched_labels": unmatched,
        "label_failures": failures,
        "sources": sources_payload,
        "source_files": inputs,
        "outputs": output_files,
        "output_files": output_files,
        "files": output_files,
        "artifacts": output_files,
        "output_contract": contract,
        "required_fields": required_fields,
        "required_files": required_files,
        "contract_gaps": [],
        "contract_file_aliases": contract_aliases,
        "verification": {},
        "verification_file": verification_path,
        "verification_path": verification_path,
        "report": report_path,
        "report_path": report_path,
        "image_model": {"requests_file": image_edit_requests_path} if image_edit_requests_path else {},
        "image_edit_requests": image_edit_requests_path,
        "uncertainties": uncertainties,
        "limitations": list(dict.fromkeys(limitations)),
        "generated_at": _now(),
        "plan_path": str(plan_path),
        "plan_sha256": _sha256(plan_path),
    }
    result["contract_gaps"] = list(dict.fromkeys([*contract_file_gaps, *result.get("contract_gaps", [])]))
    _fill_required_fields(result, required_fields, plan)
    # Update files/summary fields after required-field adds may have introduced files.
    # Build verification checks (before final write so result can include it).
    external_figs = [e for e in figure_entries if e.get("mode") == "external"]
    visual_check_ok = all(bool(e.get("visual_verified")) for e in external_figs) if external_figs else True
    language_ok = True
    for rec in label_records:
        if rec.get("language_ok") is False:
            language_ok = False
    verification: dict[str, Any] = {
        "passed": False,
        "checks": [],
        "contract_gaps": list(result.get("contract_gaps") or []),
        "label_check_passed": bool(label_check.get("passed")),
        "generated_at": _now(),
    }
    for e in figure_entries:
        primary = e.get("svg") or e.get("png") or e.get("output_pdf")
        exists = bool(primary and (out_dir / primary).exists())
        verification["checks"].append({"id": f"figure:{e.get('id')}:output", "passed": exists, "detail": primary or "missing output"})
        verification["checks"].append({"id": f"figure:{e.get('id')}:graphics", "passed": e.get("graphics_preserved") is True, "detail": f"graphics_preserved={e.get('graphics_preserved')}"})
        verification["checks"].append({"id": f"figure:{e.get('id')}:non_target_text", "passed": e.get("non_target_text_preserved") is True, "detail": f"non_target_text_preserved={e.get('non_target_text_preserved')}"})
    verification["checks"].append({"id": "label_check", "passed": bool(label_check.get("passed")), "detail": json.dumps(label_check.get("summary"), ensure_ascii=False, default=str)})
    verification["checks"].append({"id": "language_version", "passed": bool(language_ok and plan_language), "detail": f"target_language={plan_language}"})
    verification["checks"].append({"id": "external_visual_verification", "passed": bool(visual_check_ok), "detail": "agent visual verification required for raster/external figures" if external_figs else "not applicable"})
    verification["checks"].append({"id": "required_fields", "passed": not any(str(g).startswith("required_field:") or str(g).startswith("contract_map:") for g in result.get("contract_gaps") or []), "detail": ", ".join(str(g) for g in (result.get("contract_gaps") or [])) or "ok"})
    verification["checks"].append({"id": "required_files", "passed": not any(str(g).startswith("required_file:") for g in result.get("contract_gaps") or []), "detail": ", ".join(str(g) for g in (result.get("contract_gaps") or [])) or "ok"})
    verification["checks"].append({"id": "png_previews", "passed": not any(e.get("png_error") for e in figure_entries), "detail": "; ".join(str(e.get("png_error")) for e in figure_entries if e.get("png_error")) or "ok"})
    verification["checks"].append({"id": "term_changes", "passed": all(r.get("passed") for r in term_records), "detail": f"{len(term_records)} term-changed labels"})
    verification["passed"] = all(bool(c.get("passed")) for c in verification["checks"])
    result["verification"] = verification
    # Refresh any required fields that refer to the completed verification object.
    for field in required_fields:
        low = str(field).casefold()
        if ("verif" in low or "check" in low) and "file" not in low and "path" not in low and "label" not in low:
            result[str(field)] = verification
    if not verification["passed"] and result.get("status") == "completed":
        result["status"] = "partial"
    if result.get("status") != status:
        status = str(result.get("status"))
    result["status"] = status
    result["summary"]["status"] = status
    for field in required_fields:
        if "status" in str(field).casefold():
            result[str(field)] = status
    # Write the final human-readable report.
    try:
        _write_text_pair(out_dir, "report.md", report_path, _render_report(result))
    except Exception as exc:
        result["limitations"].append(f"report generation warning: {type(exc).__name__}: {exc}")
        _write_text_pair(out_dir, "report.md", report_path, "# Figure Text Report\n\nReport generation failed; see result.json.\n")
    # Final result and verification.
    _write_json(out_dir / "result.json", result)
    if artifact_paths.get("result_json") and artifact_paths["result_json"] != "result.json":
        _write_json(out_dir / artifact_paths["result_json"], result)
    verification_out = dict(verification)
    verification_out["result_sha256"] = _sha256(out_dir / "result.json")
    verification_out["generated_at"] = _now()
    _write_json(out_dir / "verification.json", verification_out)
    if artifact_paths.get("verification_json") and artifact_paths["verification_json"] != "verification.json":
        _write_json(out_dir / artifact_paths["verification_json"], verification_out)
    # Ensure any required aliases for result/verification are present too.
    for rel in required_files:
        name = Path(rel).name.casefold()
        target = out_dir / rel
        if name in {"result.json", "verification.json"} and not target.exists():
            source = out_dir / name
            if source.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
    return result


# ---------------------------------------------------------------------------
# Independent re-check command
# ---------------------------------------------------------------------------


def verify_result(result_path: Path, out_dir: Path | None = None) -> dict[str, Any]:
    result_path = Path(result_path).resolve()
    out_dir = Path(out_dir).resolve() if out_dir else result_path.parent
    result = _load_json(result_path)
    if not isinstance(result, Mapping):
        return {"passed": False, "errors": ["result.json is not a JSON object"], "checks": []}
    checks: list[dict[str, Any]] = []
    errors: list[str] = []
    case_id = result.get("case_id")
    checks.append({"id": "case_id", "passed": bool(case_id), "detail": str(case_id)})
    status = result.get("status")
    checks.append({"id": "status_not_failed", "passed": status != "failed", "detail": str(status)})
    label_check_path = out_dir / str(result.get("label_check") or "label_check.json")
    lb_exists = label_check_path.exists()
    checks.append({"id": "label_check_file", "passed": lb_exists, "detail": str(label_check_path)})
    if lb_exists:
        try:
            lc = _load_json(label_check_path)
            checks.append({"id": "label_check_passed", "passed": bool(lc.get("passed")), "detail": json.dumps(lc.get("summary"), ensure_ascii=False, default=str)})
        except Exception as exc:
            checks.append({"id": "label_check_parse", "passed": False, "detail": f"{type(exc).__name__}: {exc}"})
    for rel in result.get("required_files") or []:
        target = out_dir / str(rel)
        checks.append({"id": f"required_file:{rel}", "passed": target.exists(), "detail": str(rel)})
    for field in result.get("required_fields") or []:
        checks.append({"id": f"required_field:{field}", "passed": result.get(field) is not None, "detail": "present" if result.get(field) is not None else "missing"})
    for fig in result.get("figures") or []:
        fid = fig.get("id")
        output = fig.get("svg") or fig.get("png") or fig.get("output_pdf")
        exists = bool(output and (out_dir / output).exists())
        checks.append({"id": f"figure:{fid}:output", "passed": exists, "detail": str(output or "")})
        if fig.get("mode") == "svg" and fig.get("svg"):
            out_svg = out_dir / fig["svg"]
            try:
                out_bundle = _analyze_svg_texts(out_svg)
                out_infos = list(out_bundle.get("texts") or [])
                checks.append({"id": f"figure:{fid}:svg_parse", "passed": not out_bundle.get("error"), "detail": str(out_bundle.get("error") or "ok")})
                # Re-check label text records against actual output text.
                label_records = [r for r in (fig.get("labels") or []) if r.get("kind", "label") == "label"]
                by_index = {int(i.get("index")): i for i in out_infos}
                for rec in label_records:
                    idx = rec.get("input_index")
                    out_i = by_index.get(int(idx)) if idx is not None else None
                    actual = str(out_i.get("text") or "") if out_i else None
                    if actual is not None:
                        rec_ok = _nfc(actual) == _nfc(str(rec.get("actual_text") or "")) and _nfc(actual) == _nfc(str(rec.get("expected_extracted_text") or rec.get("expected_text") or ""))
                    else:
                        rec_ok = bool(rec.get("passed")) and fig.get("mode") != "svg"
                    checks.append({"id": f"label:{fid}:{rec.get('label_id')}", "passed": rec_ok, "detail": f"expected={rec.get('expected_text')!r} actual={actual!r}"})
                # Recompute graphics signature if source is available.
                src = fig.get("source_svg") or fig.get("input")
                if src and Path(src).exists() and Path(src).suffix.lower() == ".svg":
                    src_sig = _graphics_signature_file(Path(src))
                    out_sig = _graphics_signature_file(out_svg)
                    checks.append({"id": f"figure:{fid}:graphics", "passed": src_sig == out_sig, "detail": "graphics signature match" if src_sig == out_sig else "non-text graphics differ"})
            except Exception as exc:
                checks.append({"id": f"figure:{fid}:recheck", "passed": False, "detail": f"{type(exc).__name__}: {exc}"})
        if fig.get("png"):
            checks.append({"id": f"figure:{fid}:png", "passed": (out_dir / fig["png"]).exists(), "detail": fig.get("png")})
        if fig.get("mode") == "external":
            checks.append({"id": f"figure:{fid}:visual_check", "passed": bool(fig.get("visual_verified")), "detail": "agent visual verification required"})
    label_recs = result.get("label_records") or [r for r in (result.get("labels") or []) if r.get("kind") == "label"]
    checks.append({"id": "labels_all_present", "passed": all(r.get("passed") for r in label_recs), "detail": f"{len(label_recs)} label records"})
    checks.append({"id": "label_check_consistent", "passed": bool(result.get("label_check_passed")), "detail": str(result.get("label_check_passed"))})
    checks.append({"id": "verification_self_consistent", "passed": bool((result.get("verification") or {}).get("passed")), "detail": "stored verification"})
    checks.append({"id": "contract_gaps", "passed": not result.get("contract_gaps"), "detail": ", ".join(str(x) for x in (result.get("contract_gaps") or [])) or "none"})
    passed = all(bool(c.get("passed")) for c in checks)
    return {"passed": passed, "checks": checks, "errors": errors, "result_path": str(result_path), "generated_at": _now()}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _default_case_path() -> str:
    for candidate in ("/input/case.json", "case.json", "input/case.json"):
        if Path(candidate).exists():
            return candidate
    return "/input/case.json"


def _default_out_path() -> str:
    return "/app/output" if Path("/app").is_dir() else "output"


def _default_work_path() -> str:
    return "/app/work" if Path("/app").is_dir() else "work"


def _print_inspect(profile: Mapping[str, Any]) -> None:
    print(f"case_id: {profile.get('case_id')}")
    print(f"case_path: {profile.get('case_path')}")
    print(f"task material: {', '.join(profile.get('task_sources') or []) or 'none'}")
    print("")
    print("Language evidence (never inferred from the conversation prompt):")
    for h in (profile.get("language_hints") or [])[:12]:
        print(f"  - {h.get('language') or '?'} [{h.get('origin_kind')} rank={h.get('rank')}] {h.get('origin')}: {h.get('reason') or h.get('value')}")
    print(f"  task text detection: {json.dumps(profile.get('task_language'), ensure_ascii=False)}")
    print("")
    print("Label candidates:")
    for c in profile.get("label_candidates") or []:
        print(f"  - {c.get('id')} kind={c.get('kind')} count={c.get('count')} score={c.get('score')} languages={json.dumps(c.get('languages'), ensure_ascii=False)}")
        for e in (c.get("entries") or [])[:3]:
            print(f"      {e.get('id') or e.get('label_name') or ''}: {e.get('source')!r} -> target={e.get('target')!r} zh={e.get('zh')!r} en={e.get('en')!r} pos={e.get('position') or e.get('bbox')}")
    print("")
    print("Terms candidates:")
    for c in profile.get("terms_candidates") or []:
        print(f"  - {c.get('id')} count={c.get('count')} score={c.get('score')}")
    print("")
    print("Font hints:")
    for f in profile.get("font_candidates") or []:
        print(f"  - {f.get('origin')}: {json.dumps(f.get('font'), ensure_ascii=False)}")
    print("")
    print("Output contract:")
    print(f"  required_fields: {profile.get('required_fields')}")
    print(f"  required_files: {profile.get('required_files')}")
    if profile.get("contract") is None:
        print("  (no embedded/separate output_contract found)")
    print("")
    print("Figures:")
    for f in profile.get("svg_figures") or []:
        print(f"  SVG {f.get('rel')} ({f.get('canvas')}, viewBox={f.get('viewBox')}, texts={len(f.get('texts') or [])}, error={f.get('error')})")
        for t in (f.get("texts") or [])[:20]:
            print(f"      [{t.get('index')}] id={t.get('id')!r} visible={t.get('visible')} x={t.get('x')} y={t.get('y')} size={t.get('font_size')} text={t.get('text')!r}")
        if len(f.get("texts") or []) > 20:
            print(f"      ... {len(f.get('texts') or []) - 20} more (use --json for all)")
    for f in profile.get("raster_figures") or []:
        print(f"  RASTER {f.get('rel')} ({f.get('size')} bytes) — requires image edit or manual review")
    for f in profile.get("other_images") or []:
        print(f"  DOCUMENT {f.get('rel')} — requires image edit / external conversion")
    if not profile.get("svg_figures") and not profile.get("raster_figures") and not profile.get("other_images"):
        print("  (no figures found)")
    print("")
    print("Top-level input files:")
    for f in profile.get("input_files") or []:
        print(f"  - {f.get('rel')} ({f.get('size')} bytes)")
    print("")
    if profile.get("task_text"):
        print("Task text (truncated):")
        print(str(profile.get("task_text"))[:3000])
    print("")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Text Forge — scientific figure text correction and bilingual typesetting")
    parser.add_argument("--version", action="version", version=f"text_forge {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="discover figures, label tables, fonts, language evidence and the output contract")
    p_inspect.add_argument("--case", default=_default_case_path(), help="case.json path or input directory")
    p_inspect.add_argument("--json", action="store_true", help="print the machine-readable profile")
    p_inspect.add_argument("--out", default=None, help="optional path to write the profile JSON")
    p_inspect.add_argument("--work", default=_default_work_path(), help="accepted for CLI compatibility with other figure skills")

    p_draft = sub.add_parser("draft-plan", help="create an editable draft plan from discovered materials")
    p_draft.add_argument("--case", default=_default_case_path())
    p_draft.add_argument("--out", default=None, help="plan.json output path (default <work>/plan.json)")
    p_draft.add_argument("--work", default=_default_work_path(), help="work directory")
    p_draft.add_argument("--map", default=None, help="label/terms candidate id or origin substring to use")
    p_draft.add_argument("--language", default=None, help="en|zh|bilingual|source (must follow the case task, not the prompt language)")

    p_apply = sub.add_parser("apply", help="apply the plan and write figures, checks, fonts and result.json")
    p_apply.add_argument("--case", default=_default_case_path())
    p_apply.add_argument("--plan", required=True)
    p_apply.add_argument("--out", default=_default_out_path(), help="output directory (default /app/output when available)")
    p_apply.add_argument("--work", default=_default_work_path(), help="work directory")
    p_apply.add_argument("--json", action="store_true", help="print a compact machine-readable summary")

    p_verify = sub.add_parser("verify", help="independently re-check a produced result and its label records")
    p_verify.add_argument("--case", default=None, help="accepted for CLI compatibility; verification uses result.json")
    p_verify.add_argument("--result", default=str(Path(_default_out_path()) / "result.json"))
    p_verify.add_argument("--out", default=None, help="output directory if different from the result file parent")
    p_verify.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "inspect":
        profile = discover_profile(Path(args.case))
        if args.out:
            _write_json(Path(args.out), _profile_for_json(profile))
        if args.json:
            print(json.dumps(_profile_for_json(profile), ensure_ascii=False, indent=2, default=str))
        else:
            _print_inspect(profile)
        return 0
    if args.command == "draft-plan":
        case_path, case_dir, case_data = _case_path_and_dir(Path(args.case))
        profile = discover_profile(case_path)
        plan = _draft_plan(profile, requested_map=args.map, language_override=args.language)
        out = Path(args.out) if args.out else Path(args.work) / "plan.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        _write_json(out, plan)
        print(f"draft plan written: {out.resolve()}")
        print(f"case_id: {plan.get('case_id')}")
        print(f"target_language: {plan.get('target_language')} (source={plan.get('language_evidence', {}).get('source') if isinstance(plan.get('language_evidence'), Mapping) else None})")
        print(f"figures: {len(plan.get('figures') or [])}")
        print(f"labels: {len(plan.get('labels') or [])}")
        print(f"terms: {len(plan.get('terms') or [])}")
        print("notes:")
        for n in plan.get("notes") or []:
            print(f"  - {n}")
        print("Review language, label mapping, fonts and output names before apply. Do not invent translations.")
        return 0
    if args.command == "apply":
        result = apply_plan(Path(args.case), Path(args.plan), Path(args.out), Path(args.work))
        if args.json:
            print(json.dumps({
                "case_id": result.get("case_id"),
                "status": result.get("status"),
                "target_language": result.get("target_language"),
                "label_check_passed": result.get("label_check_passed"),
                "label_check": result.get("label_check"),
                "figures": [{"id": f.get("id"), "mode": f.get("mode"), "status": f.get("status"), "svg": f.get("svg"), "png": f.get("png")} for f in (result.get("figures") or [])],
                "output_files": result.get("output_files") or result.get("outputs"),
                "contract_gaps": result.get("contract_gaps") or [],
                "result_path": str((Path(args.out) / "result.json").resolve()),
            }, ensure_ascii=False, indent=2, default=str))
            return 0 if result.get("status") in {"completed", "partial"} else 2
        print(f"status: {result.get('status')}")
        print(f"target_language: {result.get('target_language')}")
        print(f"label_check: {'passed' if result.get('label_check_passed') else 'FAILED/partial'} ({result.get('label_check')})")
        print(f"figures: {len(result.get('figures') or [])}")
        print(f"output: {Path(args.out).resolve()}")
        if result.get("contract_gaps"):
            print("contract gaps:")
            for g in result.get("contract_gaps"):
                print(f"  - {g}")
        return 0 if result.get("status") in {"completed", "partial"} else 2
    if args.command == "verify":
        report = verify_result(Path(args.result), Path(args.out) if args.out else None)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        else:
            print(f"verification passed: {report.get('passed')}")
            for chk in report.get("checks") or []:
                print(f"  [{'x' if chk.get('passed') else ' '}] {chk.get('id')}: {chk.get('detail')}")
        return 0 if report.get("passed") else 2
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

