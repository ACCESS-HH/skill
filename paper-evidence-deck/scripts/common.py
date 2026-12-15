#!/usr/bin/env python3
"""Shared utilities for the Paper Evidence Deck Skill.

The helpers in this module are dependency-light.  PDF and PPTX specific
features are behind optional imports so that inspection tools still work in a
plain Python environment.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCHEMA_VERSION = "1.0.0"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load_json(path: str | os.PathLike[str]) -> Any:
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8-sig"))


def dump_json(path: str | os.PathLike[str], data: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256_file(path: str | os.PathLike[str]) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def file_record(path: str | os.PathLike[str], root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    p = Path(path).resolve()
    rec: dict[str, Any] = {
        "path": str(p),
        "bytes": p.stat().st_size,
        "sha256": sha256_file(p),
    }
    if root is not None:
        try:
            rec["relative_path"] = p.relative_to(Path(root).resolve()).as_posix()
        except ValueError:
            pass
    return rec


def which(names: Sequence[str]) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def run_command(cmd: Sequence[str], timeout: int = 300, cwd: str | None = None) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            list(cmd), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, cwd=cwd, check=False,
        )
        return {
            "command": list(cmd),
            "returncode": proc.returncode,
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
            "error": None,
        }
    except Exception as exc:
        return {
            "command": list(cmd),
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": f"{type(exc).__name__}: {exc}",
        }


def parse_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        m = re.search(r"-?\d+", value.replace(",", ""))
        if m:
            try:
                return int(m.group(0))
            except ValueError:
                return None
    return None


def parse_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, str):
        m = re.search(r"[-+]?\d+(?:\.\d+)?", value.replace(",", ""))
        if m:
            try:
                f = float(m.group(0))
                return f if math.isfinite(f) else None
            except ValueError:
                return None
    return None


def parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in {"true", "yes", "y", "1", "on", "enable", "enabled"}:
            return True
        if v in {"false", "no", "n", "0", "off", "disable", "disabled"}:
            return False
    return None


def parse_preserve(raw: Any) -> list[int]:
    """Parse a preserve_slides field (1-based indices or a comma list)."""
    if raw is None:
        return []
    if isinstance(raw, bool):
        return []
    items = raw if isinstance(raw, (list, tuple)) else re.split(r"[,;\s]+", str(raw))
    out: list[int] = []
    for item in items:
        if isinstance(item, Mapping):
            val = item.get("index") or item.get("slide") or item.get("id") or item.get("page")
            if val is not None:
                n = parse_int(val)
                if n is not None:
                    out.append(n)
            continue
        for n in re.findall(r"\d+", str(item)):
            out.append(int(n))
    return list(dict.fromkeys(n for n in out if n >= 1))


def parse_language(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    s = value.strip().lower()
    if not s:
        return None
    if any(x in s for x in ("zh", "chinese", "中文", "汉语", "普通话")):
        return "zh"
    if any(x in s for x in ("en", "english", "英文", "英语")):
        return "en"
    return s


def detect_language(text: str) -> str:
    if not text:
        return "unknown"
    cjk = len(re.findall(r"[\u3400-\u9fff\uf900-\ufaff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if cjk >= 20 and cjk * 3 >= latin:
        return "zh"
    if latin >= 20:
        return "en"
    return "unknown"


def compact_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def normalize_for_match(text: str) -> str:
    """Normalise text for verbatim-quote and render-parity comparisons.

    It handles Unicode ligatures, full-width punctuation, curly quotes, soft
    hyphens, line-end hyphenation, and whitespace changes introduced by PDF
    text extraction.
    """
    s = unicodedata.normalize("NFKC", text or "")
    s = s.replace("\u00ad", "")
    s = re.sub(r"-\s*\n\s*", "", s)
    s = s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    s = s.replace("–", "-").replace("—", "-").replace("−", "-").replace("−", "-")
    s = compact_ws(s)
    return s.lower()


def compact_for_match(text: str) -> str:
    return re.sub(r"\s+", "", normalize_for_match(text))


def read_text_maybe(path: str | os.PathLike[str]) -> str | None:
    p = Path(path)
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return p.read_text(encoding=enc)
        except Exception:
            continue
    return None


def canonical_refs(ref: Any) -> list[str]:
    """Expand figure/table citations to canonical ``Fig. N``/``Table N`` forms.

    Supports English and Chinese labels, Figure/Fig., Table/Tab., supplementary
    prefixes/IDs, subfigure letters, lists and simple ranges.  The function is
    deliberately conservative: it returns an empty list instead of guessing
    when the input is not a figure/table citation.
    """
    if ref is None:
        return []
    s = unicodedata.normalize("NFKC", str(ref)).strip()
    if not s:
        return []
    s = re.sub(r"\s+", " ", s)
    m = re.match(
        r"^(?P<supp>supplementary\s+|supp\.?\s+)?(?P<kind>fig(?:ure)?s?|tab(?:le)?s?|图|表)\.?\s*(?P<body>.+)$",
        s, re.I,
    )
    if not m:
        return []
    kind_token = m.group("kind").lower()
    kind = "Fig." if kind_token.startswith(("fig", "图")) else "Table"
    body = m.group("body")
    # Remove an optional plural trailing letter / "and" words.
    body = body.replace("，", ",").replace("、", ",").replace("和", ",").replace("&", ",")
    # Use each comma/and-separated token; expand ranges with '-'.
    tokens: list[str] = []
    for part in re.split(r",|\band\b", body, flags=re.I):
        part = part.strip().strip(".;:")
        if not part:
            continue
        rng = re.fullmatch(r"([SA]?\d+(?:\.\d+)?)\s*[–—\-~]\s*([SA]?\d+(?:\.\d+)?)", part, re.I)
        if rng:
            a, b = rng.group(1), rng.group(2)
            try:
                na, nb = int(re.sub(r"\D", "", a)), int(re.sub(r"\D", "", b))
                prefix = "S" if a.upper().startswith("S") else ("A" if a.upper().startswith("A") else "")
                if nb >= na and nb - na <= 30:
                    tokens.extend([f"{prefix}{n}" for n in range(na, nb + 1)])
                    continue
            except ValueError:
                pass
            tokens.append(a)
            continue
        # Single id, optionally with a subfigure letter/number.
        mm = re.fullmatch(r"([SA]?\d+(?:\.\d+)?)(?:[a-z]|\(\w\))?", part, re.I)
        if mm:
            tokens.append(mm.group(1))
    out: list[str] = []
    for t in tokens:
        t = t.strip()
        if not t:
            continue
        base = re.sub(r"[a-z]$", "", t) if re.match(r"^[SA]?\d+[a-z]$", t) else t
        prefix = "S" if base.upper().startswith("S") else ("A" if base.upper().startswith("A") else "")
        num = re.sub(r"^[SA]", "", base)
        if not num:
            continue
        # Discard multi-page ranges that weren't expanded.
        if "-" in num:
            continue
        out.append(f"{kind} {prefix}{num}")
    return list(dict.fromkeys(out))


def ref_sort_key(ref: str) -> tuple[int, int]:
    m = re.match(r"(Fig\.|Table)\s+([SA]?)(\d+)", ref)
    if not m:
        return (9, 0)
    return (1 if m.group(1).startswith("Table") else 0, int(m.group(3)))


def find_files(root: str | os.PathLike[str], suffixes: Sequence[str]) -> list[Path]:
    p = Path(root)
    if not p.exists():
        return []
    suf = {s.lower() if s.startswith(".") else "." + s.lower() for s in suffixes}
    return sorted(q for q in p.rglob("*") if q.is_file() and q.suffix.lower() in suf)


def resolver_path(value: Any, bases: Sequence[Path]) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip().strip("'\"")
    p = Path(raw)
    candidates = [p] if p.is_absolute() else [b / p for b in bases]
    for c in candidates:
        try:
            if c.is_file():
                return c.resolve()
        except OSError:
            continue
    return None


def deep_find_strings(obj: Any, key_tokens: set[str]) -> list[str]:
    """Collect string values whose key path contains any of the given tokens."""
    out: list[str] = []

    def walk(x: Any, path: list[str]) -> None:
        if isinstance(x, Mapping):
            for k, v in x.items():
                ks = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(k)).lower()
                toks = set(re.findall(r"[a-z0-9]+", ks))
                if isinstance(v, str) and (toks & key_tokens):
                    out.append(v)
                walk(v, path + [str(k)])
        elif isinstance(x, list):
            for v in x:
                walk(v, path)

    walk(obj, [])
    return out


def pick_text(case: Mapping[str, Any], aliases: Sequence[str]) -> Any:
    """Find the first scalar value under any of the aliases (recursively)."""
    target = {a.lower().replace("-", "_") for a in aliases}
    found: list[Any] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, Mapping):
            for k, v in obj.items():
                ks = str(k).lower().replace("-", "_")
                if ks in target and not isinstance(v, (Mapping, list)):
                    found.append(v)
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)

    walk(case)
    return found[0] if found else None


def walk_values(obj: Any) -> Iterable[Any]:
    yield obj
    if isinstance(obj, Mapping):
        for v in obj.values():
            yield from walk_values(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk_values(v)


def text_stats(text: str) -> dict[str, Any]:
    cjk = len(re.findall(r"[\u3400-\u9fff\uf900-\ufaff]", text or ""))
    words = len(re.findall(r"[A-Za-z0-9]+", text or ""))
    return {"chars": len(text or ""), "cjk_chars": cjk, "latin_words": words}


def parse_bullets(raw: Any) -> list[dict[str, Any]]:
    """Normalise the many acceptable bullet shapes into {text, level}."""
    out: list[dict[str, Any]] = []
    if raw is None:
        return out
    items = raw if isinstance(raw, list) else [raw]
    for item in items:
        if item is None:
            continue
        if isinstance(item, Mapping):
            text = item.get("text") or item.get("content") or item.get("bullet") or ""
            try:
                level = max(0, int(item.get("level", 0) or 0))
            except Exception:
                level = 0
            if str(text).strip():
                out.append({"text": compact_ws(str(text)), "level": level})
        elif isinstance(item, (list, tuple)):
            for sub in item:
                out.extend(parse_bullets([sub]))
        else:
            text = compact_ws(str(item))
            if text:
                out.append({"text": text, "level": 0})
    return out


def notes_to_text(raw: Any, language: str = "en") -> str:
    """Combine a string or transition/emphasis/QA dict into speaker-note prose."""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, list):
        return "\n".join(str(x) for x in raw if str(x).strip()).strip()
    if isinstance(raw, Mapping):
        if any(k in raw for k in ("transition", "emphasis", "backup", "qa")):
            zh = str(language).lower().startswith("zh")
            labels = {
                "transition": "过渡" if zh else "Transition",
                "emphasis": "重点" if zh else "Emphasis",
                "backup": "补充" if zh else "Backup",
                "limits": "边界" if zh else "Limits",
            }
            parts: list[str] = []
            for key in ("transition", "emphasis", "backup", "limits"):
                val = raw.get(key)
                if isinstance(val, str) and val.strip():
                    parts.append(f"{labels[key]}：{val.strip()}" if zh else f"{labels[key]}: {val.strip()}")
                elif isinstance(val, list):
                    vals = [str(x).strip() for x in val if str(x).strip()]
                    if vals:
                        parts.append(f"{labels[key]}：" + "；".join(vals) if zh else f"{labels[key]}: " + "; ".join(vals))
            qa = raw.get("qa")
            if isinstance(qa, str) and qa.strip():
                parts.append(("预判问答：" if zh else "Q&A: ") + qa.strip())
            elif isinstance(qa, list):
                for item in qa:
                    if isinstance(item, Mapping):
                        q = str(item.get("question", "")).strip()
                        a = str(item.get("answer", "")).strip()
                        if q or a:
                            parts.append((f"问：{q}\n答：{a}" if zh else f"Q: {q}\nA: {a}").strip())
                    elif isinstance(item, str) and item.strip():
                        parts.append(item.strip())
            if parts:
                return "\n".join(parts)
        # Generic mapping: flatten values.
        vals: list[str] = []
        for v in raw.values():
            if isinstance(v, str) and v.strip():
                vals.append(v.strip())
            elif isinstance(v, list):
                vals.extend(str(x).strip() for x in v if str(x).strip())
        return "\n".join(vals).strip()
    return str(raw)


def slide_assets(spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return figures + tables + generic assets with a unified shape."""
    out: list[dict[str, Any]] = []
    for key in ("figures", "tables", "assets"):
        val = spec.get(key)
        if not isinstance(val, list):
            continue
        for item in val:
            if not isinstance(item, Mapping):
                continue
            d = dict(item)
            d.setdefault("asset_kind", "table" if key == "tables" else ("figure" if key == "figures" else "asset"))
            if key == "tables":
                d.setdefault("kind", "table")
            out.append(d)
    return out


def slide_text(spec: Mapping[str, Any]) -> str:
    """All user-visible slide text used for density/notes-overlap checks."""
    parts = [str(spec.get("title") or ""), str(spec.get("subtitle") or ""), str(spec.get("claim") or "")]
    for b in parse_bullets(spec.get("bullets")):
        parts.append(b["text"])
    return "\n".join(p for p in parts if p)


ROLE_ALIASES = {
    "title": "title", "cover": "title", "opening": "title",
    "agenda": "agenda", "outline": "agenda", "roadmap": "agenda",
    "context": "context", "background": "context", "motivation": "context", "problem": "context",
    "gap": "gap", "question": "gap", "research_question": "gap",
    "method": "method", "approach": "method", "methods": "method", "methodology": "method",
    "result": "result", "results": "result", "evidence": "result", "finding": "result", "findings": "result",
    "comparison": "comparison", "ablation": "comparison", "baseline": "comparison",
    "limitation": "limitation", "limitations": "limitation", "scope": "limitation", "discussion": "limitation",
    "conclusion": "conclusion", "summary": "conclusion", "takeaway": "conclusion", "takeaways": "conclusion",
    "closing": "closing", "thanks": "closing", "q&a": "closing", "qa": "closing",
    "section": "section", "divider": "section",
    "appendix": "appendix", "backup": "appendix",
    "other": "other",
}


def normalize_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise loose deck-plan shapes to the canonical schema used by our tools."""
    deck_raw = plan.get("deck") if isinstance(plan.get("deck"), Mapping) else {}
    deck: dict[str, Any] = dict(deck_raw)
    lang = str(deck.get("language") or plan.get("language") or "en")
    deck.setdefault("language", lang)
    slides_raw = plan.get("slides")
    if not isinstance(slides_raw, list):
        slides_raw = plan.get("pages") if isinstance(plan.get("pages"), list) else []
    slides: list[dict[str, Any]] = []
    for i, raw in enumerate(slides_raw, 1):
        if not isinstance(raw, Mapping):
            continue
        s: dict[str, Any] = dict(raw)
        role_raw = str(s.get("role") or s.get("type") or "other").strip().lower()
        s["role"] = ROLE_ALIASES.get(role_raw, role_raw or "other")
        s["preserve"] = bool(s.get("preserve") or s.get("preserved") or s.get("existing"))
        s["slide_index"] = parse_int(s.get("slide_index") or s.get("existing_slide") or s.get("index"))
        title = compact_ws(str(s.get("title") or s.get("headline") or s.get("action_title") or ""))
        claim = compact_ws(str(s.get("claim") or s.get("message") or s.get("takeaway") or s.get("assertion") or ""))
        if not title and role_raw in {"title", "cover"}:
            title = compact_ws(str(deck.get("title") or ""))
        if not claim:
            claim = title
        s["title"] = title
        s["claim"] = claim
        s["subtitle"] = compact_ws(str(s.get("subtitle") or ""))
        s["layout"] = s.get("layout") or s.get("layout_name") or None
        s["bullets"] = parse_bullets(s.get("bullets") if "bullets" in s else (s.get("points") if "points" in s else s.get("content")))
        assets = slide_assets(s)
        # Support singular "figure"/"table"/"image" aliases.
        for singular in ("figure", "table", "image"):
            val = s.get(singular)
            if isinstance(val, Mapping):
                item = dict(val)
                if singular == "table":
                    item.setdefault("asset_kind", "table")
                    item.setdefault("kind", "table")
                elif singular == "figure":
                    item.setdefault("asset_kind", "figure")
                else:
                    item.setdefault("asset_kind", "asset")
                assets.append(item)
            elif isinstance(val, str):
                assets.append({"image_path": val, "asset_kind": "table" if singular == "table" else "figure", "kind": "table" if singular == "table" else "figure"})
        s["assets"] = assets
        # Keep canonical lists for callers that want them.
        s["figures"] = [a for a in assets if a.get("asset_kind") == "figure"]
        s["tables"] = [a for a in assets if a.get("asset_kind") == "table"]
        ev = s.get("evidence")
        if ev is None:
            ev = s.get("evidence_map") if isinstance(s.get("evidence_map"), Mapping) else s.get("citation")
        s["evidence"] = ev if isinstance(ev, Mapping) else ({"verbatim_quote": str(ev)} if isinstance(ev, str) else {})
        evd = s["evidence"]
        if isinstance(evd, Mapping):
            e = dict(evd)
            if "quote" in e and "verbatim_quote" not in e:
                e["verbatim_quote"] = e.get("quote")
            if "locator" in e and "source_anchor" not in e:
                e["source_anchor"] = e.get("locator")
            if "items" not in e or not isinstance(e.get("items"), list):
                # A single figure/table evidence declaration is also an item.
                e["items"] = list(e.get("items") or [])
            s["evidence"] = e
        s["notes"] = notes_to_text(s.get("notes") if "notes" in s else (s.get("speaker_notes") or s.get("narration") or s.get("speaker_notes_text")), lang)
        s["source"] = compact_ws(str(s.get("source") or s.get("footer") or ""))
        s["qa"] = s.get("qa") if isinstance(s.get("qa"), list) else []
        s["_ordinal"] = i
        slides.append(s)
    out = dict(plan)
    out["deck"] = deck
    out["slides"] = slides
    out["limitations"] = plan.get("limitations") if isinstance(plan.get("limitations"), list) else []
    out["uncertainty"] = plan.get("uncertainty") if isinstance(plan.get("uncertainty"), list) else []
    return out


def print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def python_tag() -> str:
    return f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"


def relative_to(path: str | os.PathLike[str], root: str | os.PathLike[str]) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(Path(path).resolve())
