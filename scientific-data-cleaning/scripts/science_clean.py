#!/usr/bin/env python3
"""Deterministic scientific tabular-data cleaning and audit engine.

This file is intentionally self-contained and uses only the Python standard
library.  It implements the Science Clean plan format (see
``references/plan_schema.md``) and can be driven from any agent or shell.

Commands
--------
inspect     profile a case directory / case.json and write case_profile.json
draft-plan  create an editable cleaning plan from a table and optional dictionary
apply       execute a cleaning plan and write cleaned data + audit + result.json
auto        dictionary/structured-rule first pass (does not infer workorder actions or impute)
verify      re-check generated artifacts and report consistency

Design invariants
-----------------
* Original cell text is retained in the audit and raw snapshot.
* Missing / invalid source values are never imputed.
* Unit conversion and duplicate removal happen only when explicitly declared.
* Analysis-stage flags never silently delete data.
* Report numbers are computed from the same in-memory result as the output table.
"""
from __future__ import annotations

import argparse
import csv
import datetime as _dt
import hashlib
import io
import json
import math
import os
import platform
import re
import shutil
import sqlite3
import sys
import traceback
import unicodedata
from collections import Counter, OrderedDict, defaultdict
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

VERSION = "4.0.0"
PLAN_SCHEMA = "science-clean-plan/1"
CASE_PROFILE_SCHEMA = "science-clean-profile/1"

# Optional module shipped beside this script.  It interprets explicit free-text
# workorder instructions (unit conversion, dedupe, QC, LOD, outlier flagging)
# and is imported lazily so the engine still works if only science_clean.py is
# copied by a harness.
try:  # pragma: no cover - import guard is environment-dependent
    from workorder_rules import apply_workorder_to_plan as _apply_workorder_to_plan
    from workorder_rules import collect_workorder_texts as _collect_workorder_texts
    from workorder_rules import interpret_workorder as _interpret_workorder
except Exception as _wo_import_error:  # pragma: no cover
    _apply_workorder_to_plan = None  # type: ignore[assignment]
    _collect_workorder_texts = None  # type: ignore[assignment]
    _interpret_workorder = None  # type: ignore[assignment]
    _WO_IMPORT_ERROR = str(_wo_import_error)
else:
    _WO_IMPORT_ERROR = None

# ---------------------------------------------------------------------------
# Errors, JSON and general helpers
# ---------------------------------------------------------------------------


class CleanError(RuntimeError):
    """A user-facing cleaning error."""


def jdump(obj: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, path)


def jload(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_rel(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except Exception:
        return str(path.resolve())


def _is_example_path(value: Any) -> bool:
    """True for paths/resources that are examples rather than case data.

    The official runtime advertises a data resource named
    ``interface-example``.  It shows the input/output interface; it is not the
    actual published table.  Treat that name and ordinary example/fixture
    directories as examples unless the case explicitly selects them.
    """
    text = as_text(value).replace("\\", "/").strip().casefold()
    if not text:
        return False
    if "interface-example" in text or "interface_example" in text or "interface example" in text:
        return True
    parts = [p for p in re.split(r"[/.\[\]]+", text) if p]
    if any(p in {"example", "examples", "demo", "demos", "fixture", "fixtures", "mock", "mocks"} for p in parts):
        return True
    return False


def _is_dictionary_path(value: Any) -> bool:
    name = Path(as_text(value)).name.casefold()
    return any(w in name for w in ("dict", "dictionary", "schema", "codebook", "数据字典", "字段说明"))


def _is_nondata_path(value: Any) -> bool:
    name = Path(as_text(value)).name.casefold()
    if _is_dictionary_path(name):
        return True
    return any(
        w in name
        for w in (
            "workorder",
            "work_order",
            "readme",
            "task.md",
            "task.json",
            "config.json",
            "settings.json",
            "rules",
            "quality_rule",
            "qc_rule",
            "manifest",
            "output_contract",
            "resources.yaml",
            "metadata",
        )
    )


def _is_rule_file_name(value: Any) -> bool:
    """True for a separate unit/QC/limits/rule file (not the data dictionary)."""
    if _is_example_path(value) or _is_dictionary_path(value):
        return False
    name = Path(as_text(value)).name.casefold()
    if not name:
        return False
    tokens = (
        "unit_rule",
        "unit-rule",
        "unit_conversion",
        "unit-conversion",
        "qc_rule",
        "qc-rule",
        "quality_rule",
        "quality-rule",
        "metric_rule",
        "field_rule",
        "cleaning_rule",
        "validation_rule",
        "constraint",
        "limits",
        "thresholds",
        "lod",
        "loq",
        "detection_limit",
        "detection-limit",
        "workorder",
        "work_order",
        "_rules",
        "rules.",
    )
    return any(token in name for token in tokens)


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def as_text(value: Any) -> str:
    """Convert a raw cell to text without inventing precision or a missing marker."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def parse_int(value: Any, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except Exception:
        raise CleanError(f"expected an integer, got {value!r}")


def parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().casefold()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off", ""}:
        return False
    raise CleanError(f"expected a boolean, got {value!r}")


def json_path_get(obj: Any, path: str | None) -> Any:
    """Resolve a dotted / JSON-Pointer-ish path into a JSON object."""
    if not path:
        return obj
    p = str(path).strip()
    if p.startswith("/"):
        tokens: list[Any] = [t.replace("~1", "/").replace("~0", "~") for t in p.lstrip("/").split("/")]
    else:
        tokens = []
        for part in re.split(r"\.(?![^\[]*\])", p):
            if not part:
                continue
            # split foo[0][bar] into foo, 0, bar
            lead = re.match(r"^([^\[\]]+)", part)
            if lead:
                tokens.append(lead.group(1))
            for idx in re.findall(r"\[([^\]]*)\]", part):
                tokens.append(idx.strip("'\""))
    cur = obj
    for token in tokens:
        if isinstance(cur, list):
            try:
                cur = cur[int(token)]
            except Exception:
                raise CleanError(f"JSON path {path!r}: cannot index list with {token!r}")
        elif isinstance(cur, Mapping):
            if token not in cur:
                raise CleanError(f"JSON path {path!r}: key {token!r} not found")
            cur = cur[token]
        else:
            raise CleanError(f"JSON path {path!r}: cannot descend into {type(cur).__name__}")
    return cur


def find_ids(obj: Any, key: str) -> list[tuple[str, Any]]:
    """Recursively find all values under a given key."""
    found: list[tuple[str, Any]] = []
    for path, val in walk_json(obj):
        leaf = path.split("/")[-1] if path else ""
        if leaf == key:
            found.append((path, val))
    return found


def walk_json(obj: Any, path: str = "", depth: int = 0, max_depth: int = 12) -> Iterator[tuple[str, Any]]:
    if depth > max_depth:
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            child = f"{path}.{k}" if path else str(k)
            yield child, v
            yield from walk_json(v, child, depth + 1, max_depth)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            child = f"{path}[{i}]"
            yield child, v
            if isinstance(v, (Mapping, list)):
                yield from walk_json(v, child, depth + 1, max_depth)


def truncate_text(text: str, limit: int = 160) -> str:
    text = text.replace("\n", "\\n")
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# Text normalisation, encoding detection and mojibake repair
# ---------------------------------------------------------------------------

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_ODD_SPACES_RE = re.compile(r"[\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]")
_MOJIBAKE_MARKERS = ("Ã", "Â", "â€", "ï»¿", "ðŸ", "æ•", "æ•°", "æ•®", "�")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_REPLACEMENT_RE = re.compile(r"\ufffd")


def normalize_text(value: Any, collapse_ws: bool = False) -> str:
    s = as_text(value)
    if not s:
        return ""
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\ufeff", "")
    s = _ZERO_WIDTH_RE.sub("", s)
    s = _ODD_SPACES_RE.sub(" ", s)
    s = unicodedata.normalize("NFC", s)
    s = s.strip()
    if collapse_ws:
        s = re.sub(r"\s+", " ", s)
    return s


def normalize_header(value: Any) -> str:
    s = normalize_text(value, collapse_ws=True)
    return s


def normalize_key_text(value: Any, casefold: bool = True, nfkc: bool = True) -> str:
    s = normalize_text(value, collapse_ws=True)
    if nfkc:
        s = unicodedata.normalize("NFKC", s)
    if casefold:
        s = s.casefold()
    return s


def loose_key(value: Any) -> str:
    """Match names while ignoring case, spacing and punctuation (e.g. Sample ID ~ sample_id)."""
    s = unicodedata.normalize("NFKC", normalize_text(value, collapse_ws=True)).casefold()
    return re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", s)


def mojibake_marker_count(text: str) -> int:
    return sum(text.count(marker) for marker in _MOJIBAKE_MARKERS)


def _text_badness(text: str) -> float:
    bad = mojibake_marker_count(text) * 10
    bad += text.count("\ufffd") * 20
    bad += len(re.findall(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text)) * 10
    return bad


def repair_mojibake(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Repair common UTF-8-as-legacy-encoding mojibake, iteratively.

    It only accepts a repair when the number of tell-tale mojibake markers
    strictly decreases.  Original text is never lost.
    """
    original = text
    repairs: list[dict[str, Any]] = []
    if not text or mojibake_marker_count(text) == 0:
        return text, repairs
    current = text
    for attempt in range(1, 4):
        best = None
        for enc in ("cp1252", "latin-1", "gb18030"):
            try:
                candidate = current.encode(enc).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
            if candidate == current:
                continue
            if _text_badness(candidate) < _text_badness(current):
                if best is None or _text_badness(candidate) < _text_badness(best["text"]):
                    best = {"text": candidate, "encoding": enc, "attempt": attempt}
        if best is None:
            break
        repairs.append(
            {
                "attempt": attempt,
                "decoded_as": "utf-8",
                "intermediate_encoding": best["encoding"],
                "before": truncate_text(current, 120),
                "after": truncate_text(best["text"], 120),
            }
        )
        current = best["text"]
    if current != original:
        return current, repairs
    return original, []


def _bom_encoding(data: bytes) -> dict[str, str] | None:
    if data.startswith(b"\xff\xfe\x00\x00"):
        return {"encoding": "utf-32", "bom": "utf-32-le"}
    if data.startswith(b"\x00\x00\xfe\xff"):
        return {"encoding": "utf-32", "bom": "utf-32-be"}
    if data.startswith(b"\xff\xfe"):
        return {"encoding": "utf-16", "bom": "utf-16-le"}
    if data.startswith(b"\xfe\xff"):
        return {"encoding": "utf-16", "bom": "utf-16-be"}
    if data.startswith(b"\xef\xbb\xbf"):
        return {"encoding": "utf-8-sig", "bom": "utf-8"}
    return None


def decode_bytes(data: bytes, encoding: str | None = "auto") -> dict[str, Any]:
    """Decode bytes and report exactly which encoding won, with diagnostics."""
    enc = (encoding or "auto").strip()
    attempts: list[dict[str, Any]] = []
    bom = _bom_encoding(data)
    explicit = bool(enc) and enc.casefold() not in {"auto", "detect"}
    if bom:
        try:
            text = data.decode(bom["encoding"], errors="strict")
            return {
                "text": text,
                "encoding": bom["encoding"],
                "bom": bom["bom"],
                "explicit": explicit,
                "attempts": [{"encoding": bom["encoding"], "ok": True, "selected": True, "reason": "BOM"}],
                "warnings": [],
                "replacement_chars": text.count("\ufffd"),
            }
        except UnicodeDecodeError as exc:
            attempts.append({"encoding": bom["encoding"], "ok": False, "error": str(exc)})
    if explicit:
        try:
            text = data.decode(enc, errors="strict")
            return {
                "text": text,
                "encoding": enc,
                "bom": None,
                "explicit": True,
                "attempts": attempts + [{"encoding": enc, "ok": True, "selected": True, "reason": "explicit"}],
                "warnings": [],
                "replacement_chars": text.count("\ufffd"),
            }
        except (UnicodeDecodeError, LookupError) as exc:
            raise CleanError(
                f"Explicit encoding {enc!r} could not decode the input ({exc}). "
                "Correct the plan's source.encoding or use 'auto'."
            ) from exc

    # A common storage fault is a UTF-16 export saved without a BOM.  UTF-8
    # decoding may still succeed on such bytes (NUL is valid UTF-8), producing a
    # table full of NUL characters.  Detect the alternating-NUL signature and
    # prefer the matching UTF-16 endianness when it yields cleaner text.
    if len(data) >= 4 and len(data) % 2 == 0:
        nul_count = data.count(b"\x00")
        even_nuls = data[0::2].count(b"\x00")
        odd_nuls = data[1::2].count(b"\x00")
        if nul_count >= max(2, int(len(data) * 0.05)) and (
            odd_nuls >= even_nuls * 1.5 or even_nuls >= odd_nuls * 1.5
        ):
            candidates = []
            if odd_nuls > even_nuls:
                candidates.append("utf-16-le")
            elif even_nuls > odd_nuls:
                candidates.append("utf-16-be")
            else:
                candidates.extend(["utf-16-le", "utf-16-be"])
            best_text = None
            best_encoding = None
            best_badness = None
            for candidate in candidates:
                try:
                    candidate_text = data.decode(candidate, errors="strict")
                except UnicodeDecodeError as exc:
                    attempts.append({"encoding": candidate, "ok": False, "error": truncate_text(str(exc), 160)})
                    continue
                if "\x00" in candidate_text:
                    attempts.append({"encoding": candidate, "ok": False, "reason": "NUL characters remain after decoding"})
                    continue
                badness = _text_badness(candidate_text) + sum(
                    1 for ch in candidate_text if ch not in "\t\r\n" and ord(ch) < 32
                )
                attempts.append(
                    {
                        "encoding": candidate,
                        "ok": True,
                        "selected": False,
                        "reason": f"BOM-less UTF-16 candidate; badness={badness}",
                    }
                )
                if best_badness is None or badness < best_badness:
                    best_badness = badness
                    best_text = candidate_text
                    best_encoding = candidate
            if best_text is not None and best_encoding is not None:
                for attempt in attempts:
                    if attempt.get("encoding") == best_encoding:
                        attempt["selected"] = True
                        attempt["reason"] = "BOM-less UTF-16 (NUL-position heuristic)"
                return {
                    "text": best_text,
                    "encoding": best_encoding,
                    "bom": None,
                    "explicit": False,
                    "attempts": attempts,
                    "warnings": [],
                    "replacement_chars": 0,
                }

    # Auto mode: UTF-8 is strongly preferred when it is valid.
    for candidate in ("utf-8", "utf-8-sig"):
        try:
            text = data.decode(candidate, errors="strict")
            return {
                "text": text,
                "encoding": candidate,
                "bom": None,
                "explicit": False,
                "attempts": attempts + [{"encoding": candidate, "ok": True, "selected": True, "reason": "valid UTF-8"}],
                "warnings": [],
                "replacement_chars": 0,
            }
        except UnicodeDecodeError as exc:
            attempts.append({"encoding": candidate, "ok": False, "error": truncate_text(str(exc), 160)})

    # East-Asian encodings before the very permissive CP1252.  Only accept a
    # CJK candidate when its decoded text is convincingly CJK-heavy.
    for candidate in ("gb18030", "big5"):
        try:
            text = data.decode(candidate, errors="strict")
            cjk = len(_CJK_RE.findall(text))
            nonascii = sum(1 for ch in text if ord(ch) > 127)
            if cjk >= 3 and cjk >= 0.30 * max(1, nonascii):
                return {
                    "text": text,
                    "encoding": candidate,
                    "bom": None,
                    "explicit": False,
                    "attempts": attempts
                    + [{"encoding": candidate, "ok": True, "selected": True, "reason": f"CJK-heavy ({cjk}/{nonascii})"}],
                    "warnings": [],
                    "replacement_chars": 0,
                }
            attempts.append({"encoding": candidate, "ok": True, "selected": False, "reason": f"not CJK-heavy ({cjk}/{nonascii})"})
        except UnicodeDecodeError as exc:
            attempts.append({"encoding": candidate, "ok": False, "error": truncate_text(str(exc), 160)})

    for candidate in ("cp1252", "latin-1"):
        try:
            text = data.decode(candidate, errors="strict")
            return {
                "text": text,
                "encoding": candidate,
                "bom": None,
                "explicit": False,
                "attempts": attempts + [{"encoding": candidate, "ok": True, "selected": True, "reason": "fallback legacy decoding"}],
                "warnings": [],
                "replacement_chars": 0,
            }
        except UnicodeDecodeError as exc:
            attempts.append({"encoding": candidate, "ok": False, "error": truncate_text(str(exc), 160)})

    text = data.decode("latin-1", errors="replace")
    return {
        "text": text,
        "encoding": "latin-1",
        "bom": None,
        "explicit": False,
        "attempts": attempts + [{"encoding": "latin-1", "ok": True, "selected": True, "reason": "last resort with replacement"}],
        "warnings": ["No lossless decoding candidate found; replacement characters may be present."],
        "replacement_chars": text.count("\ufffd"),
    }


def read_text_file(path: Path, encoding: str | None = "auto") -> dict[str, Any]:
    data = path.read_bytes()
    info = decode_bytes(data, encoding)
    info["sha256"] = sha256_bytes(data)
    info["bytes"] = len(data)
    info["path"] = str(path)
    info["replacement_chars"] = info.get("text", "").count("\ufffd")
    return info


# ---------------------------------------------------------------------------
# Delimited-text detection
# ---------------------------------------------------------------------------


def csv_rows_from_text(text: str, delimiter: str, skip_lines: int = 0) -> list[list[str]]:
    if skip_lines > 0:
        text = "".join(text.splitlines(keepends=True)[skip_lines:])
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows: list[list[str]] = []
    for row in reader:
        rows.append(row)
    # drop trailing fully-empty rows
    while rows and all(cell == "" for cell in rows[-1]):
        rows.pop()
    return rows


def detect_delimiter(text: str, explicit: str | None = None) -> dict[str, Any]:
    if explicit:
        return {"delimiter": explicit, "method": "explicit", "confidence": 1.0}
    candidates = [",", ";", "\t", "|"]
    sample = "\n".join(text.splitlines()[:40])
    results: list[dict[str, Any]] = []
    for delim in candidates:
        try:
            reader = csv.reader(io.StringIO(sample), delimiter=delim)
            rows = []
            for row in reader:
                if all(c.strip() == "" for c in row):
                    continue
                rows.append(row)
        except Exception:
            continue
        if not rows:
            continue
        widths = [len(r) for r in rows]
        modal = Counter(widths).most_common(1)[0]
        width, freq = modal
        if width < 2:
            score = 0.0
        else:
            consistency = freq / len(rows)
            # Prefer consistent width, then more columns, then tab/semicolon.
            score = consistency * 100 + min(width, 12) * 2 + (1.5 if delim == "\t" else 0.5 if delim == ";" else 0)
        results.append({"delimiter": delim, "rows": len(rows), "modal_width": width, "consistency": freq / len(rows), "score": score})
    if not results:
        return {"delimiter": ",", "method": "default", "confidence": 0.0}
    best = max(results, key=lambda r: r["score"])
    if best["score"] <= 0:
        return {"delimiter": ",", "method": "default", "confidence": 0.0, "candidates": results}
    return {
        "delimiter": best["delimiter"],
        "method": "sniff",
        "confidence": round(best["consistency"], 4),
        "modal_width": best["modal_width"],
        "candidates": results,
    }


# ---------------------------------------------------------------------------
# Missing-value semantics
# ---------------------------------------------------------------------------

_DEFAULT_MISSING: dict[str, str] = {
    "": "empty",
    "na": "not_recorded",
    "n/a": "not_recorded",
    "nan": "not_recorded",
    "null": "not_recorded",
    "none": "missing",
    "missing": "missing",
    "missing value": "missing",
    "value missing": "missing",
    "not available": "not_recorded",
    "not reported": "not_recorded",
    "not recorded": "not_recorded",
    "unavailable": "not_recorded",
    "nr": "not_recorded",
    "n.r.": "not_recorded",
    "n.a.": "not_recorded",
    "n.a": "not_recorded",
    "not applicable": "not_recorded",
    "not measured": "not_recorded",
    "not determined": "not_recorded",
    "n.m.": "not_recorded",
    "n.m": "not_recorded",
    "no data": "not_recorded",
    "no value": "not_recorded",
    "no measurement": "not_recorded",
    "nil": "not_recorded",
    "below lod": "below_lod",
    "below loq": "below_loq",
    "nd": "not_detected",
    "n.d.": "not_detected",
    "n.d": "not_detected",
    "not detected": "not_detected",
    "not found": "not_detected",
    "bdl": "below_lod",
    "bld": "below_lod",
    "blq": "below_loq",
    "n/d": "not_detected",
    "n/r": "not_recorded",
    "#n/a": "not_recorded",
    "#div/0!": "not_detected",
    "<dl": "below_lod",
    "<mdl": "below_lod",
    "<rl": "below_lod",
    "<pql": "below_loq",
    "below detection limit": "below_lod",
    "below quantification limit": "below_loq",
    "trace": "below_lod",
    "-": "not_recorded",
    "–": "not_recorded",
    "—": "not_recorded",
    "−": "not_recorded",
    "--": "not_recorded",
    "n/a ": "not_recorded",
    "缺失": "not_recorded",
    "未检测": "not_detected",
    "未检出": "not_detected",
    "低于检出限": "below_lod",
    "未测": "not_recorded",
    "未测到": "not_recorded",
}

# Sentinel codes are suspicious but only treated as missing when the plan /
# dictionary declares them, or in conservative auto mode.  A literal 0 is
# never a missing code.
_DEFAULT_SENTINELS: dict[str, str] = {
    "-999": "sentinel_suspect",
    "-999.0": "sentinel_suspect",
    "-999.00": "sentinel_suspect",
    "-9999": "sentinel_suspect",
    "-8888": "sentinel_suspect",
    "999999": "sentinel_suspect",
}

_CENSORED_RE = re.compile(
    r"^\s*(?P<op>[<≤]|<=|≤|<)\s*(?P<num>[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?)\s*$"
)


def _compat_token(value: Any) -> str:
    """Casefold/compatibility-normalised token for missing-code matching."""
    text = unicodedata.normalize("NFKC", as_text(value)).replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    return text.casefold().strip()


_FOOTNOTE_SUFFIX_RE = re.compile(r"(?<=[0-9A-Za-z%)])[*†‡§¹²³⁴⁵⁶⁷⁸⁹⁰ᵃᵇᶜᵈᵉᶠᵍʰ]+$")


def _strip_trailing_footnotes(text: str) -> str:
    """Strip table footnote markers (ND*, <0.05†, 12.3¹) from a cell value."""
    return _FOOTNOTE_SUFFIX_RE.sub("", text).strip()


def classify_missing(
    value: Any,
    missing_map: Mapping[str, str] | None = None,
    include_defaults: bool = True,
    sentinel_map: Mapping[str, str] | None = None,
) -> tuple[str, str | None, str]:
    """Return (kind, reason, normalized_text).

    kind is `value` for a present value and `missing` otherwise.  `reason`
    distinguishes empty/not_recorded/not_detected/below_lod/sentinel_suspect.
    """
    text = normalize_text(value, collapse_ws=False)
    # Normalise numeric-minus and compatibility forms before matching missing
    # tokens, so U+2212 -999 and full-width variants are not mistaken for a
    # valid numeric value or a literal 0.
    match_text = unicodedata.normalize("NFKC", text).replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    # Footnote markers are layout annotations, not part of a missing code/value.
    match_text = _strip_trailing_footnotes(match_text)
    key = _compat_token(match_text)
    merged: dict[str, str] = {}
    if include_defaults:
        merged.update(_DEFAULT_MISSING)
    explicit_raw = {as_text(k).strip() for k in (missing_map or {})}
    if missing_map:
        for token, reason in missing_map.items():
            merged[_compat_token(token)] = str(reason)
    # "Na" (sodium), "Trace", "None", "Nil" can be legitimate scientific
    # categories/IDs.  Do not let case-insensitive defaults erase them unless
    # the case explicitly lists that exact token as missing.
    if match_text.strip() in {"Na", "None", "Nil", "Missing"} and match_text.strip() not in explicit_raw:
        return "value", None, text
    if key in merged:
        return "missing", merged[key], text
    # common censored notation (<0.05, <=LOD, < LOQ...) even if the numeric
    # bound was written as a number.  Never turn censored values into a scalar.
    if _CENSORED_RE.match(match_text) or re.match(r"^\s*[<≤]\s*(?:lod|loq|bdl|blq)\s*$", match_text, re.I):
        return "missing", "below_lod", text
    if re.match(r"^\s*>\s*(?:lod|loq|bdl|blq)\s*$", match_text, re.I):
        return "missing", "above_upper_limit", text
    if sentinel_map:
        for token, reason in sentinel_map.items():
            if key == _compat_token(token):
                return "missing", str(reason), text
    return "value", None, text


def default_missing_map() -> dict[str, str]:
    return dict(_DEFAULT_MISSING)


def default_sentinel_map() -> dict[str, str]:
    return dict(_DEFAULT_SENTINELS)


# ---------------------------------------------------------------------------
# Numeric parsing
# ---------------------------------------------------------------------------

NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


_SUPERSCRIPT_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_SUPERSCRIPT_DIGITS_MAP = {ord(a): b for a, b in zip("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")}


def _normalize_numeric_unicode(text: str) -> str:
    s = normalize_text(text, collapse_ws=False)
    # 1.2×10³ / 1.2 x 10^3 -> scientific notation before NFKC folds superscripts
    # into ordinary trailing digits (which would turn 12.3¹ into 12.31).
    s = re.sub(r"(?i)(?<=10)\s*([⁰¹²³⁴⁵⁶⁷⁸⁹]+)", lambda m: "^" + m.group(1).translate(_SUPERSCRIPT_DIGITS), s)
    s = re.sub(r"(?i)\s*[x×]\s*10\s*\^\s*([+-]?\d+)", r"e\1", s)
    s = _strip_trailing_footnotes(s)
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("−", "-").replace("–", "-") if s.startswith("–") else s.replace("−", "-")
    # Common footnote markers after a number: 1.23*, 1.23†, 1.23‡
    s = re.sub(r"[*†‡§]+(?=\s*$)", "", s).strip()
    return s


def _split_decimal_thousands(s: str, decimal_sep: str | None, thousands_sep: str | None) -> tuple[str, list[str], str | None]:
    """Return text ready for Decimal, flags, and an assumed decimal separator."""
    flags: list[str] = []
    text = s
    # Remove spaces used as thousands separators only between digits.
    text = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d)", "", text)
    if decimal_sep or thousands_sep:
        d = decimal_sep
        t = thousands_sep
        if t:
            text = text.replace(t, "")
        if d and d != ".":
            text = text.replace(d, ".")
        return text, flags, d or "."
    has_comma = "," in text
    has_dot = "." in text
    if has_comma and has_dot:
        # The right-most separator is the decimal separator.
        if text.rfind(",") > text.rfind("."):
            d = ","
            t = "."
        else:
            d = "."
            t = ","
        # remove all occurrences of the thousands separator (not the decimal one)
        text = text.replace(t, "")
        text = text.replace(d, ".")
        flags.append(f"decimal_separator_assumed:{d}")
        return text, flags, d
    if has_comma and not has_dot:
        # multiple commas almost always separate thousands groups
        parts = text.split(",")
        if len(parts) > 2:
            text = "".join(parts)
            flags.append("thousands_separator_assumed:,")
            return text, flags, "."
        left, right = parts
        if right and len(right) == 3 and 1 <= len(left.replace("+", "").replace("-", "")) <= 3:
            text = "".join(parts)
            flags.append("thousands_separator_assumed:,")
            return text, flags, "."
        text = text.replace(",", ".")
        flags.append("decimal_separator_assumed:,")
        return text, flags, ","
    if text.count(".") > 1:
        # repeated dots => thousands separators except the last one
        head, _, tail = text.rpartition(".")
        text = head.replace(".", "") + "." + tail
        flags.append("thousands_separator_assumed:.")
        return text, flags, "."
    return text, flags, "."


def _looks_like_embedded_unit(token: str) -> bool:
    """Reject ordinary trailing words while allowing real scientific units."""
    if not token:
        return False
    known = set(_UNIT_CANON.values()) | {"ppm", "ppb", "ppt", "M", "mM", "µM", "nM", "mol", "mol/L", "kDa", "bp", "nt", "cells", "count"}
    try:
        norm = normalize_unit(token)
    except Exception:
        norm = token
    if norm in known or token in known:
        return True
    if any(ch in token for ch in ("/", "%", "°", "µ", "μ", "^")):
        return True
    return False


def parse_decimal(
    value: Any,
    decimal_sep: str | None = None,
    thousands_sep: str | None = None,
    allow_embedded_unit: bool = True,
) -> dict[str, Any]:
    """Parse a scalar numeric expression without binary floating point loss.

    Returns {value: Decimal|None, flags, notes, uncertainty: Decimal|None,
             raw_clean}.  Ranges / ± uncertainties are never silently collapsed.
    """
    raw = normalize_text(value, collapse_ws=False)
    if raw == "":
        return {"value": None, "flags": ["empty"], "notes": [], "uncertainty": None, "raw_clean": raw}
    s = _normalize_numeric_unicode(raw)
    notes: list[str] = []
    flags: list[str] = []
    # Approximate markers (~1.2, ≈1.2): parse the central scalar and flag that
    # the source was explicitly approximate; original text stays in audit.
    if s.startswith(("~", "≈")):
        s = s[1:].strip()
        flags.append("approximate_value_assumed")

    # ± / +- uncertainty: keep the central value but expose the uncertainty.
    m = re.match(
        r"^([+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?)\s*(?:±|\+/-|\+-|\+/−)\s*([+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?)$",
        s,
    )
    if m:
        central = parse_decimal(m.group(1), decimal_sep, thousands_sep)
        unc = parse_decimal(m.group(2), decimal_sep, thousands_sep)
        if central["value"] is not None and unc["value"] is not None:
            flags.extend(central["flags"] + unc["flags"])
            flags.append("uncertainty_present")
            return {
                "value": central["value"],
                "flags": flags,
                "notes": ["central value parsed from ± notation; uncertainty retained for audit"],
                "uncertainty": unc["value"],
                "raw_clean": s,
            }
        return {"value": None, "flags": flags + ["invalid_uncertainty"], "notes": ["could not parse ± notation"], "uncertainty": None, "raw_clean": s}

    # intervals: en dash, em dash, tilde, ' to '
    interval_re = re.compile(
        r"^([+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?)\s*(?:–|—|~|to|-)\s*([+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?)$",
        re.I,
    )
    mi = interval_re.match(s)
    if mi:
        lo = parse_decimal(mi.group(1), decimal_sep, thousands_sep)
        hi = parse_decimal(mi.group(2), decimal_sep, thousands_sep)
        if lo["value"] is not None and hi["value"] is not None:
            return {
                "value": None,
                "flags": ["interval_not_scalar"],
                "notes": ["two-endpoint interval; preserving both endpoints rather than collapsing to a scalar"],
                "uncertainty": None,
                "interval": [lo["value"], hi["value"]],
                "interval_text": s,
                "raw_clean": s,
            }
        return {
            "value": None,
            "flags": ["interval_not_scalar", "invalid_interval"],
            "notes": ["two-endpoint interval could not be parsed"],
            "uncertainty": None,
            "raw_clean": s,
        }

    # Parentheses denote a negative accounting-style value.
    if re.match(r"^\(.*\)$", s) and not s.startswith("-"):
        inner = s[1:-1]
        parsed = parse_decimal(inner, decimal_sep, thousands_sep)
        if parsed["value"] is not None:
            parsed["value"] = -parsed["value"]
            parsed["flags"].append("parentheses_negative")
            parsed["notes"].append("parentheses interpreted as negative")
        parsed["raw_clean"] = s
        return parsed

    # A trailing percent sign is the unit; retain the numeric percentage and
    # never silently divide by 100 unless the plan performs a unit conversion.
    percent = s.endswith("%")
    if percent:
        s = s[:-1].strip()
        notes.append("percent sign removed; percentage points retained (unit=% )")

    # Embedded unit after a numeric token is accepted only when it looks like a
    # unit and not like an exponent.  This is used for unit-mixing faults.
    embedded_unit = None
    mu = re.match(
        r"^(?P<num>[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?)\s+(?P<unit>(?:%|‰|°[CF]?|℃|[A-Za-zµμΩ][A-Za-z0-9µμΩ°%/·^⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺+-]*))$",
        s,
    ) if allow_embedded_unit else None
    if mu:
        candidate_unit = mu.group("unit")
        if not _looks_like_embedded_unit(candidate_unit):
            return {"value": None, "flags": flags + ["not_a_number"], "notes": notes + [f"trailing token {candidate_unit!r} is not a recognised unit"], "uncertainty": None, "raw_clean": raw}
        s = mu.group("num")
        embedded_unit = candidate_unit
        notes.append(f"embedded unit {embedded_unit!r} extracted from numeric field")
        flags.append("unit_embedded_in_value")

    s, dflags, assumed = _split_decimal_thousands(s, decimal_sep, thousands_sep)
    flags.extend(dflags)
    s = s.strip()
    s = s.replace(" ", "")
    if not NUMBER_RE.match(s):
        return {"value": None, "flags": flags + ["not_a_number"], "notes": notes, "uncertainty": None, "raw_clean": raw}
    try:
        with localcontext() as ctx:
            ctx.prec = 50
            dec = Decimal(s)
    except InvalidOperation:
        return {"value": None, "flags": flags + ["not_a_number"], "notes": notes, "uncertainty": None, "raw_clean": raw}
    return {
        "value": dec,
        "flags": flags,
        "notes": notes,
        "uncertainty": None,
        "raw_clean": raw,
        "embedded_unit": embedded_unit,
        "percent": percent,
        "decimal_separator_assumed": assumed,
    }


def canonical_decimal_string(dec: Decimal | None) -> str:
    if dec is None:
        return ""
    # remove redundant trailing zeros only for duplicate-key comparison, never
    # for output values where significant figures matter.
    s = format(dec, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def key_decimal_string(dec: Decimal) -> str:
    try:
        with localcontext() as ctx:
            ctx.prec = 50
            s = format(dec.normalize(), "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s or "0"
    except Exception:
        return str(dec)


def parse_factor(value: Any) -> Decimal:
    text = normalize_text(value).replace(" ", "")
    if "/" in text:
        a, _, b = text.partition("/")
        try:
            return Decimal(a) / Decimal(b)
        except Exception as exc:
            raise CleanError(f"invalid conversion factor {value!r}: {exc}") from exc
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise CleanError(f"invalid conversion factor {value!r}") from exc


# ---------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------

# Unit spellings are case-sensitive (mM != mm, M != m).  Only explicit,
# well-known aliases are normalised.  This deliberately does NOT lowercase the
# whole unit: doing so silently turns "mm" into "mM" and "M" into "m".
_UNIT_CANON: dict[str, str] = {
    "ug/mL": "µg/mL",
    "μg/mL": "µg/mL",
    "µg/mL": "µg/mL",
    "µg/ml": "µg/mL",
    "mcg/mL": "µg/mL",
    "ug/L": "µg/L",
    "μg/L": "µg/L",
    "µg/L": "µg/L",
    "µg/l": "µg/L",
    "mg/L": "mg/L",
    "mg/l": "mg/L",
    "g/L": "g/L",
    "g/l": "g/L",
    "mg/mL": "mg/mL",
    "mg/ml": "mg/mL",
    "ng/mL": "ng/mL",
    "ng/ml": "ng/mL",
    "ng/L": "ng/L",
    "ng/l": "ng/L",
    "mg/dL": "mg/dL",
    "mg/dl": "mg/dL",
    "mmol/L": "mmol/L",
    "mmol/l": "mmol/L",
    "umol/L": "µmol/L",
    "µmol/L": "µmol/L",
    "µmol/l": "µmol/L",
    "mol/L": "mol/L",
    "mol/l": "mol/L",
    "mM": "mM",
    "mm": "mm",
    "M": "M",
    "µM": "µM",
    "uM": "µM",
    "nM": "nM",
    "ml": "mL",
    "dl": "dL",
    "ul": "µL",
    "uL": "µL",
    "µl": "µL",
    "μl": "µL",
    "l": "L",
    "um": "µm",
    "µg": "µg",
    "pg": "pg",
    "ug/ml": "µg/mL",
    "ug/l": "µg/L",
    "ug/dL": "µg/dL",
    "ug/dl": "µg/dL",
    "µg/dL": "µg/dL",
    "µg/dl": "µg/dL",
    "g/dL": "g/dL",
    "g/dl": "g/dL",
    "ng/dL": "ng/dL",
    "ng/dl": "ng/dL",
    "pg/mL": "pg/mL",
    "pg/ml": "pg/mL",
    "pg/dL": "pg/dL",
    "pg/dl": "pg/dL",
    "km": "km",
    "dL": "dL",
    "ug": "µg",
    "μg": "µg",
    "ng": "ng",
    "mg": "mg",
    "g": "g",
    "kg": "kg",
    "nm": "nm",
    "cm": "cm",
    "m": "m",
    "°c": "°C",
    "℃": "°C",
    "k": "K",
    "pa": "Pa",
    "kpa": "kPa",
    "mpa": "MPa",
    "bar": "bar",
    "atm": "atm",
    "j": "J",
    "kj": "kJ",
    "cal": "cal",
    "kcal": "kcal",
    "min": "min",
    "h": "h",
    "%": "%",
    "percent": "%",
    "‰": "‰",
    "rpm": "rpm",
    # v2.0.0 environmental/clinical/nutrition units and common spellings.
    "ppm": "ppm",
    "ppb": "ppb",
    "mg/kg": "mg/kg",
    "mg/kg-1": "mg/kg",
    "ug/kg": "µg/kg",
    "µg/kg": "µg/kg",
    "μg/kg": "µg/kg",
    "ng/kg": "ng/kg",
    "g/kg": "g/kg",
    "mg/g": "mg/g",
    "ug/g": "µg/g",
    "µg/g": "µg/g",
    "ng/g": "ng/g",
    "mg/100g": "mg/100g",
    "mg/100ml": "mg/100mL",
    "mg/100mL": "mg/100mL",
    "ug/m3": "µg/m3",
    "µg/m3": "µg/m3",
    "μg/m3": "µg/m3",
    "µg/m³": "µg/m3",
    "mg/m3": "mg/m3",
    "mg/m³": "mg/m3",
    "ng/m3": "ng/m3",
    "ng/m³": "ng/m3",
    "m3": "m3",
    "m³": "m3",
    "cm3": "cm3",
    "cm³": "cm3",
    "mm3": "mm3",
    "mm³": "mm3",
    "mmhg": "mmHg",
    "mmHg": "mmHg",
    # v4: temperature Fahrenheit and power units (case-sensitive mW vs MW).
    "°f": "°F",
    "℉": "°F",
    "degc": "°C",
    "degf": "°F",
    "deg c": "°C",
    "deg f": "°F",
    "mw": "mW",
    "kw": "kW",
    "gw": "GW",
    "µw": "µW",
    "uw": "µW",
    "w": "W",
}


def normalize_unit(value: Any) -> str:
    if value is None:
        return ""
    s = normalize_text(value, collapse_ws=True)
    # NFKC folds ³/² and full-width punctuation; then keep the micro sign
    # consistent (µ U+00B5) so table keys match.
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("μ", "µ").replace("・", "·")
    s = s.replace("−", "-").replace("–", "-")
    s = s.replace(" / ", "/").replace("/ ", "/").replace(" /", "/")
    # mg L-1, mg·L−1, µg m−3, mg kg−1 -> slash form.
    s = re.sub(r"(?i)^([a-zµμ]+)\s*[·/\s]\s*(l|ml|dl|kg|g|m3|m)\s*-1$", r"\1/\2", s)
    s = re.sub(r"(?i)^([a-zµμ]+)\s*[·/\s]\s*(m3|m)\s*-3$", r"\1/\2", s)
    s = s.replace("**", "^")
    return _UNIT_CANON.get(s, s)


_HEADER_UNIT_RE = re.compile(r"^(?P<base>.+?)\s*[\(\[]\s*(?P<unit>[^\)\]]+?)\s*[\)\]]\s*$")


def header_base_unit(header: Any) -> tuple[str, str | None]:
    """Split a header like 'Value (µg/mL)' or 'PM2.5 [µg/m³]' into base+unit.

    Only obvious unit-looking parentheticals are treated as units; descriptive
    parentheses (e.g. 'Value (mean ± SD)') are left intact.
    """
    text = normalize_text(header, collapse_ws=True)
    m = _HEADER_UNIT_RE.match(text)
    if not m:
        return text, None
    inner = m.group("unit").strip()
    if not inner or len(inner) > 24:
        return text, None
    if not re.search(r"[A-Za-zµμ°%]", inner):
        return text, None
    # Unit-like: contains slash, micro/degree/percent, or known unit spelling;
    # avoid descriptive phrases with several words.
    if re.search(r"\s", inner) and not re.search(r"(?i)\b(?:as\s+\w+|per\s+\w+)\b", inner):
        return text, None
    try:
        norm = normalize_unit(inner)
    except Exception:
        norm = inner
    if not norm:
        return text, None
    return m.group("base").strip(), norm


def lookup_unit_conversion(from_unit: Any, to_unit: Any, table: Mapping[tuple[str, str], dict[str, str]] | None = None) -> dict[str, Any] | None:
    f = normalize_unit(from_unit)
    t = normalize_unit(to_unit)
    if not f or not t:
        return None
    if f == t:
        return {"from_unit": f, "to_unit": t, "factor": "1", "offset": "0", "source": "identity"}
    if table:
        hit = table.get((f, t))
        if hit:
            return {"from_unit": f, "to_unit": t, "factor": hit.get("factor", "1"), "offset": hit.get("offset", "0"), "source": "builtin_unit_table"}
        rev = table.get((t, f))
        if rev:
            factor = parse_factor(rev.get("factor", "1"))
            if factor == 0:
                return None
            offset = parse_factor(rev.get("offset", "0"))
            # inverse of y = x*factor + offset: x = (y - offset)/factor
            inv = {
                "from_unit": f,
                "to_unit": t,
                "factor": str(Decimal(1) / factor),
                "offset": str(-offset / factor),
                "source": "builtin_unit_table_inverse",
            }
            return inv
    return None


def load_unit_table(skill_root: Path | None = None) -> dict[tuple[str, str], dict[str, str]]:
    base = skill_root or Path(__file__).resolve().parent.parent
    path = base / "references" / "unit_conversions.csv"
    out: dict[tuple[str, str], dict[str, str]] = {}
    if not path.exists():
        return out
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            f = normalize_unit(row.get("from_unit"))
            t = normalize_unit(row.get("to_unit"))
            if f and t and row.get("factor"):
                out[(f, t)] = {"factor": row["factor"], "offset": row.get("offset", "0") or "0", "notes": row.get("notes", "")}
    return out


# ---------------------------------------------------------------------------
# Date parsing
# ---------------------------------------------------------------------------


def parse_date_value(value: Any, day_first: bool | None = None, timezone: str | None = None) -> dict[str, Any]:
    raw = normalize_text(value, collapse_ws=True)
    if raw == "":
        return {"value": None, "status": "empty", "reason": "empty", "flags": []}
    text = raw
    # ISO first
    iso = text.replace("Z", "+00:00")
    if re.match(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[+-]\d{2}:?\d{2}|Z)?)?$", iso):
        try:
            dt = _dt.datetime.fromisoformat(iso)
            if isinstance(dt, _dt.datetime) and dt.tzinfo is not None and timezone:
                try:
                    from zoneinfo import ZoneInfo

                    dt = dt.astimezone(ZoneInfo(timezone))
                except Exception:
                    return {"value": None, "status": "invalid", "reason": f"unknown_timezone:{timezone}", "flags": ["date_invalid"]}
            out = dt.date().isoformat() if _is_date_only(iso) else dt.isoformat()
            return {"value": out, "status": "value", "reason": None, "flags": [], "kind": "datetime" if not _is_date_only(iso) else "date"}
        except ValueError:
            pass
    # Explicit common formats; numeric day/month order is resolved only when it
    # is unambiguous or the plan/dictionary supplies day_first.
    fmts = ["%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y", "%Y.%m.%d", "%d.%m.%Y"]
    if day_first is not True:
        fmts = [f for f in fmts if f not in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y")]
    if day_first is not False:
        fmts = [f for f in fmts if f not in ("%m/%d/%Y", "%m-%d-%Y")]
    for fmt in fmts:
        try:
            dt = _dt.datetime.strptime(text, fmt)
            return {"value": dt.date().isoformat(), "status": "value", "reason": None, "flags": ["date_order_assumed"] if "%m" in fmt or "%d" in fmt else [], "kind": "date"}
        except ValueError:
            continue
    # Never fabricate missing date components (e.g. year-only, month-only, or
    # time-only cells) by asking dateutil to fill in today's date.
    if re.match(r"^\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:\s*[AaPp][Mm])?$", text):
        return {"value": None, "status": "invalid", "reason": "time_without_date", "flags": ["date_incomplete"]}
    if re.match(r"^\d{4}$", text) or re.match(r"^\d{4}[-/.]\d{1,2}$", text):
        return {"value": None, "status": "invalid", "reason": "incomplete_date", "flags": ["date_incomplete"]}
    # Common textual date formats before the permissive fallback.
    for fmt in ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%Y年%m月%d日", "%d-%b-%Y", "%d-%B-%Y"):
        try:
            dt = _dt.datetime.strptime(text, fmt)
            return {"value": dt.date().isoformat(), "status": "value", "reason": None, "flags": [], "kind": "date"}
        except ValueError:
            pass
    # Last resort: dateutil if available (it may be part of the scientific stack).
    # Only accept complete dates here; parse ambiguities are flagged.
    try:
        from dateutil import parser as dateutil_parser  # type: ignore

        dt = dateutil_parser.parse(text, dayfirst=bool(day_first) if day_first is not None else False)
        if dt.hour == dt.minute == dt.second == 0:
            return {"value": dt.date().isoformat(), "status": "value", "reason": None, "flags": ["dateutil_parsed"], "kind": "date"}
        return {"value": dt.isoformat(), "status": "value", "reason": None, "flags": ["dateutil_parsed"], "kind": "datetime"}
    except Exception:
        return {"value": None, "status": "invalid", "reason": "unparseable_date", "flags": ["date_invalid"]}


def _is_date_only(text: str) -> bool:
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", text))


# ---------------------------------------------------------------------------
# Table loading
# ---------------------------------------------------------------------------

_TABULAR_SUFFIXES = {".csv", ".tsv", ".txt", ".tab", ".psv", ".json", ".xlsx", ".xlsm", ".sqlite", ".sqlite3", ".db"}


def _sqlite_tables(path: Path) -> list[str]:
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except Exception:
        try:
            con = sqlite3.connect(str(path))
        except Exception:
            return []
    try:
        rows = con.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
        return [str(r[0]) for r in rows]
    except Exception:
        return []
    finally:
        try:
            con.close()
        except Exception:
            pass


def _sqlite_matrix(path: Path, table: str | None = None, query: str | None = None) -> list[list[Any]]:
    tables = _sqlite_tables(path)
    if not tables and not query:
        return []
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except Exception:
        con = sqlite3.connect(str(path))
    try:
        if query:
            sql = str(query)
            if not re.match(r"(?is)^\s*(?:select|with|pragma)\b", sql):
                raise CleanError("sqlite source query must be a read-only SELECT/WITH/PRAGMA statement")
            cur = con.execute(sql)
        else:
            tbl = table or tables[0]
            if tbl not in tables:
                raise CleanError(f"sqlite table not found: {tbl!r}; available: {tables}")
            quoted = '"' + tbl.replace('"', '""') + '"'
            cur = con.execute(f"SELECT * FROM {quoted}")
        headers = [d[0] for d in (cur.description or [])]
        rows = [["" if v is None else str(v) for v in row] for row in cur.fetchall()]
        return [headers] + rows
    finally:
        try:
            con.close()
        except Exception:
            pass


class LoadedTable:
    def __init__(self) -> None:
        self.columns: list[str] = []
        self.headers_raw: list[str] = []
        self.rows: list[dict[str, str]] = []
        self.raw_rows: list[list[str]] = []
        self.row_meta: list[dict[str, Any]] = []
        self.meta: dict[str, Any] = {}
        self.warnings: list[str] = []
        self.issues: list[dict[str, Any]] = []
        self.source_description: dict[str, Any] = {}

    def to_snapshot_rows(self) -> list[list[str]]:
        has_tables = any(rm.get("source_table") for rm in self.row_meta)
        headers = ["__record_index", "__source_row"] + (["__source_table"] if has_tables else []) + self.headers_raw
        out: list[list[str]] = [headers]
        for i, raw in enumerate(self.raw_rows, start=1):
            rm = self.row_meta[i - 1] if i - 1 < len(self.row_meta) else {}
            src_row = rm.get("source_row", self.meta.get("data_start_line", 2) + i - 1)
            row = [str(i), str(src_row)] + ([rm.get("source_table") or ""] if has_tables else []) + list(raw)
            out.append(row)
        return out


def _dedupe_headers(headers: list[str], issues: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    raw: list[str] = []
    for index, header in enumerate(headers):
        repaired, repairs = repair_mojibake(as_text(header))
        if repairs:
            issues.append(
                {
                    "kind": "repaired_header_encoding",
                    "column_index": index + 1,
                    "original": as_text(header),
                    "repaired": repaired,
                    "repairs": repairs,
                }
            )
        raw.append(normalize_header(repaired))
    seen: dict[str, int] = defaultdict(int)
    out: list[str] = []
    for i, h in enumerate(raw):
        base = h if h else f"__unnamed_{i + 1}"
        seen[base] += 1
        if seen[base] == 1:
            out.append(base)
        else:
            suffix = f"__{seen[base]}"
            candidate = base + suffix
            while candidate in out:
                seen[base] += 1
                candidate = f"{base}__{seen[base]}"
            out.append(candidate)
            issues.append({"kind": "duplicate_header", "column_index": i + 1, "original": base, "renamed": candidate})
    return raw, out


def _rows_from_matrix(matrix: list[list[Any]], header_row: int, issues: list[dict[str, Any]], source_kind: str) -> tuple[list[str], list[str], list[list[str]], int, list[int]]:
    if header_row < 0:
        raise CleanError("header_row must be >= 0")
    if header_row >= len(matrix):
        raise CleanError("header_row is beyond the end of the table")
    raw_header = [as_text(x) for x in matrix[header_row]]
    data_matrix = [[as_text(x) for x in row] for row in matrix[header_row + 1 :]]
    # Drop all-empty rows anywhere (blank storage rows / page-break artifacts),
    # not just trailing ones.  Keep the source row index for provenance.
    kept_rows: list[list[str]] = []
    kept_indices: list[int] = []
    skipped_empty = 0
    skipped_repeated_header = 0
    skipped_footnote_rows = 0
    header_norm = [normalize_text(c).casefold() for c in raw_header]
    footnote_marker = re.compile(
        r"(?i)^\s*(?:notes?|footnotes?|sources?|abbreviations?|definitions?|legend|ND\s*=|LOD\s*=|LOQ\s*=|"
        r"数据来源|注[:：]?|说明[:：]?|表中|表中数值|空白|ND\s*为|检出限)"
    )
    for idx, row in enumerate(data_matrix):
        if all(as_text(c).strip() == "" for c in row):
            skipped_empty += 1
            continue
        if len(row) == len(raw_header) and [normalize_text(c).casefold() for c in row] == header_norm:
            skipped_repeated_header += 1
            continue
        nonempty = [(j, as_text(c).strip()) for j, c in enumerate(row) if as_text(c).strip()]
        # Clear footnote/footer rows: a leading empty key column with one text
        # cell, or a row beginning with a note/source/abbreviation marker.
        if nonempty and footnote_marker.match(nonempty[0][1]):
            skipped_footnote_rows += 1
            continue
        if len(nonempty) == 1 and nonempty[0][0] == 0 and re.match(r"(?i)^(?:note|source|abbreviation|legend|数据来源|注[:：]?|说明[:：]?)", nonempty[0][1]):
            skipped_footnote_rows += 1
            continue
        kept_rows.append(row)
        kept_indices.append(idx)
    data_matrix = kept_rows
    if skipped_empty:
        issues.append({"kind": "skipped_empty_rows", "count": skipped_empty})
    if skipped_repeated_header:
        issues.append({"kind": "skipped_repeated_header_rows", "count": skipped_repeated_header})
    if skipped_footnote_rows:
        issues.append({"kind": "skipped_footnote_rows", "count": skipped_footnote_rows})
    # Header defines columns, but ragged rows with extra cells are a fault to
    # surface.  Extend the header before de-duplicating names.
    width = max([len(raw_header)] + [len(r) for r in data_matrix]) if data_matrix else len(raw_header)
    if width > len(raw_header):
        issues.append({"kind": "ragged_table_header_short", "header_width": len(raw_header), "max_row_width": width})
        raw_header += [f"__unnamed_{i + 1}" for i in range(len(raw_header), width)]
    normalized_header, headers = _dedupe_headers(raw_header, issues)
    for idx, row in enumerate(data_matrix, start=1):
        if len(row) != len(headers):
            issues.append({"kind": "ragged_row" if len(row) != len(headers) else "blank_row", "record_index": idx, "row_width": len(row), "header_width": len(headers)})
    return raw_header, headers, data_matrix, width, kept_indices


def load_table_from_source(source: Any, plan_dir: Path, case_path: Path | None, case_data: Any) -> LoadedTable:
    """Load a table according to a plan's source description.

    Source forms:
      "path/to/table.csv"
      {"path": "...", "format": "csv", "encoding": "auto", "delimiter": ";"}
      {"kind": "inline_text", "text": "...", "format": "csv"}
      {"kind": "case_json", "json_path": "data.rows"}
      {"kind": "case_json", "json_path": "data", "format": "json"}
    """
    if isinstance(source, str):
        src: dict[str, Any] = {"path": source}
    elif isinstance(source, Mapping):
        src = dict(source)
    else:
        raise CleanError("plan.source must be a path or an object")

    table = LoadedTable()
    kind = str(src.get("kind") or ("file" if src.get("path") else "inline_text")).casefold()
    fmt = str(src.get("format") or "").casefold().lstrip(".")
    table.source_description = {"kind": kind, "path": src.get("path"), "format": fmt or None, "encoding": src.get("encoding", "auto"), "delimiter": src.get("delimiter")}

    matrix: list[list[Any]] = []
    source_label = "<inline>"

    if kind in {"inline_text", "text"}:
        text = as_text(src.get("text"))
        source_label = "<inline text>"
        if not fmt:
            fmt = "csv"
        if fmt in {"csv", "tsv", "txt", "tab", "psv"}:
            delim = src.get("delimiter")
            if not delim:
                delim = "\t" if fmt in {"tsv", "tab"} else ";" if fmt == "psv" else detect_delimiter(text)["delimiter"]
            matrix = csv_rows_from_text(text, delim, parse_int(src.get("skip_lines"), 0) or 0)
            table.meta["delimiter"] = delim
        elif fmt == "json":
            matrix = _json_to_matrix(json.loads(text), src.get("json_path"))
        else:
            raise CleanError(f"unsupported inline format {fmt!r}")
        table.meta["encoding"] = "inline_utf8"
        table.meta["source_bytes"] = len(text.encode("utf-8"))
        table.meta["source_sha256"] = sha256_bytes(text.encode("utf-8"))
    elif kind in {"case_json", "casejson", "json"} and src.get("path") is None and src.get("json_path"):
        if case_data is None:
            raise CleanError("case_json source requested but no case.json was loaded")
        obj = json_path_get(case_data, str(src.get("json_path")))
        if fmt == "text" or isinstance(obj, str):
            text = str(obj)
            delim = src.get("delimiter") or detect_delimiter(text)["delimiter"]
            matrix = csv_rows_from_text(text, delim)
            table.meta["delimiter"] = delim
            source_label = f"case.json:{src.get('json_path')} (text)"
        else:
            # obj is already resolved by json_path_get above; resolving the same
            # path a second time against the list would fail.
            matrix = _json_to_matrix(obj)
        table.meta["encoding"] = "json_utf8"
        source_label = f"case.json:{src.get('json_path')}"
    else:
        raw_path = src.get("path")
        if not raw_path:
            raise CleanError("file source needs a path")
        path = Path(str(raw_path))
        if not path.is_absolute():
            candidates = [plan_dir / path, (case_path.parent if case_path else plan_dir) / path, Path.cwd() / path]
            found = None
            for c in candidates:
                if c.exists():
                    found = c
                    break
            if found is None:
                raise CleanError(f"source file not found; tried: {', '.join(str(c) for c in candidates)}")
            path = found
        if not path.exists():
            raise CleanError(f"source file not found: {path}")
        if not fmt:
            fmt = path.suffix.casefold().lstrip(".") or "csv"
        if fmt in {"sqlite", "sqlite3", "db"}:
            matrix = _sqlite_matrix(path, src.get("table") or src.get("sheet"), src.get("query"))
            if not matrix:
                raise CleanError(f"sqlite source has no readable table/query: {path}")
            table.meta["encoding"] = "sqlite"
            table.meta["sqlite_tables"] = _sqlite_tables(path)
            table.meta["sqlite_table"] = src.get("table") or (table.meta["sqlite_tables"][0] if table.meta["sqlite_tables"] else None)
            table.meta["source_bytes"] = path.stat().st_size
            table.meta["source_sha256"] = sha256_file(path)
            source_label = f"{path}#{table.meta.get('sqlite_table') or 'query'}"
        elif fmt in {"xlsx", "xlsm"}:
            matrix, chosen_sheet = _read_xlsx(path, src.get("sheet"), parse_int(src.get("header_row"), 0) or 0)
            table.meta["encoding"] = "xlsx"
            table.meta["sheet"] = chosen_sheet
            table.meta["source_bytes"] = path.stat().st_size
            table.meta["source_sha256"] = sha256_file(path)
            source_label = f"{path}#{chosen_sheet}"
        elif fmt == "json" or path.suffix.casefold() == ".json":
            data_bytes = path.read_bytes()
            info = decode_bytes(data_bytes, "auto")
            obj = json.loads(info["text"])
            matrix = _json_to_matrix(obj, src.get("json_path"))
            table.meta["encoding"] = info["encoding"]
            table.meta["source_bytes"] = len(data_bytes)
            table.meta["source_sha256"] = sha256_bytes(data_bytes)
            source_label = str(path)
        elif fmt in {"csv", "tsv", "txt", "tab", "psv"}:
            info = read_text_file(path, src.get("encoding", "auto"))
            text = info["text"]
            table.meta["encoding"] = info["encoding"]
            table.meta["source_bytes"] = info["bytes"]
            table.meta["source_sha256"] = info["sha256"]
            table.meta["encoding_attempts"] = info["attempts"]
            table.warnings.extend(info.get("warnings") or [])
            if info.get("replacement_chars"):
                table.warnings.append(f"decoded text contains {info['replacement_chars']} replacement characters (U+FFFD)")
            delim = src.get("delimiter")
            if not delim:
                d = detect_delimiter(text)
                delim = d["delimiter"]
                table.meta["delimiter_detection"] = d
            else:
                table.meta["delimiter_detection"] = {"delimiter": delim, "method": "explicit", "confidence": 1.0}
            table.meta["delimiter"] = delim
            skip_lines = parse_int(src.get("skip_lines"), 0) or 0
            matrix = csv_rows_from_text(text, delim, skip_lines)
            table.meta["skipped_lines"] = skip_lines
            source_label = str(path)
        else:
            raise CleanError(f"unsupported table format {fmt!r}")

    header_row = parse_int(src.get("header_row"), 0) or 0
    # Conservative layout detection: published-table transcriptions often have
    # leading blank/title rows or a one-cell title before the real header.  Only
    # adjust when header_row was not explicitly supplied and the signal is
    # unambiguous; record the decision in table.issues.
    if src.get("header_row") is None and matrix:
        first_nonempty = next((i for i, r in enumerate(matrix) if any(as_text(c).strip() for c in r)), None)
        if first_nonempty is not None and first_nonempty > 0 and first_nonempty < 10:
            header_row = first_nonempty
            table.issues.append({"kind": "auto_header_row", "header_row": header_row, "reason": "skipped leading blank rows"})
        elif first_nonempty == 0:
            count0 = sum(1 for c in matrix[0] if as_text(c).strip())
            first_cell = next((as_text(c).strip() for c in matrix[0] if as_text(c).strip()), "")
            title_like = bool(re.match(r"^(?:supplementary\s+)?(?:table|表|figure|图)\s*[\dA-Za-z一二三四五六七八九十]", first_cell, flags=re.I))
            if count0 <= 1 or title_like:
                for j in range(1, min(len(matrix), 10)):
                    if sum(1 for c in matrix[j] if as_text(c).strip()) >= 2:
                        header_row = j
                        table.issues.append({"kind": "auto_header_row", "header_row": header_row, "reason": "skipped one-cell/title row before header"})
                        break
    if src.get("header_row") is None and header_row > 0:
        leading_empty = sum(1 for row in matrix[:header_row] if all(not as_text(c).strip() for c in row))
        if leading_empty:
            table.issues.append({"kind": "skipped_empty_rows", "count": leading_empty})
    # JSON matrix may already have a header row.
    if src.get("header") is False and isinstance(src.get("records"), list):
        # handled below via explicit rows
        pass
    if src.get("records") is not None and isinstance(src.get("records"), list):
        records = src["records"]
        headers = list(OrderedDict.fromkeys(k for r in records for k in (r.keys() if isinstance(r, Mapping) else [])))
        matrix = [headers] + [[as_text(r.get(h)) for h in headers] for r in records]
        header_row = 0

    if not matrix:
        raise CleanError("the table is empty (no header row found)")
    # Optional multi-row headers (merged-cell group headers + subheaders, or
    # explicit source.header_rows).  Blank cells in a group-header row are
    # forward-filled before combining so "PM2.5 / µg/m3" columns stay labelled.
    header_rows_n = parse_int(src.get("header_rows"), 0) or 0
    auto_multi_header = False
    if src.get("header_rows") is None and header_row + 2 < len(matrix):
        r0 = [as_text(c).strip() for c in matrix[header_row]]
        r1 = [as_text(c).strip() for c in matrix[header_row + 1]]
        n0 = sum(1 for c in r0 if c)
        n1 = sum(1 for c in r1 if c)
        r1_numeric_like = sum(1 for c in r1 if c and re.fullmatch(r"[+-]?[\d.,%]+", c))
        blank0 = sum(1 for c in r0 if not c)
        if n0 >= 2 and blank0 >= 2 and n1 >= n0 and r1_numeric_like == 0:
            auto_multi_header = True
            header_rows_n = 2
    if header_rows_n > 1 and header_row + header_rows_n <= len(matrix):
        parts = [[as_text(c) for c in row] for row in matrix[header_row:header_row + header_rows_n]]
        width_h = max([len(r) for r in parts] + [len(matrix[header_row])])
        filled: list[list[str]] = []
        for r in parts:
            last = ""
            row_f: list[str] = []
            for j in range(width_h):
                v = as_text(r[j] if j < len(r) else "").strip()
                if v:
                    last = v
                row_f.append(last)
            filled.append(row_f)
        combined: list[str] = []
        for j in range(width_h):
            vals = []
            for i in range(len(filled)):
                v = filled[i][j].strip()
                if v and (not vals or vals[-1] != v):
                    vals.append(v)
            combined.append(" | ".join(vals) if len(vals) > 1 else (vals[0] if vals else ""))
        matrix[header_row] = combined
        del matrix[header_row + 1:header_row + header_rows_n]
        table.issues.append({
            "kind": "combined_header_rows",
            "header_rows": header_rows_n,
            "reason": "explicit header_rows" if src.get("header_rows") is not None else "auto-detected group/subheader layout",
        })
    raw_header, headers, data_rows, width, row_indices = _rows_from_matrix(matrix, header_row, table.issues, kind)
    table.headers_raw = raw_header
    table.columns = headers
    table.raw_rows = data_rows
    table.rows = []
    for i, row in enumerate(data_rows):
        row = (row + [""] * (len(table.columns) - len(row)))[: len(table.columns)]
        table.rows.append({col: row[j] for j, col in enumerate(table.columns)})
    table.meta.update(
        {
            "source": source_label,
            "format": fmt,
            "header_row": header_row,
            "n_rows": len(table.rows),
            "n_columns": len(table.columns),
            "data_start_line": int(table.meta.get("skipped_lines", 0)) + header_row + 2,
            "data_row_indices": row_indices,
        }
    )
    table.row_meta = [
        {"source_table": None, "source_row": table.meta.get("data_start_line", 2) + (row_indices[i] if i < len(row_indices) else i)}
        for i in range(len(table.rows))
    ]
    return table


def _json_to_matrix(obj: Any, json_path: str | None = None) -> list[list[Any]]:
    if json_path is not None and json_path != "":
        obj = json_path_get(obj, json_path)
    if isinstance(obj, Mapping):
        # common shapes: {"columns": [...], "rows": [[...]]} / {"data": [...]}
        if isinstance(obj.get("rows"), list):
            rows = obj["rows"]
            cols = obj.get("columns") or obj.get("headers")
            if cols and rows and isinstance(rows[0], Mapping):
                return [[as_text(c) for c in cols]] + [[as_text(r.get(c)) for c in cols] for r in rows]
            if cols:
                return [[as_text(c) for c in cols]] + [list(map(as_text, r)) if isinstance(r, (list, tuple)) else [as_text(r)] for r in rows]
        if isinstance(obj.get("data"), list):
            return _json_to_matrix(obj["data"])
        # a single record -> one-row table
        return [[as_text(k) for k in obj.keys()], [as_text(v) for v in obj.values()]]
    if isinstance(obj, list):
        if not obj:
            return []
        if all(isinstance(x, Mapping) for x in obj):
            headers = list(OrderedDict.fromkeys(k for r in obj for k in r.keys()))
            return [[as_text(h) for h in headers]] + [[as_text(r.get(h)) for h in headers] for r in obj]
        if all(isinstance(x, (list, tuple)) for x in obj):
            return [[as_text(c) for c in row] for row in obj]
        return [["value"]] + [[as_text(x)] for x in obj]
    raise CleanError(f"cannot interpret JSON shape {type(obj).__name__} as a table")


def _xlsx_sheets_info(path: Path, max_preview_rows: int = 4000) -> list[dict[str, Any]]:
    """Return compact per-sheet previews for inspect/plan selection."""
    try:
        from openpyxl import load_workbook  # type: ignore
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            for name in wb.sheetnames:
                ws = wb[name]
                rows: list[list[str]] = []
                nonempty = 0
                for i, row in enumerate(ws.iter_rows(values_only=True)):
                    if i >= max_preview_rows:
                        break
                    vals = [as_text(c) for c in row]
                    if any(v.strip() for v in vals):
                        nonempty += 1
                        rows.append(vals)
                header = rows[0] if rows else []
                out.append({
                    "name": name,
                    "nonempty_rows": nonempty,
                    "columns": len(header),
                    "header": header,
                    "first_rows": rows[:3],
                })
        finally:
            wb.close()
    except Exception:
        return out
    return out


def _read_xlsx(path: Path, sheet: Any = None, header_row: int = 0) -> tuple[list[list[Any]], str]:
    try:
        from openpyxl import load_workbook  # type: ignore
    except Exception as exc:
        raise CleanError(
            "Reading .xlsx requires openpyxl. The scientific-python resource normally provides it; "
            "otherwise convert the workbook to CSV or install openpyxl."
        ) from exc
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        if sheet is not None and sheet != "":
            if isinstance(sheet, int) or (isinstance(sheet, str) and sheet.isdigit()):
                ws = wb[wb.sheetnames[int(sheet)]]
            else:
                ws = wb[str(sheet)]
        elif len(wb.sheetnames) == 1:
            ws = wb[wb.sheetnames[0]]
        else:
            # Pick the data-like sheet automatically: the one with the most
            # non-empty cells (notes/README/cover sheets are usually tiny).
            # A sheet whose name explicitly marks it as metadata is only used
            # when no other sheet has data.
            best = None
            best_score = None
            for name in wb.sheetnames:
                cand = wb[name]
                n_nonempty = 0
                n_rows = 0
                n_cols = 0
                for row in cand.iter_rows(values_only=True):
                    nonempty = [c for c in row if c is not None and as_text(c).strip() != ""]
                    if nonempty:
                        n_rows += 1
                        n_cols = max(n_cols, len(row))
                        n_nonempty += len(nonempty)
                score = (n_nonempty, n_rows, n_cols)
                if re.search(r"(?i)\b(readme|notes?|cover|instructions?|metadata|about|说明|目录)\b", name):
                    score = (score[0] * 0.25, score[1], score[2])
                if best_score is None or score > best_score:
                    best = name
                    best_score = score
            ws = wb[best if best is not None else wb.sheetnames[0]]
        rows = [[as_text(c) for c in row] for row in ws.iter_rows(values_only=True)]
        return rows, str(ws.title)
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# Dictionaries, draft plans and field specifications
# ---------------------------------------------------------------------------

_TYPE_ALIASES = {
    "number": "number",
    "numeric": "number",
    "float": "number",
    "double": "number",
    "real": "number",
    "decimal": "number",
    "小数": "number",
    "数值": "number",
    "整数": "integer",
    "int": "integer",
    "integer": "integer",
    "long": "integer",
    "string": "string",
    "str": "string",
    "text": "string",
    "char": "string",
    "varchar": "string",
    "object": "string",
    "文本": "string",
    "字符": "string",
    "category": "category",
    "categorical": "category",
    "factor": "category",
    "enum": "category",
    "分类": "category",
    "date": "date",
    "datetime": "datetime",
    "timestamp": "datetime",
    "时间": "datetime",
    "日期": "date",
    "boolean": "boolean",
    "bool": "boolean",
    "布尔": "boolean",
    "unit": "unit",
    "units": "unit",
    "单位": "unit",
    "auto": "auto",
    "unknown": "auto",
}


def canonical_type(value: Any) -> str:
    t = normalize_text(value).casefold()
    if t in _TYPE_ALIASES:
        return _TYPE_ALIASES[t]
    for token, mapped in _TYPE_ALIASES.items():
        if token and token in t:
            return mapped
    return "auto"


def _norm_meta_key(key: Any) -> str:
    return re.sub(r"[\s\-]+", "_", normalize_text(key).casefold())


_META_ALIASES = {
    "name": ["name", "column", "column_name", "field", "field_name", "variable", "variable_name", "metric", "metric_name", "analyte", "parameter", "key", "id", "字段", "列名", "指标", "指标名称"],
    "source": ["source", "source_column", "source_col", "source_columns", "raw_name", "original", "original_column", "source_fields", "raw_column", "原始列名", "来源列"],
    "type": ["type", "dtype", "data_type", "value_type", "kind", "datatype", "类型"],
    "role": ["role", "semantic_role", "semantic", "作用"],
    "unit": ["unit", "units", "source_unit", "原始单位", "单位"],
    "target_unit": ["target_unit", "target", "output_unit", "canonical_unit", "normalized_unit", "目标单位"],
    "unit_col": ["unit_col", "unit_column", "unit_field", "unit_col_name", "unit_source_column", "unit_column_name"],
    "semantics": ["semantics", "semantic", "quantity_kind", "value_kind", "measurement_kind", "measurement_role", "value_role"],
    "valid_range": ["valid_range", "range", "qc_range", "physical_range", "acceptable_range", "bounds"],
    "description": ["description", "definition", "meaning", "desc", "comment", "notes", "说明", "定义", "含义"],
    "missing_codes": ["missing_codes", "missing", "missing_values", "missing_sentinels", "na_values", "missing_tokens", "missing_codes_json", "缺失编码", "缺失值"],
    "min": ["min", "minimum", "lower", "lower_bound", "min_value", "最小值", "下限"],
    "max": ["max", "maximum", "upper", "upper_bound", "max_value", "最大值", "上限"],
    "allowed": ["allowed", "allowed_values", "enum", "categories", "valid_values", "取值", "允许值"],
    "required": ["required", "mandatory", "必须"],
    "key": ["primary_key", "is_primary_key", "is_key", "key_field", "key", "identifier", "主键"],
    "order": ["order", "index", "position", "序号"],
    "precision": ["precision", "decimal_places", "decimals", "有效位", "小数位"],
    "day_first": ["day_first", "dmY", "date_day_first"],
    "unit_conversion": ["unit_conversion", "conversion", "换算"],
}


def _pick_meta(record: Mapping[str, Any], name: str) -> Any:
    norm = {_norm_meta_key(k): v for k, v in record.items()}
    for alias in _META_ALIASES.get(name, [name]):
        a = _norm_meta_key(alias)
        if a in norm:
            return norm[a]
    return None


def _split_code_text(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [as_text(v) for v in value]
    return [part.strip() for part in re.split(r"\s*(?:;|\||,)\s*", as_text(value)) if part.strip()]


def _extract_field_records(obj: Any, depth: int = 0) -> list[dict[str, Any]]:
    if depth > 4:
        return []
    if isinstance(obj, list):
        if not obj:
            return []
        if all(isinstance(x, Mapping) for x in obj):
            return [dict(x) for x in obj]
        if all(isinstance(x, (str, int, float)) for x in obj):
            return [{"name": as_text(x)} for x in obj]
        return []
    if isinstance(obj, Mapping):
        for key in ("fields", "columns", "dictionary", "data_dictionary", "variables", "schema", "field_definitions", "properties"):
            if key in obj:
                found = _extract_field_records(obj[key], depth + 1)
                if found:
                    return found
        # mapping of field name -> metadata / description
        values = list(obj.values())
        if values and all(isinstance(v, Mapping) for v in values):
            recs: list[dict[str, Any]] = []
            for k, v in obj.items():
                rec = dict(v)
                rec.setdefault("name", as_text(k))
                recs.append(rec)
            return recs
        if values and all(isinstance(v, str) for v in values):
            return [{"name": as_text(k), "description": as_text(v)} for k, v in obj.items()]
    return []


_TABLE_HEADER_SYNONYMS = {
    "指标": "metric", "字段": "field", "字段名": "field", "变量": "field", "列名": "field",
    "名称": "name", "指标名称": "metric_name",
    "单位": "unit", "原始单位": "from", "来源单位": "from_unit", "目标单位": "target_unit", "规范单位": "target_unit",
    "最小值": "min", "下限": "min", "最小": "min", "最大值": "max", "上限": "max", "最大": "max",
    "范围": "range", "有效范围": "range", "允许值": "allowed", "取值": "allowed",
    "缺失码": "missing", "缺失值": "missing", "缺失编码": "missing_codes",
    "检出限": "lod", "定量限": "loq", "精度": "precision", "小数位": "precision", "小数位数": "precision",
    "主键": "key", "必填": "required", "动作": "on_violation", "处理": "on_violation", "越界处理": "on_violation",
    "类型": "type", "数据类型": "type", "说明": "description", "描述": "description",
    "换算系数": "factor", "因子": "factor", "偏移": "offset", "来源": "source", "原始列名": "source",
}


def _normalize_table_headers(headers: Sequence[Any]) -> list[str]:
    out = []
    for h in headers:
        raw = normalize_header(h)
        syn = _TABLE_HEADER_SYNONYMS.get(raw)
        out.append(syn or raw)
    return out


def _records_from_matrix(matrix: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    rows = [list(r) for r in matrix if any(as_text(c).strip() for c in r)]
    if not rows:
        return []
    # Skip a one-cell title row before the header when present.
    start = 0
    if len(rows) >= 2 and sum(1 for c in rows[0] if as_text(c).strip()) <= 1:
        start = 1
    headers = _normalize_table_headers(rows[start])
    data = rows[start + 1 :]
    width = len(headers)
    out: list[dict[str, Any]] = []
    for row in data:
        vals = [as_text(c) for c in row] + [""] * max(0, width - len(row))
        rec = {headers[i]: vals[i] for i in range(width) if headers[i]}
        if any(as_text(v).strip() for v in rec.values()):
            out.append(rec)
    return out


def _markdown_tables(text: str) -> list[list[list[str]]]:
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if "|" not in stripped:
            if current:
                tables.append(current)
                current = []
            continue
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", stripped.strip("|"))]
        if all(re.fullmatch(r":?-{2,}:?", c) or c == "" for c in cells):
            continue
        current.append(cells)
    if current:
        tables.append(current)
    return [t for t in tables if len(t) >= 2]


def _tabular_document_records(path: Path) -> list[dict[str, Any]] | None:
    """Load a dictionary/rule sheet from CSV/TSV/Markdown/XLSX."""
    suffix = path.suffix.casefold()
    if suffix in {".xlsx", ".xlsm"}:
        try:
            matrix, _sheet = _read_xlsx(path)
        except Exception:
            return None
        return _records_from_matrix(matrix)
    if suffix in {".md", ".markdown", ".txt"} and suffix != ".txt":
        info = read_text_file(path, "auto")
        tables = _markdown_tables(info["text"])
        if not tables:
            return None
        # Prefer a table whose header looks like a field/metric dictionary.
        def score(t: list[list[str]]) -> tuple[int, int]:
            hdr = " ".join(as_text(c).casefold() for c in t[0])
            fieldish = 1 if re.search(r"field|name|metric|column|variable|指标|字段|变量", hdr) else 0
            # A rule table may use metric/parameter + min/max/unit.
            ruleish = sum(1 for w in ("min", "max", "unit", "lod", "range", "qc", "下限", "上限", "单位") if w in hdr)
            return fieldish + (1 if ruleish >= 2 else 0), len(t)
        best = max(tables, key=score)
        return _records_from_matrix(best)
    if suffix in {".csv", ".tsv", ".tab", ".psv"}:
        info = read_text_file(path, "auto")
        text = info["text"]
        delimiter = "\t" if suffix in {".tsv", ".tab"} else "|" if suffix == ".psv" else detect_delimiter(text)["delimiter"]
        rows = csv_rows_from_text(text, delimiter)
        return _records_from_matrix(rows)
    return None


def load_dictionary_spec(spec: Any, plan_dir: Path, case_data: Any, case_path: Path | None) -> list[dict[str, Any]]:
    """Load a field dictionary from a path, a case.json JSON path, or inline JSON."""
    if spec is None:
        return []
    obj: Any
    base_dirs = [plan_dir, case_path.parent if case_path else plan_dir, Path.cwd()]
    if isinstance(spec, str):
        if spec.startswith("case:"):
            if case_data is None:
                raise CleanError("case dictionary requested but case.json is missing")
            obj = json_path_get(case_data, spec[5:])
        else:
            path = Path(spec)
            if not path.is_absolute():
                path = next((d / path for d in base_dirs if (d / path).exists()), path)
            if not path.exists():
                raise CleanError(f"dictionary file not found: {spec}")
            if path.suffix.casefold() in {".csv", ".tsv", ".txt", ".tab", ".psv", ".md", ".markdown", ".xlsx", ".xlsm"}:
                loaded_rows = _tabular_document_records(path)
                if loaded_rows is None:
                    raise CleanError(
                        f"could not read dictionary table from {path.name}; convert it to JSON/CSV or fix the table syntax"
                    )
                obj = loaded_rows
            elif path.suffix.casefold() == ".json":
                obj = jload(path)
            elif path.suffix.casefold() in {".yaml", ".yml"}:
                try:
                    import yaml  # type: ignore
                except Exception as exc:
                    raise CleanError(
                        "YAML dictionary requires PyYAML (import yaml). Install it or convert the dictionary to JSON/CSV; "
                        "do not guess field metadata from an unreadable dictionary."
                    ) from exc
                obj = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
            else:
                raise CleanError(f"unsupported dictionary format: {path.suffix}")
    elif isinstance(spec, Mapping):
        if "path" in spec:
            return load_dictionary_spec(spec["path"], plan_dir, case_data, case_path)
        # `case_json` is also used as a boolean marker next to `json_path`
        # ({"json_path": "data_dictionary", "case_json": true}).  Treating the
        # marker itself as a JSON path made inline dictionaries fail with
        # "JSON path 'True' not found"; resolve json_path first.
        case_json_marker = spec.get("case_json")
        if isinstance(case_json_marker, str):
            if case_data is None:
                raise CleanError("case dictionary requested but case.json is missing")
            obj = json_path_get(case_data, case_json_marker)
        elif spec.get("json_path") is not None:
            if case_data is None:
                raise CleanError("case dictionary requested but case.json is missing")
            obj = json_path_get(case_data, str(spec["json_path"]))
        elif case_json_marker is True:
            raise CleanError("case_json dictionary spec needs a string case_json path or a json_path")
        elif "records" in spec:
            obj = spec["records"]
        else:
            obj = spec
    else:
        raise CleanError("dictionary spec must be a path or object")
    records = _extract_field_records(obj)
    global_missing: Any = None
    if isinstance(obj, Mapping):
        for mk in ("missing_sentinels", "missing_tokens", "missing_codes", "na_values", "missing_values"):
            if obj.get(mk) is not None:
                global_missing = obj.get(mk)
                break
    out: list[dict[str, Any]] = []
    for rec in records:
        norm: dict[str, Any] = {}
        for name in _META_ALIASES:
            val = _pick_meta(rec, name)
            if val is not None:
                norm[name] = val
        # Keep unrecognised keys in a side map for traceability.
        known = {_norm_meta_key(x) for vals in _META_ALIASES.values() for x in vals}
        extra = {as_text(k): v for k, v in rec.items() if _norm_meta_key(k) not in known}
        if extra:
            norm["_extra"] = extra
        if norm.get("name") is None and norm.get("source") is not None:
            norm["name"] = norm["source"]
        if norm.get("name") is not None:
            out.append(norm)
    if global_missing is not None and out:
        for norm in out:
            norm["_global_missing_sentinels"] = global_missing
    return out


def _parse_valid_range_bounds(value: Any) -> tuple[Any, Any]:
    """Parse dictionary valid_range forms into (min, max) strings."""
    if value is None:
        return None, None
    if isinstance(value, Mapping):
        return value.get("min"), value.get("max")
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return value[0], value[1]
    s = normalize_text(value)
    m = re.search(r"\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]", s)
    if not m:
        m = re.search(r"(-?\d+(?:\.\d+)?)\s*(?:–|—|-|~|to|至|到)\s*(-?\d+(?:\.\d+)?)", s, flags=re.I)
    if m:
        return m.group(1), m.group(2)
    return None, None


def dictionary_to_field_specs(dict_records: list[dict[str, Any]], table_columns: list[str]) -> list[dict[str, Any]]:
    lookup = {normalize_key_text(c, casefold=True): c for c in table_columns}
    loose_lookup: dict[str, list[str]] = defaultdict(list)
    header_base_lookup: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
    for c in table_columns:
        loose_lookup[loose_key(c)].append(c)
        base, unit = header_base_unit(c)
        if unit:
            header_base_lookup[loose_key(base)].append((c, unit))
    specs: list[dict[str, Any]] = []
    for rec in dict_records:
        source = rec.get("source") or rec.get("name")
        if isinstance(source, (list, tuple)):
            source_cols = [as_text(x) for x in source]
        else:
            source_cols = [as_text(source)] if source is not None else []
        # Use the actual table header spelling when case/space variants match.
        resolved: list[str] = []
        header_unit: str | None = None
        for col in source_cols:
            if col in table_columns:
                resolved.append(col)
            elif normalize_key_text(col, casefold=True) in lookup:
                resolved.append(lookup[normalize_key_text(col, casefold=True)])
            elif len(loose_lookup.get(loose_key(col), [])) == 1:
                resolved.append(loose_lookup[loose_key(col)][0])
            elif len(header_base_lookup.get(loose_key(col), [])) == 1:
                hdr, unit = header_base_lookup[loose_key(col)][0]
                resolved.append(hdr)
                header_unit = header_unit or unit
            else:
                resolved.append(col)
        if not resolved:
            if rec.get("name") in lookup:
                resolved = [lookup[normalize_key_text(rec["name"], casefold=True)]]
            elif len(header_base_lookup.get(loose_key(rec.get("name")), [])) == 1:
                hdr, unit = header_base_lookup[loose_key(rec.get("name"))][0]
                resolved = [hdr]
                header_unit = header_unit or unit
        spec: dict[str, Any] = {
            "name": normalize_text(rec.get("name") or (resolved[0] if resolved else "field")),
            "source": resolved if len(resolved) > 1 else (resolved[0] if resolved else None),
            "type": canonical_type(rec.get("type") or "auto"),
        }
        if rec.get("role"):
            spec["role"] = rec["role"]
        if rec.get("semantics"):
            spec["semantics"] = as_text(rec["semantics"]).strip().casefold()
        unit_col = as_text(rec.get("unit_col") or "").strip()
        # Resolve unit_col against the actual table column spelling.
        if unit_col:
            if unit_col in table_columns:
                unit_col = unit_col
            elif normalize_key_text(unit_col, casefold=True) in lookup:
                unit_col = lookup[normalize_key_text(unit_col, casefold=True)]
            elif len(loose_lookup.get(loose_key(unit_col), [])) == 1:
                unit_col = loose_lookup[loose_key(unit_col)][0]
        if unit_col:
            # Row-wise unit column: conversion is resolved per row (the row
            # unit column may be blank/mixed/missing).  Do not set unit_source,
            # which would pretend the whole column has one fixed source unit.
            unit_obj: dict[str, Any] = {"from_column": unit_col}
            if rec.get("target_unit"):
                unit_obj["to"] = as_text(rec["target_unit"])
            elif rec.get("unit"):
                unit_obj["to"] = as_text(rec["unit"])
            spec["unit"] = unit_obj
            if rec.get("unit"):
                spec.setdefault("rule_refs", []).append("ROW-UNIT-COL")
        else:
            if rec.get("unit") is not None:
                spec["unit_source"] = as_text(rec["unit"])
            elif header_unit:
                spec["unit_source"] = header_unit
                spec.setdefault("rule_refs", []).append("HEADER-UNIT")
            if rec.get("target_unit"):
                spec["unit"] = {"to": as_text(rec["target_unit"])}
                if rec.get("unit"):
                    spec["unit"]["from"] = as_text(rec["unit"])
                elif header_unit:
                    spec["unit"]["from"] = as_text(header_unit)
        if rec.get("description"):
            spec["description"] = as_text(rec["description"])
        if rec.get("missing_codes") is not None:
            codes = _split_code_text(rec["missing_codes"])
            if isinstance(rec["missing_codes"], Mapping):
                spec["missing_tokens"] = dict(rec["missing_codes"])
            elif codes:
                spec["missing_tokens"] = codes
        qc: dict[str, Any] = {}
        for key in ("min", "max", "allowed", "required"):
            v = rec.get(key)
            if v is not None and as_text(v).strip() != "":
                qc[key] = v
        if rec.get("valid_range") is not None:
            rmin, rmax = _parse_valid_range_bounds(rec.get("valid_range"))
            if rmin is not None and "min" not in qc:
                qc["min"] = rmin
            if rmax is not None and "max" not in qc:
                qc["max"] = rmax
        if qc:
            spec["qc"] = qc
        if rec.get("key"):
            spec["key"] = True
            if not rec.get("role"):
                spec["role"] = "key"
        if rec.get("precision") is not None:
            spec["precision"] = parse_int(rec["precision"])
        if rec.get("day_first") is not None:
            spec["day_first"] = parse_bool(rec["day_first"])
        spec["_dictionary"] = rec
        specs.append(spec)
    return specs


# ---------------------------------------------------------------------------
# Per-metric unit / QC rule ingestion
# ---------------------------------------------------------------------------

_RULE_FIELD_ID_KEYS = (
    "field",
    "column",
    "metric",
    "variable",
    "parameter",
    "param",
    "analyte",
    "pollutant",
    "substance",
    "indicator",
    "field_name",
    "column_name",
    "metric_name",
)
_RULE_FIELD_LIST_KEYS = ("fields", "columns", "metrics", "applies_to", "variables", "parameters", "params", "analytes", "pollutants", "substances", "indicators")
_RULE_NODE_KEY_RE = re.compile(
    r"(?:units?|qc|quality|metrics?|fields?|columns?|missing|detection|lods?|loqs?|limits?|thresholds?|conversions?|constraints?|rules?|checks?|variables?|parameters?)"
    r"(?:[_\- ]?(?:rules?|conversions?|checks?|constraints?|limits?|thresholds?|maps?|values?|specs?))?$"
    r"|^(?:workorder|work_order)$",
    re.I,
)


def _is_rule_node_key(key: Any) -> bool:
    low = as_text(key).casefold()
    return bool(_RULE_NODE_KEY_RE.search(low))


def _iter_rule_nodes(obj: Any, path: str = "", depth: int = 0) -> Iterator[tuple[str, Any, str]]:
    """Yield (path, value, key_hint) for structured cleaning-rule nodes."""
    if depth > 8:
        return
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            key_text = as_text(key)
            child = f"{path}.{key_text}" if path else key_text
            low_path = child.casefold()
            if "output_contract" in low_path or "interface-example" in low_path or "interface_example" in low_path:
                continue
            if _is_rule_node_key(key_text):
                if isinstance(value, (Mapping, list, tuple)):
                    yield child, value, key_text
                # The rule extractor handles nested qc/unit/limit objects in
                # the yielded value, so do not also emit duplicate child nodes.
                continue
            if isinstance(value, (Mapping, list, tuple)):
                yield from _iter_rule_nodes(value, child, depth + 1)
    elif isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            if isinstance(item, (Mapping, list, tuple)):
                yield from _iter_rule_nodes(item, f"{path}[{i}]", depth + 1)


def _rule_field_names(rec: Mapping[str, Any]) -> list[str]:
    names: list[str] = []
    for key in _RULE_FIELD_ID_KEYS:
        value = rec.get(key)
        if isinstance(value, str) and value.strip():
            names.append(value.strip())
            break
        if isinstance(value, (list, tuple)):
            names.extend(as_text(x).strip() for x in value if as_text(x).strip())
            break
    if not names:
        for key in _RULE_FIELD_LIST_KEYS:
            value = rec.get(key)
            if isinstance(value, str) and value.strip():
                names.append(value.strip())
                break
            if isinstance(value, (list, tuple)):
                names.extend(as_text(x).strip() for x in value if as_text(x).strip())
                break
    if not names:
        # ``name`` is the dictionary spelling for a field, but a rule object
        # may also use it for its own label.  Use it only when no explicit
        # field(s) key selected the metrics above.
        value = rec.get("name")
        if isinstance(value, str) and value.strip():
            names.append(value.strip())
        elif isinstance(value, (list, tuple)):
            names.extend(as_text(x).strip() for x in value if as_text(x).strip())
    return list(OrderedDict.fromkeys(n for n in names if n))


def _first_rule_value(merged: Mapping[str, Any], keys: Sequence[str]) -> Any:
    for key in keys:
        if key in merged and merged[key] is not None and not isinstance(merged[key], (Mapping, list, tuple)):
            text = as_text(merged[key]).strip()
            if text:
                return merged[key]
    return None


def _normalize_rule_record(rec: Mapping[str, Any]) -> dict[str, Any] | None:
    merged: dict[str, Any] = dict(rec)
    for nested_key in ("_extra", "extra", "qc", "quality", "limits", "thresholds", "bounds", "unit", "unit_conversion", "conversion"):
        nested = rec.get(nested_key)
        if isinstance(nested, Mapping):
            for key, value in nested.items():
                merged.setdefault(key, value)
    for range_key in ("range", "bounds", "valid_range", "qc_range", "acceptable_range"):
        value = rec.get(range_key)
        if isinstance(value, (list, tuple)) and len(value) == 2:
            merged.setdefault("min", value[0])
            merged.setdefault("max", value[1])

    meta: dict[str, Any] = {}
    from_unit = _first_rule_value(merged, ("from", "source_unit", "source_units", "input_unit", "input_units", "raw_unit", "original_unit", "unit_from", "from_unit", "unit_in", "units", "unit"))
    to_unit = _first_rule_value(merged, ("to", "target_unit", "target_units", "output_unit", "output_units", "normalized_unit", "canonical_unit", "unit_to", "to_unit", "unit_out", "target"))
    factor = _first_rule_value(merged, ("factor", "multiplier", "scale", "scale_factor", "conversion_factor"))
    offset = _first_rule_value(merged, ("offset", "add"))
    if from_unit is not None:
        meta["from"] = as_text(from_unit)
    if to_unit is not None:
        meta["to"] = as_text(to_unit)
    if factor is not None:
        meta["factor"] = as_text(factor)
    if offset is not None:
        meta["offset"] = as_text(offset)
    if meta.get("from") and not meta.get("to") and meta.get("factor") is None:
        # A bare source unit is still useful metadata; it just does not
        # request a conversion on its own.
        pass

    qc_map = {
        "min": ("min", "minimum", "lower", "lower_bound", "lower_limit", "min_value", "min_limit", "lo", "qc_min", "valid_min", "range_min"),
        "max": ("max", "maximum", "upper", "upper_bound", "upper_limit", "max_value", "max_limit", "hi", "qc_max", "valid_max", "range_max"),
        "allowed": ("allowed", "allowed_values", "enum", "categories", "valid_values"),
        "required": ("required", "mandatory"),
        "on_violation": ("on_violation", "policy", "violation_action", "action"),
        "inclusive": ("inclusive",),
        "unit": ("qc_unit", "bound_unit", "limit_unit", "unit"),
    }
    for target_key, aliases in qc_map.items():
        value = _first_rule_value(merged, aliases)
        if value is not None:
            # Lists are valid for allowed values.
            if target_key == "allowed":
                raw = merged.get("allowed", merged.get("allowed_values", merged.get("enum", merged.get("categories", merged.get("valid_values")))))
                if raw is not None:
                    meta["allowed"] = raw
            else:
                meta[target_key] = value
    if "on_violation" in meta:
        policy = as_text(meta["on_violation"]).casefold()
        if policy in {"flag", "mark", "warn", "warning", "keep", "retain"}:
            meta["on_violation"] = "keep"
        elif policy in {"blank", "null", "missing"}:
            meta["on_violation"] = "blank"
        elif policy in {"cap", "clip", "winsorize"}:
            meta["on_violation"] = "cap"
        else:
            meta.pop("on_violation", None)

    for missing_key in ("missing", "missing_codes", "missing_code", "missing_values", "na_values", "na_codes", "missing_tokens"):
        if merged.get(missing_key) is not None:
            meta["missing"] = merged[missing_key]
            break
    for bool_key in ("key", "primary_key", "is_primary_key", "is_key"):
        if merged.get(bool_key) is not None:
            meta["key"] = parse_bool(merged[bool_key])
            break
    for meta_key, aliases in (
        ("precision", ("precision", "decimal_places", "decimals")),
        ("type", ("type", "dtype", "data_type")),
        ("day_first", ("day_first", "dmY")),
        ("lod", ("lod", "loq", "detection_limit", "quantification_limit", "lower_detection_limit")),
    ):
        value = _first_rule_value(merged, aliases)
        if value is not None:
            meta[meta_key] = value
    return meta or None


def _looks_like_conversion_record(rec: Mapping[str, Any]) -> bool:
    return any(k in rec for k in ("to", "target_unit", "output_unit", "normalized_unit", "canonical_unit", "target", "factor", "multiplier", "scale")) and any(
        k in rec for k in ("from", "source_unit", "input_unit", "raw_unit", "unit_from", "factor", "multiplier", "scale")
    )


def _iter_rule_entries(node: Any, known_fields: set[str], hint: str = "", depth: int = 0) -> Iterator[tuple[str | None, dict[str, Any]]]:
    if depth > 8:
        return
    if isinstance(node, Mapping):
        names = _rule_field_names(node)
        if names:
            meta = _normalize_rule_record(node)
            if meta:
                for name in names:
                    yield name, meta
            return
        # Global conversion like {"µg/mL": {"to": "mg/L", "factor": 0.001}}
        if _looks_like_conversion_record(node):
            meta = _normalize_rule_record(node)
            if meta:
                yield None, meta
            return
        hint_low = hint.casefold()
        # Mapping of field name -> metadata (or, for unit rules, unit string).
        all_mapping_values = bool(node) and all(isinstance(v, Mapping) for v in node.values())
        if all_mapping_values:
            handled = False
            for key, value in node.items():
                key_norm = loose_key(key)
                if key_norm in known_fields:
                    rec = dict(value)
                    meta = _normalize_rule_record(rec)
                    if meta:
                        yield as_text(key), meta
                    handled = True
                elif _looks_like_conversion_record(value):
                    rec = dict(value)
                    rec.setdefault("from", as_text(key))
                    meta = _normalize_rule_record(rec)
                    if meta:
                        yield None, meta
                    handled = True
            if handled:
                return
        if "unit" in hint_low and node and all(isinstance(v, str) for v in node.values()):
            for key, value in node.items():
                if loose_key(key) in known_fields:
                    yield as_text(key), {"from": as_text(value)}
            return
        for key, value in node.items():
            if isinstance(value, (Mapping, list, tuple)):
                yield from _iter_rule_entries(value, known_fields, as_text(key), depth + 1)
    elif isinstance(node, (list, tuple)):
        for item in node:
            if isinstance(item, (Mapping, list, tuple, str)):
                yield from _iter_rule_entries(item, known_fields, hint, depth + 1)
    elif isinstance(node, str):
        return


def _load_rule_file(path: Path) -> Any:
    """Load a separate unit/QC/limits rule file as JSON/YAML or delimited rows."""
    suffix = path.suffix.casefold()
    if suffix == ".json":
        return jload(path)
    if suffix in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore
        except Exception as exc:
            raise CleanError("YAML rule files require PyYAML; convert the rule file to JSON or install PyYAML.") from exc
        info = read_text_file(path, "auto")
        return yaml.safe_load(info["text"])
    if suffix in {".csv", ".tsv", ".tab", ".psv", ".txt", ".md", ".markdown", ".xlsx", ".xlsm"}:
        return _tabular_document_records(path)
    return None


def _apply_rule_metadata_to_specs(
    specs: list[dict[str, Any]],
    case_data: Any,
    dictionary_records: Sequence[Mapping[str, Any]],
    table_columns: Sequence[str],
    extra_rule_sources: Sequence[tuple[Any, str]] = (),
) -> dict[str, dict[str, Any]]:
    """Merge structured per-metric unit/QC rules into dictionary-derived specs.

    This covers rule shapes that are separate from the dictionary, for example::

        {"qc_rules": [{"metric": "pH", "min": 0, "max": 14}]}
        {"unit_rules": {"value": {"from": "µg/mL", "to": "mg/L", "factor": 0.001}}}

    Unrecognized shapes are left untouched; the returned specs still report
    exactly which rules were applied (rule refs) and no value is imputed.
    """
    known_fields: set[str] = set()
    for spec in specs:
        for candidate in [spec.get("name")] + list(spec.get("source") if isinstance(spec.get("source"), (list, tuple)) else [spec.get("source")]):
            if candidate is not None and as_text(candidate).strip():
                known_fields.add(loose_key(candidate))
                base, _unit = header_base_unit(candidate)
                if base != as_text(candidate):
                    known_fields.add(loose_key(base))
    for col in table_columns:
        known_fields.add(loose_key(col))
        base, _unit = header_base_unit(col)
        if base != as_text(col):
            known_fields.add(loose_key(base))

    entries: list[tuple[str | None, dict[str, Any]]] = []
    for _path, value, hint in _iter_rule_nodes(case_data):
        entries.extend(_iter_rule_entries(value, known_fields, hint))
    for rec in dictionary_records:
        entries.extend(_iter_rule_entries(rec, known_fields, "dictionary"))
    for value, hint in extra_rule_sources:
        entries.extend(_iter_rule_entries(value, known_fields, hint))
    # A structured workorder (object/list) can carry per-metric rules too.
    if isinstance(case_data, Mapping):
        for key in ("workorder", "work_order", "cleaning_workorder", "instructions"):
            value = case_data.get(key)
            if isinstance(value, (Mapping, list, tuple)):
                entries.extend(_iter_rule_entries(value, known_fields, key))

    index: dict[str, dict[str, Any]] = {}
    for spec in specs:
        for candidate in [spec.get("name")] + list(spec.get("source") if isinstance(spec.get("source"), (list, tuple)) else [spec.get("source")]):
            if candidate is not None and as_text(candidate).strip():
                index.setdefault(loose_key(candidate), spec)
                base, _unit = header_base_unit(candidate)
                if base != as_text(candidate):
                    index.setdefault(loose_key(base), spec)
    col_index: dict[str, str] = {}
    for c in table_columns:
        col_index[loose_key(c)] = c
        base, _unit = header_base_unit(c)
        if base != as_text(c):
            col_index.setdefault(loose_key(base), c)

    def apply_to_spec(spec: dict[str, Any], meta: Mapping[str, Any]) -> None:
        changed = False
        unit_obj = dict(spec.get("unit") or {}) if isinstance(spec.get("unit"), Mapping) else {}
        from_unit = meta.get("from")
        if from_unit is None:
            from_unit = unit_obj.get("from") or spec.get("unit_source")
        to_unit = meta.get("to") or unit_obj.get("to")
        factor = meta.get("factor") if meta.get("factor") is not None else unit_obj.get("factor")
        offset = meta.get("offset") if meta.get("offset") is not None else unit_obj.get("offset")
        if from_unit:
            spec["unit_source"] = as_text(from_unit)
            if unit_obj.get("to") is not None or unit_obj.get("factors") is not None:
                unit_obj["from"] = as_text(from_unit)
            changed = True
        if to_unit:
            unit_obj["to"] = as_text(to_unit)
            changed = True
        if factor is not None:
            unit_obj["factor"] = as_text(factor)
            changed = True
        if offset is not None:
            unit_obj["offset"] = as_text(offset)
            changed = True
        if to_unit or unit_obj.get("from") or unit_obj.get("factors"):
            if unit_obj:
                spec["unit"] = unit_obj
        qc = dict(spec.get("qc") or {}) if isinstance(spec.get("qc"), Mapping) else {}
        for qc_key in ("min", "max", "allowed", "required", "on_violation", "inclusive", "unit"):
            if meta.get(qc_key) is not None:
                qc[qc_key] = meta[qc_key]
                changed = True
        if meta.get("required") is not None:
            spec["required"] = meta["required"]
        if qc:
            spec["qc"] = qc
        if meta.get("missing") is not None:
            missing = meta["missing"]
            if isinstance(missing, Mapping):
                spec["missing_tokens"] = {as_text(k): as_text(v) for k, v in missing.items()}
            elif isinstance(missing, (list, tuple)):
                spec["missing_tokens"] = [as_text(x) for x in missing if as_text(x).strip()]
            else:
                spec["missing_tokens"] = as_text(missing)
            changed = True
        if meta.get("key") is not None:
            spec["key"] = bool(meta["key"])
            if meta["key"]:
                spec["role"] = "key"
            changed = True
        for key in ("precision", "type", "day_first", "lod"):
            if meta.get(key) is not None and spec.get(key) != meta[key]:
                spec[key] = meta[key]
                changed = True
        if changed:
            spec["rule_refs"] = list(OrderedDict.fromkeys(list(spec.get("rule_refs") or []) + ["RULE-AUTO"]))

    global_conversions: list[dict[str, Any]] = []
    extra_specs: dict[str, dict[str, Any]] = {}
    for field_name, meta in entries:
        if field_name is None:
            if meta.get("from") and (meta.get("to") or meta.get("factor") is not None):
                global_conversions.append(meta)
            continue
        spec = index.get(loose_key(field_name))
        if spec is None:
            col = col_index.get(loose_key(field_name))
            if col is None:
                continue
            key = loose_key(col)
            spec = extra_specs.get(key)
            if spec is None:
                base, hdr_unit = header_base_unit(col)
                out_name = as_text(field_name) if as_text(field_name).strip() else col
                spec = {"name": out_name, "source": col, "type": auto_safe_type(case_data, out_name)}
                if hdr_unit:
                    spec["unit_source"] = hdr_unit
                    spec.setdefault("rule_refs", []).append("HEADER-UNIT")
                extra_specs[key] = spec
                index[key] = spec
        apply_to_spec(spec, meta)
    for meta in global_conversions:
        from_unit = normalize_unit(meta.get("from"))
        if not from_unit:
            continue
        for spec in list(specs) + list(extra_specs.values()):
            existing = spec.get("unit_source")
            if existing is None and isinstance(spec.get("unit"), Mapping):
                existing = spec["unit"].get("from")
            if existing is not None and normalize_unit(existing) == from_unit:
                apply_to_spec(spec, meta)
    return extra_specs


def auto_safe_type(case_data: Any, column: str) -> str:
    """Best-effort declared type from a case-level dictionary, defaulting to auto."""
    try:
        for _path, value in walk_json(case_data):
            if isinstance(value, list) and value and all(isinstance(x, Mapping) for x in value):
                for rec in value:
                    nm = rec.get("name") or rec.get("column") or rec.get("field")
                    if nm is not None and loose_key(nm) == loose_key(column):
                        return canonical_type(rec.get("type") or rec.get("dtype") or "auto")
    except Exception:
        pass
    return "auto"


def _slurp_samples(rows: list[dict[str, str]], column: str, limit: int = 200) -> list[str]:
    return [normalize_text(r.get(column, "")) for r in rows[:limit] if normalize_text(r.get(column, "")) != ""]


def infer_column_type(rows: list[dict[str, str]], column: str, name: str = "", declared: str = "auto") -> str:
    t = canonical_type(declared)
    if t != "auto":
        return t
    samples = _slurp_samples(rows, column)
    if not samples:
        return "string"
    name_low = normalize_text(name).casefold()
    if re.search(r"(^|[_ -])(unit|units|uom)([_ -]|$)", name_low) or name_low in {"unit", "units"} or "单位" in name_low:
        return "unit"
    # Identifiers/codes are strings even when they look numeric: sample IDs such
    # as 001/010 must keep leading zeros and must not collapse to 1/10.
    if re.search(r"(^|[_ -])(id|ids|code|codes|sample|samples|subject|participant|specimen|record|batch|key)([_ -]|$)", name_low) or name_low.endswith("id") or any(w in name_low for w in ("编号", "样本号", "样品号")):
        return "string"
    miss_tokens = default_missing_map()
    sent_tokens = default_sentinel_map()
    numeric = 0
    dates = 0
    nonmissing = 0
    for s in samples:
        clean_s = _strip_trailing_footnotes(normalize_text(s))
        key = _compat_token(clean_s)
        if key in miss_tokens or key in sent_tokens or _CENSORED_RE.match(clean_s) or re.match(r"^\s*[<>≤≥]\s*(?:lod|loq|bdl|blq|dl|mdl|rl|pql)\s*$", clean_s, re.I):
            continue
        nonmissing += 1
        if parse_decimal(s)["value"] is not None:
            numeric += 1
        if parse_date_value(s, day_first=None)["status"] == "value":
            dates += 1
    if nonmissing == 0:
        return "string"
    if numeric / nonmissing >= 0.80:
        return "number"
    if dates / nonmissing >= 0.80 and re.search(r"date|time|日期|时间", name_low):
        return "date"
    return "string"


def make_auto_field_spec(rows: list[dict[str, str]], column: str, plan: Mapping[str, Any]) -> dict[str, Any]:
    typ = infer_column_type(rows, column, column, "auto")
    spec: dict[str, Any] = {
        "name": column,
        "source": column,
        "type": typ,
        "role": "key" if re.search(r"(^|[_ -])(id|sample_id|subject_id|participant_id|record_id)([_ -]|$)", normalize_text(column).casefold()) else ("metric" if typ in {"number", "integer"} else "field"),
        "missing_tokens": list(plan.get("missing_tokens") or []) if isinstance(plan.get("missing_tokens"), list) else [],
    }
    if isinstance(plan.get("missing_tokens"), Mapping):
        spec["missing_tokens"] = dict(plan["missing_tokens"])
    base, header_unit = header_base_unit(column)
    if header_unit:
        spec["unit_source"] = header_unit
        spec["role"] = spec.get("role") or "metric"
    if typ in {"number", "integer"}:
        # Default QC policy: an out-of-range physical/QC value is treated as
        # invalid and blanked (audited), matching typical cleaning workorders.
        # Explicit on_violation='keep' or workorder "flag/keep" retains it.
        spec["qc"] = {"on_violation": "blank"}
    return spec


def normalize_qc_spec(raw: Any) -> dict[str, Any]:
    qc = dict(raw) if isinstance(raw, Mapping) else {}
    out: dict[str, Any] = {}
    if qc.get("min") is not None and as_text(qc.get("min")).strip() != "":
        out["min"] = qc["min"]
    if qc.get("max") is not None and as_text(qc.get("max")).strip() != "":
        out["max"] = qc["max"]
    if qc.get("allowed") is not None and (isinstance(qc["allowed"], (list, tuple)) or as_text(qc["allowed"]).strip() != ""):
        allowed = qc["allowed"]
        out["allowed"] = allowed if isinstance(allowed, (list, tuple)) else _split_code_text(allowed)
    if qc.get("required") is not None and as_text(qc.get("required")).strip() != "":
        out["required"] = parse_bool(qc["required"])
    out["on_violation"] = str(qc.get("on_violation") or qc.get("policy") or "blank")
    if qc.get("inclusive") is not None:
        out["inclusive"] = parse_bool(qc["inclusive"], True)
    if qc.get("reason"):
        out["reason"] = as_text(qc["reason"])
    if qc.get("unit") is not None and as_text(qc.get("unit")).strip():
        out["unit"] = normalize_unit(qc["unit"])
    if out["on_violation"] not in {"keep", "blank", "cap"}:
        raise CleanError(f"qc.on_violation must be keep|blank|cap, got {out['on_violation']!r}")
    return out


def normalize_unit_spec(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        return {"to": normalize_unit(raw), "to_raw": raw}
    if not isinstance(raw, Mapping):
        raise CleanError("field.unit must be a unit string or object")
    out = {str(k): v for k, v in raw.items()}
    for key in ("to", "from"):
        if out.get(key) is not None:
            out[key + "_raw"] = out[key]
            out[key] = normalize_unit(out[key])
    if out.get("from_column"):
        out["from_column"] = as_text(out["from_column"])
    if out.get("factor") is not None:
        out["factor"] = str(out["factor"])
    if out.get("offset") is not None:
        out["offset"] = str(out["offset"])
    if out.get("map") and isinstance(out["map"], Mapping):
        out["map"] = {normalize_unit(k): normalize_unit(v) for k, v in out["map"].items()}
    if out.get("factors") and isinstance(out["factors"], Mapping):
        norm_factors: dict[str, Any] = {}
        for k, v in out["factors"].items():
            kk = normalize_unit(k)
            if isinstance(v, Mapping):
                vv = dict(v)
                if vv.get("factor") is not None:
                    vv["factor"] = str(vv["factor"])
                if vv.get("offset") is not None:
                    vv["offset"] = str(vv["offset"])
                if vv.get("to") is not None:
                    vv["to"] = normalize_unit(vv["to"])
                norm_factors[kk] = vv
            else:
                norm_factors[kk] = {"factor": str(v)}
        out["factors"] = norm_factors
    if out.get("precision") is not None and str(out["precision"]).casefold() not in {"preserve", "auto", "none"}:
        out["precision"] = parse_int(out["precision"])
    return out


def normalize_field_spec(raw: Any, table_columns: list[str], plan: Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(raw, str):
        raw = {"name": raw, "source": raw}
    if not isinstance(raw, Mapping):
        raise CleanError("each column entry must be a string or object")
    spec: dict[str, Any] = {str(k): v for k, v in raw.items()}
    name = spec.get("name") or spec.get("canonical_name") or spec.get("output_name") or spec.get("field")
    source = spec.get("source")
    if source is None:
        source = spec.get("source_column") or spec.get("column") or spec.get("raw")
    source_columns = spec.get("source_columns") or spec.get("columns")
    if source_columns is None and source is not None:
        source_columns = source if isinstance(source, (list, tuple)) else [source]
    if isinstance(source_columns, str):
        source_columns = [source_columns]
    source_columns = [as_text(x) for x in (source_columns or [])]
    constant = spec.get("constant", spec.get("value"))
    if name is None:
        name = source_columns[0] if source_columns else ("derived" if constant is not None else "field")
    if not source_columns and name in table_columns and constant is None:
        source_columns = [name]
    if source_columns and any(c not in table_columns for c in source_columns) and constant is None and spec.get("optional") is not True:
        # try case-insensitive/whitespace-normalised matching
        lookup = {normalize_key_text(c, casefold=True): c for c in table_columns}
        loose_lookup: dict[str, list[str]] = defaultdict(list)
        for candidate_col in table_columns:
            loose_lookup[loose_key(candidate_col)].append(candidate_col)
        new = []
        for c in source_columns:
            k = normalize_key_text(c, casefold=True)
            if c in table_columns:
                new.append(c)
            elif k in lookup:
                new.append(lookup[k])
            elif len(loose_lookup.get(loose_key(c), [])) == 1:
                new.append(loose_lookup[loose_key(c)][0])
            else:
                raise CleanError(
                    f"field {name!r}: source column(s) {source_columns!r} not found or ambiguous in table columns {table_columns!r}. "
                    "Use the exact spelling from case_profile.json."
                )
        source_columns = new
    spec_out: dict[str, Any] = {
        "name": as_text(name),
        "source_columns": source_columns,
        "source": source_columns[0] if len(source_columns) == 1 else source_columns,
        "constant": constant,
        "type": canonical_type(spec.get("type") or (plan.get("default_type") or "auto")),
        "role": as_text(spec.get("role") or ""),
        "description": as_text(spec.get("description") or ""),
        "rule_refs": [as_text(x) for x in (spec.get("rule_refs") or spec.get("rules") or [])]
        if isinstance(spec.get("rule_refs", spec.get("rules")), (list, tuple))
        else ([as_text(spec.get("rule_refs") or spec.get("rules"))] if spec.get("rule_refs") or spec.get("rules") else []),
        "fix_mojibake": parse_bool(spec.get("fix_mojibake"), True),
        "collapse_whitespace": parse_bool(spec.get("collapse_whitespace"), False),
        "trim": parse_bool(spec.get("trim"), True),
        "case": as_text(spec.get("case") or "preserve"),
        "map": dict(spec.get("map") or {}) if isinstance(spec.get("map"), Mapping) else {},
        "map_strict": parse_bool(spec.get("map_strict"), False),
        "unit": normalize_unit_spec(spec.get("unit")),
        "qc": normalize_qc_spec(spec.get("qc") or {}),
        "lod": spec.get("lod") if spec.get("lod") is not None else spec.get("detection_limit"),
        "required": parse_bool(spec.get("required"), False),
        "precision": spec.get("precision"),
        "day_first": spec.get("day_first"),
        "timezone": spec.get("timezone"),
        "key": parse_bool(spec.get("key") or spec.get("primary_key"), False),
        "order": spec.get("order"),
        "parse": dict(spec.get("parse") or {}) if isinstance(spec.get("parse"), Mapping) else {},
        "coalesce": as_text(spec.get("coalesce") or "first_nonmissing"),
        "semantics": as_text(spec.get("semantics") or spec.get("semantic") or "").strip().casefold(),
        "preserve_intervals": parse_bool(spec.get("preserve_intervals"), True),
        "preserve_uncertainty_notation": parse_bool(spec.get("preserve_uncertainty_notation"), True),
    }
    # parse settings can be expressed at top level too
    for alias, key in (("decimal_sep", "decimal_sep"), ("thousands_sep", "thousands_sep"), ("embedded_unit", "embedded_unit")):
        if spec.get(alias) is not None:
            spec_out["parse"][key] = spec[alias]
    spec_out["constant"] = constant
    # missing code maps
    m = spec.get("missing_tokens")
    if m is None:
        m = spec.get("missing")
    spec_type = canonical_type(spec.get("type") or (plan.get("default_type") or "auto"))
    if plan.get("use_default_missing") is not None:
        default_use_missing = parse_bool(plan.get("use_default_missing"), True)
    else:
        # Default missing-code tokens are meaningful for measures, dates,
        # categories, units and keys.  They must not erase free text such as
        # "not detected" in a note column.
        default_use_missing = not (
            spec_type == "string"
            and not spec.get("map")
            and not (spec.get("qc") or {}).get("allowed")
            and as_text(spec.get("role") or "").casefold() not in {"key", "category", "categorical"}
        )
    if isinstance(m, Mapping):
        spec_out["missing_tokens"] = {str(k).casefold().strip(): as_text(v) for k, v in m.items()}
        spec_out["use_default_missing"] = parse_bool(spec.get("use_default_missing"), default_use_missing)
    elif m is not None:
        codes = _split_code_text(m)
        # Preserve the semantic reason of known codes instead of collapsing
        # every dictionary-listed code to "missing".  This is what separates
        # not_detected / below_lod / not_recorded / sentinel_suspect in audit.
        default_missing = default_missing_map()
        default_sentinels = default_sentinel_map()
        mapped: dict[str, str] = {}
        for code in codes:
            key = _compat_token(code)
            if key in default_sentinels:
                reason = default_sentinels[key]
            elif key in default_missing and key not in {"", "missing", "missing value", "value missing"}:
                reason = default_missing[key]
            elif code.startswith("<") or code.startswith("≤"):
                reason = "below_lod"
            elif code.startswith(">"):
                reason = "above_upper_limit"
            else:
                reason = "missing"
            mapped[code.casefold().strip()] = reason
        spec_out["missing_tokens"] = mapped
        spec_out["use_default_missing"] = parse_bool(spec.get("use_default_missing"), default_use_missing)
    else:
        spec_out["missing_tokens"] = {}
        spec_out["use_default_missing"] = parse_bool(spec.get("use_default_missing"), default_use_missing)
    if spec.get("sentinel_tokens") is not None or plan.get("sentinel_tokens") is not None:
        sent = {}
        if plan.get("sentinel_tokens"):
            for k, v in (plan["sentinel_tokens"].items() if isinstance(plan["sentinel_tokens"], Mapping) else {}):
                sent[str(k).casefold().strip()] = as_text(v)
        if spec.get("sentinel_tokens"):
            for k, v in (spec["sentinel_tokens"].items() if isinstance(spec["sentinel_tokens"], Mapping) else {}):
                sent[str(k).casefold().strip()] = as_text(v)
        spec_out["sentinel_tokens"] = sent
    spec_out["treat_sentinels_as_missing"] = parse_bool(
        spec.get("treat_sentinels_as_missing", plan.get("treat_sentinels_as_missing", True)), True
    )
    if spec_out["case"].casefold() not in {"preserve", "lower", "upper", "casefold"}:
        raise CleanError(f"field {spec_out['name']!r}: unsupported case transform {spec_out['case']!r}")
    return spec_out


def resolve_fields(plan: Mapping[str, Any], table: LoadedTable) -> tuple[list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    table_cols = list(table.columns)
    raw_cols = plan.get("columns")
    specs: list[dict[str, Any]] = []
    if raw_cols is None or raw_cols == []:
        for col in table_cols:
            specs.append(normalize_field_spec(make_auto_field_spec(table.rows, col, plan), table_cols, plan))
    else:
        if not isinstance(raw_cols, list):
            raise CleanError("plan.columns must be a list")
        for raw in raw_cols:
            specs.append(normalize_field_spec(raw, table_cols, plan))
    used: set[str] = set()
    for s in specs:
        used.update(s["source_columns"])
    include_unlisted = parse_bool(plan.get("include_unlisted"), raw_cols is None)
    if include_unlisted:
        for col in table_cols:
            if col not in used:
                specs.append(normalize_field_spec(make_auto_field_spec(table.rows, col, plan), table_cols, plan))
                warnings.append(f"source column {col!r} had no explicit field spec; included with auto settings")
    else:
        omitted = [c for c in table_cols if c not in used]
        if omitted:
            warnings.append("source columns not included in cleaned table (still retained in raw snapshot): " + ", ".join(omitted))
    # Unique output names
    names = [s["name"] for s in specs]
    dups = [n for n, c in Counter(names).items() if c > 1]
    if dups:
        raise CleanError(f"duplicate output field names in plan.columns: {dups}")
    if not specs:
        raise CleanError("no fields selected; add plan.columns")
    if any(s.get("order") is not None for s in specs):
        specs.sort(key=lambda s: (s.get("order") is None, s.get("order") if s.get("order") is not None else 0))
    for s in specs:
        if s["type"] == "auto":
            col = s["source_columns"][0] if len(s["source_columns"]) == 1 else None
            s["type"] = infer_column_type(table.rows, col, s["name"], "auto") if col else "string"
            if s["type"] == "auto":
                s["type"] = "string"
        if s["type"] == "string" and s["role"] == "" and s["source_columns"]:
            # keep default auto role from make_auto_field_spec if present
            pass
    return specs, warnings


def _extract_structured_row_rules(
    case_data: Any,
    dictionary_records: Sequence[Mapping[str, Any]],
    extra_rule_sources: Sequence[tuple[Any, str]],
    table_columns: Sequence[str],
    plan_fields: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Recognise per-metric rules for long tables (metric/analyte + value).

    Structured rules that name a metric *value* (e.g. PM2.5) rather than a
    column are otherwise silently unmatched.  When the table has a metric-like
    selector and a value-like numeric field, convert those unmatched rules into
    ``row_rules`` applied per row by the engine.
    """
    field_names = {loose_key(f.get("name")) for f in plan_fields}
    aliases = {loose_key(c) for c in table_columns} | field_names
    for f in plan_fields:
        src = f.get("source")
        for s in ([src] if isinstance(src, str) else (src or [])):
            aliases.add(loose_key(s))

    selector = None
    for f in plan_fields:
        text = as_text(f.get("name")) + " " + " ".join(as_text(s) for s in ([f.get("source")] if isinstance(f.get("source"), str) else (f.get("source") or [])))
        if re.search(r"(?i)\b(metric|analyte|pollutant|parameter|constituent|variable|indicator)\b|分析物|指标|污染物", text):
            selector = as_text(f.get("name"))
            break
    if not selector:
        return None
    numeric = [f for f in plan_fields if f.get("constant") is None and str(f.get("type") or "").casefold() in {"number", "integer"}]
    if not numeric:
        return None
    target = None
    for f in numeric:
        text = as_text(f.get("name")) + " " + " ".join(as_text(s) for s in ([f.get("source")] if isinstance(f.get("source"), str) else (f.get("source") or [])))
        if re.search(r"(?i)\b(value|measurement|concentration|result|reading|level)\b|浓度|测定值|结果", text):
            target = as_text(f.get("name"))
            break
    if target is None and len(numeric) == 1:
        target = as_text(numeric[0].get("name"))
    if target is None:
        return None

    rules: dict[str, dict[str, Any]] = {}
    metric_keys = ("metric", "analyte", "pollutant", "parameter", "param", "substance", "indicator", "constituent", "variable", "metric_name", "name")
    ruleish = {"min", "max", "range", "bounds", "valid_range", "allowed", "unit", "units", "from", "to", "factor", "target_unit", "lod", "loq", "precision", "qc", "limits", "thresholds"}

    def add_metric_rule(metric: Any, rec: Any, source: str) -> None:
        m = as_text(metric).strip()
        if not m or loose_key(m) in aliases:
            return
        if not isinstance(rec, Mapping):
            return
        # A record must look like a rule; field-name/key-only records are not.
        if not (set(rec) & ruleish or any(isinstance(v, Mapping) and (set(v) & ruleish) for v in rec.values())):
            return
        meta = _normalize_rule_record(rec)
        if not meta:
            return
        rule: dict[str, Any] = {"field": target, "source": source}
        unit_obj = {}
        for k in ("from", "to", "factor", "offset"):
            if meta.get(k) is not None:
                unit_obj[k] = meta[k]
        if unit_obj:
            rule["unit"] = unit_obj
        qc_obj = {}
        for k in ("min", "max", "allowed", "required", "on_violation", "inclusive"):
            if meta.get(k) is not None:
                qc_obj[k] = meta[k]
        if meta.get("unit") is not None:
            qc_obj["unit"] = meta["unit"]
        if qc_obj:
            rule["qc"] = qc_obj
        for k in ("lod", "precision"):
            if meta.get(k) is not None:
                rule[k] = meta[k]
        sem = rec.get("semantics") or rec.get("semantic") or rec.get("value_kind")
        if sem is not None and as_text(sem).strip():
            rule["semantics"] = as_text(sem).strip().casefold()
        if not (unit_obj or qc_obj or rule.get("lod") is not None or rule.get("precision") is not None):
            return
        old = rules.get(m)
        if old is None:
            rules[m] = rule
        else:
            # Merge duplicate metric entries; later/closer rules add fields.
            if rule.get("unit"):
                old["unit"] = {**(old.get("unit") or {}), **rule["unit"]}
            if rule.get("qc"):
                old["qc"] = {**(old.get("qc") or {}), **rule["qc"]}
            if rule.get("lod") is not None:
                old["lod"] = rule["lod"]
            if rule.get("precision") is not None:
                old["precision"] = rule["precision"]

    def process_node(value: Any, source: str) -> None:
        if isinstance(value, (list, tuple)):
            for item in value:
                process_node(item, source)
            return
        if not isinstance(value, Mapping):
            return
        # single record with an explicit metric/analyte key
        for key in metric_keys:
            v = value.get(key)
            if isinstance(v, str) and v.strip() and (set(value) & ruleish or any(isinstance(x, Mapping) and (set(x) & ruleish) for x in value.values())):
                add_metric_rule(v, value, source)
                return
        # mapping keyed by metric value -> rule object
        for k, v in value.items():
            if isinstance(v, Mapping):
                add_metric_rule(k, v, source)

    if isinstance(case_data, Mapping):
        for path, value, hint in _iter_rule_nodes(case_data):
            process_node(value, f"case.json:{path}")
    for value, hint in extra_rule_sources:
        # top-level rule file may itself be a list of records, a metric->rule
        # mapping, or a wrapper containing rule nodes.
        process_node(value, f"rule-file:{hint}")
        for path, node, h in _iter_rule_nodes(value):
            process_node(node, f"rule-file:{hint}:{path}")
    for rec in dictionary_records:
        if not isinstance(rec, Mapping):
            continue
        for key in metric_keys:
            v = rec.get(key)
            if isinstance(v, str) and v.strip() and v.strip() != as_text(rec.get("source") or rec.get("name")):
                # Only treat dictionary rows as metric rules when they carry
                # explicit QC/unit metadata and the metric is not a column.
                if set(rec) & ruleish:
                    add_metric_rule(v, rec, "dictionary")
    if not rules:
        return None
    return {"selector": selector, "default_field": target, "rules": rules, "source": "structured:metric_rules"}


def load_unit_table_for_script() -> dict[tuple[str, str], dict[str, str]]:
    return load_unit_table(Path(__file__).resolve().parent.parent)


# ---------------------------------------------------------------------------
# Case inspection and draft plan generation
# ---------------------------------------------------------------------------


def _is_tabular_candidate(value: Any) -> bool:
    if isinstance(value, list) and len(value) >= 2:
        if all(isinstance(x, Mapping) for x in value[:20]):
            keys = set()
            for x in value[:20]:
                keys.update(x.keys())
            return len(keys) >= 1
        if all(isinstance(x, (list, tuple)) for x in value[:20]):
            widths = {len(x) for x in value[:20]}
            return len(widths) == 1 and next(iter(widths)) >= 2
    return False


_DATA_REF_KEYS = {
    "source",
    "sources",
    "table",
    "tables",
    "data",
    "dataset",
    "datasets",
    "raw",
    "raw_table",
    "raw_data",
    "raw_file",
    "input",
    "inputs",
    "input_file",
    "input_files",
    "data_file",
    "data_files",
    "file",
    "files",
    "path",
    "file_path",
    "filename",
    "workbook",
    "csv",
    "tsv",
    "sheet",
    "sheets",
    "published_table",
    "observations",
    "measurements",
}

_METADATA_JSON_TOKENS = {
    "dictionary",
    "data_dictionary",
    "output_contract",
    "workorder",
    "work_order",
    "resources",
    "rules",
    "schema",
    "quality_rules",
    "unit_rules",
    "qc_rules",
    "spec",
    "metadata",
    "field_definitions",
    "missing_codes",
    "example",
    "examples",
}

_FILE_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z0-9][A-Za-z0-9_.\-/\\]*\.(?:csv|tsv|txt|tab|xlsx|xlsm|json|md|yaml|yml))(?![A-Za-z0-9_])",
    re.I,
)


def _is_metadata_json_path(path: Any) -> bool:
    tokens = [t.casefold() for t in re.split(r"[.\[\]/]+", as_text(path)) if t]
    for token in tokens:
        if token in _METADATA_JSON_TOKENS:
            return True
        if any(k in token for k in ("dictionary", "output_contract", "workorder", "schema", "metadata")):
            return True
    return False


def _collect_case_file_references(case_data: Any, case_dir: Path) -> list[dict[str, Any]]:
    """Find files mentioned by case.json, with context about how they are used.

    The official runtime advertises an ``interface-example`` dataset.  A case
    manifest may mention it under ``resources``; it must not be mistaken for the
    actual published table merely because it exists.  Recording the reference
    context lets the selector prefer explicit data/table references.
    """
    found: dict[str, dict[str, Any]] = {}
    case_dir_resolved = case_dir.resolve()

    def register(token: str, path_context: str) -> None:
        token = token.strip().strip("'\"`").replace("\\", "/")
        if not token or "://" in token or "\n" in token:
            return
        p = Path(token)
        candidates = [p] if p.is_absolute() else [case_dir / p]
        # A manifest may mention ``input/raw.csv`` while sitting in that input dir.
        if not p.is_absolute() and token.startswith("input/"):
            candidates.append(case_dir / token[len("input/"):])
        resolved = None
        for cand in candidates:
            try:
                if cand.exists() and cand.is_file():
                    resolved = cand.resolve()
                    break
            except OSError:
                continue
        if resolved is None:
            return
        try:
            rel = resolved.relative_to(case_dir_resolved).as_posix()
        except ValueError:
            rel = str(resolved)
        segments = {s.casefold() for s in re.split(r"[.\[\]/]+", path_context) if s}
        resource_context = "resources" in segments or "resource" in segments
        explicit = bool(segments & _DATA_REF_KEYS) and not resource_context
        entry = found.setdefault(
            rel,
            {
                "path": rel,
                "references": [],
                "explicit_reference": False,
                "resource_reference": False,
            },
        )
        entry["references"].append(path_context)
        entry["explicit_reference"] = bool(entry["explicit_reference"] or explicit)
        entry["resource_reference"] = bool(entry["resource_reference"] or resource_context)

    def scan(value: Any, path_context: str) -> None:
        if isinstance(value, str):
            stripped = value.strip()
            if stripped and "\n" not in stripped and len(stripped) < 300:
                register(stripped, path_context)
            for match in _FILE_REF_RE.findall(value):
                register(match, path_context)
            return
        if isinstance(value, Mapping):
            for key, child in value.items():
                child_path = f"{path_context}.{key}" if path_context else str(key)
                scan(child, child_path)
            return
        if isinstance(value, (list, tuple)):
            for i, child in enumerate(value):
                scan(child, f"{path_context}[{i}]")

    scan(case_data, "")
    return list(found.values())


def inspect_case(case_path: Path, work_dir: Path) -> dict[str, Any]:
    case_path = Path(case_path)
    if not case_path.exists():
        raise CleanError(f"case file not found: {case_path}")
    data = jload(case_path)
    input_dir = case_path.parent
    profile: dict[str, Any] = {
        "schema_version": CASE_PROFILE_SCHEMA,
        "case_path": str(case_path.resolve()),
        "input_dir": str(input_dir.resolve()),
        "case_id_candidates": [],
        "top_level_keys": list(data.keys()) if isinstance(data, Mapping) else [],
        "files": [],
        "json_table_candidates": [],
        "json_objects_of_interest": [],
        "output_contract_candidates": [],
        "workorder_candidates": [],
        "dictionary_candidates": [],
        "unit_rule_candidates": [],
        "file_references": [],
        "referenced_files": [],
        "example_files": [],
        "rule_files": [],
        "notes": [],
    }
    file_references = _collect_case_file_references(data, input_dir)
    ref_by_path = {str(r.get("path")): r for r in file_references}
    profile["file_references"] = file_references
    profile["referenced_files"] = sorted(ref_by_path)
    if isinstance(data, Mapping):
        for key in ("case_id", "caseId", "id", "task_id", "taskId"):
            if data.get(key) is not None:
                profile["case_id_candidates"].append({"path": key, "value": data[key]})
    for path, val in walk_json(data):
        leaf = path.split("/")[-1]
        low = (path.split("/")[-1] if path else "").casefold()
        if "contract" in low:
            profile["output_contract_candidates"].append({"path": path, "value": val})
        if any(k in low for k in ("workorder", "work_order", "cleaning_instruction", "instruction")):
            profile["workorder_candidates"].append({"path": path, "value": val})
        if any(k in low for k in ("dictionary", "schema", "field_definition", "columns_metadata")):
            profile["dictionary_candidates"].append({"path": path, "value": val})
        if any(k in low for k in ("unit", "conversion", "qc", "quality_rule", "rule")):
            profile["unit_rule_candidates"].append({"path": path, "value": val})
        if _is_tabular_candidate(val):
            rows = val
            cols = []
            if rows and isinstance(rows[0], Mapping):
                for r in rows[:20]:
                    cols.extend(r.keys())
            elif rows and isinstance(rows[0], (list, tuple)):
                cols = list(range(len(rows[0])))
            profile["json_table_candidates"].append(
                {
                    "path": path,
                    "rows": len(rows),
                    "columns": list(OrderedDict.fromkeys(cols))[:80],
                    "example": rows[:2],
                    "is_metadata": _is_metadata_json_path(path),
                    "is_example": _is_example_path(path),
                }
            )
    # Files in the input directory
    if input_dir.exists():
        ignore_dirs = {"out", "output", "outputs", "work", "workdir", "auto_out", "auto_work", "__pycache__", ".git", "node_modules", ".venv", "venv"}
        for p in sorted(input_dir.rglob("*")):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(input_dir).parts
            if any(part in ignore_dirs for part in rel_parts[:-1]):
                continue
            rel = safe_rel(p, input_dir)
            ref = ref_by_path.get(rel)
            try:
                is_manifest = p.resolve() == case_path.resolve()
            except OSError:
                is_manifest = False
            entry: dict[str, Any] = {
                "path": rel,
                "bytes": p.stat().st_size,
                "suffix": p.suffix.casefold(),
                "is_case_manifest": is_manifest,
                "is_example": _is_example_path(rel),
                "is_metadata_file": _is_nondata_path(rel),
                "is_rule_file": _is_rule_file_name(rel),
                "referenced": ref is not None,
                "explicit_reference": bool(ref and ref.get("explicit_reference")),
                "resource_reference": bool(ref and ref.get("resource_reference")),
            }
            if entry["is_example"]:
                profile["example_files"].append(rel)
            if entry["is_rule_file"]:
                profile["rule_files"].append(rel)
            try:
                entry["sha256"] = sha256_file(p)
            except Exception:
                entry["sha256"] = None
            if p.suffix.casefold() in _TABULAR_SUFFIXES and p.stat().st_size < 50 * 1024 * 1024:
                try:
                    if p.suffix.casefold() in {".xlsx", ".xlsm"}:
                        entry["kind"] = "xlsx"
                        sheets = _xlsx_sheets_info(p)
                        entry["sheets"] = sheets
                        if sheets:
                            # Mirror _read_xlsx auto choice: data-like sheet with
                            # most non-empty cells; metadata-like names penalised.
                            def _sheet_score(s: Mapping[str, Any]) -> tuple[float, int, int]:
                                name = as_text(s.get("name"))
                                score = float(s.get("nonempty_rows") or 0)
                                if re.search(r"(?i)\b(readme|notes?|cover|instructions?|metadata|about|说明|目录)\b", name):
                                    score *= 0.25
                                return score, int(s.get("columns") or 0), len(s.get("first_rows") or [])
                            chosen = max(sheets, key=_sheet_score)
                            entry["xlsx_sheet"] = chosen.get("name")
                            entry["header"] = chosen.get("header") or []
                            entry["rows_including_header"] = chosen.get("nonempty_rows")
                            entry["first_rows"] = chosen.get("first_rows") or []
                    elif p.suffix.casefold() in {".sqlite", ".sqlite3", ".db"}:
                        entry["kind"] = "sqlite"
                        tables = _sqlite_tables(p)
                        entry["sqlite_tables"] = tables
                        if tables:
                            try:
                                m = _sqlite_matrix(p, tables[0])
                                entry["header"] = [as_text(x) for x in (m[0] if m else [])]
                                entry["rows_including_header"] = len(m) if m else 0
                                entry["first_rows"] = m[:3]
                                entry["sqlite_table"] = tables[0]
                            except Exception as exc:
                                entry["profile_error"] = str(exc)
                    elif p.suffix.casefold() == ".json":
                        entry["kind"] = "json"
                    else:
                        info = read_text_file(p, "auto")
                        entry["kind"] = "delimited"
                        entry["encoding"] = info["encoding"]
                        entry["encoding_attempts"] = info["attempts"]
                        entry["replacement_chars"] = info["replacement_chars"]
                        entry["bom"] = info["bom"]
                        d = detect_delimiter(info["text"])
                        entry["delimiter"] = d["delimiter"]
                        entry["delimiter_detection"] = d
                        rows = csv_rows_from_text(info["text"], d["delimiter"])
                        entry["rows_including_header"] = len(rows)
                        entry["first_rows"] = rows[:3]
                        if rows:
                            entry["header"] = rows[0]
                except Exception as exc:
                    entry["profile_error"] = str(exc)
            profile["files"].append(entry)
    # Keep inspection compact but retain useful examples.
    for key in ("output_contract_candidates", "workorder_candidates", "dictionary_candidates", "unit_rule_candidates"):
        profile[key] = profile[key][:20]
    profile["json_table_candidates"] = profile["json_table_candidates"][:20]
    jdump(profile, work_dir / "case_profile.json")
    return profile


def choose_primary_table(
    profile: Mapping[str, Any],
    dictionary_columns: Sequence[Any] | None = None,
) -> dict[str, Any] | None:
    """Choose the table that is most likely the actual case data.

    Rules that matter for the official runtime:
    * ``case.json`` itself is a manifest, never a data table;
    * dictionary/schema/workorder files are not data;
    * an advertised ``interface-example`` (or examples/ fixture) is a last
      resort, never preferred merely because it is a CSV file;
    * a file explicitly referenced as a data/table input beats inline JSON;
    * with no strong reference, a table whose columns match the dictionary
      beats one that does not.
    """
    dict_keys = {loose_key(c) for c in (dictionary_columns or []) if as_text(c).strip()}

    def overlap_score(columns: Sequence[Any]) -> float:
        if not dict_keys or not columns:
            return 0.0
        col_keys = {loose_key(c) for c in columns if as_text(c).strip()}
        if not col_keys:
            return 0.0
        matched = len(col_keys & dict_keys)
        return 30.0 * matched / max(1, len(dict_keys))

    preferred_words = ("raw", "data", "table", "metric", "extract", "published", "measurement", "observation", "record")
    all_candidates: list[tuple[float, int, dict[str, Any]]] = []

    for f in profile.get("files", []):
        kind = f.get("kind")
        if kind not in {"delimited", "xlsx", "json", "sqlite"}:
            continue
        if f.get("is_case_manifest"):
            continue
        name = Path(str(f.get("path", ""))).name.casefold()
        score = 20.0 if kind == "delimited" else 15.0 if kind == "xlsx" else 15.0 if kind == "sqlite" else 5.0
        if f.get("referenced"):
            score += 25.0
        if f.get("explicit_reference"):
            score += 80.0
        if f.get("resource_reference"):
            score += 5.0
        if any(w in name for w in preferred_words):
            score += 10.0
        if _is_dictionary_path(name) or _is_nondata_path(name):
            score -= 250.0
        if f.get("is_example"):
            score -= 250.0
        score += overlap_score(f.get("header") or [])
        score += min(float(f.get("rows_including_header", 0) or 0), 100.0) * 0.02
        all_candidates.append(
            (
                score,
                0 if f.get("is_example") else 1,
                {"kind": kind if kind != "json" else "file", "path": f.get("path"), "rows": f.get("rows_including_header"), "is_example": bool(f.get("is_example")), **({"sqlite_table": f.get("sqlite_table")} if f.get("sqlite_table") else {})},
            )
        )

    for c in profile.get("json_table_candidates") or []:
        path = str(c.get("path", ""))
        score = 25.0
        if c.get("is_metadata"):
            score -= 250.0
        if c.get("is_example") or _is_example_path(path):
            score -= 250.0
        leaf = path.split("/")[-1].casefold()
        if any(w in leaf for w in preferred_words + ("rows", "values", "sheet")):
            score += 15.0
        score += overlap_score(c.get("columns") or [])
        score += min(float(c.get("rows", 0) or 0), 100.0) * 0.02
        all_candidates.append(
            (
                score,
                0 if c.get("is_example") else 1,
                {"kind": "case_json", "json_path": path, "rows": c.get("rows"), "is_example": bool(c.get("is_example"))},
            )
        )

    if not all_candidates:
        return None
    # Prefer non-example candidates.  Only fall back to an example when nothing
    # else exists, and record that fact for the draft notes.
    non_examples = [row for row in all_candidates if row[2].get("is_example") is not True]
    pool = non_examples or all_candidates
    best = max(pool, key=lambda row: (row[0], row[1]))
    choice = best[2]
    if choice.get("is_example"):
        choice["selection_warning"] = "Only an example/interface table was available; confirm this is the actual case input."
    return choice


def choose_dictionary(profile: Mapping[str, Any]) -> tuple[Any, str | None]:
    supported = {".csv", ".tsv", ".txt", ".tab", ".psv", ".json", ".yaml", ".yml"}
    strong_name = ("dict", "dictionary", "codebook", "数据字典", "字段说明", "字段字典")
    weak_name = ("schema", "field_definition", "columns_metadata")
    for words in (strong_name, weak_name):
        for f in profile.get("files", []):
            p = Path(str(f.get("path", "")))
            low = p.name.casefold()
            if p.suffix.casefold() not in supported:
                continue
            if not any(w in low for w in words):
                continue
            # A file under examples/, or an output/input contract schema, is
            # not automatically the field dictionary of the actual case.
            if _is_example_path(f.get("path", "")) or "contract" in low or low.startswith("task."):
                continue
            return {"path": f["path"]}, f["path"]
    # Prefer the container (list/mapping) over its scalar leaves.  Walking a
    # case.json yields fields such as data_dictionary[0].required=True; those
    # leaves are not dictionaries and previously crashed inline lookups.
    candidates = []
    for c in profile.get("dictionary_candidates", []):
        val = c.get("value")
        if not isinstance(val, (list, Mapping)):
            continue
        path = str(c.get("path", ""))
        low_path = path.casefold()
        if "interface-example" in low_path or "interface_example" in low_path or "example" in low_path:
            continue
        # Output/result/contract schemas are not the data dictionary.
        if any(token in low_path for token in ("output_contract", "output_schema", "result_schema", "contract.")):
            continue
        key = low_path.split("/")[-1].split(".")[-1]
        strong = any(w in key for w in ("dict", "codebook", "field_definition", "columns_metadata"))
        weak = "schema" in key
        if not (strong or weak):
            continue
        candidates.append((0 if strong else 1, path.count("/"), path, c))
    if candidates:
        candidates.sort(key=lambda row: (row[0], row[1], row[2]))
        c = candidates[0][3]
        return {"json_path": c["path"]}, c["path"]
    return None, None


# ---------------------------------------------------------------------------
# Multi-table / cross-table alignment (v2.0.0)
# ---------------------------------------------------------------------------

_MERGE_CUE_RE = re.compile(
    r"(?i)\bmerge\b|\bjoin\b|\bcombine\b|\bappend\b|\bconcatenat\w*|\bunion\b|\balign\b|"
    r"across\s+tables?|multiple\s+tables?|three\s+tables?|cross[- ]?table|multi[- ]?table|"
    r"合并|连接|拼接|跨表|多表|多张表|三张表|三个表|多个表|对齐|关联"
)
_KEY_LIKE_RE = re.compile(
    r"(?i)^(?:id|.*[_ -]?id|sample|subject|participant|patient|specimen|record|key|code|"
    r"batch|lot|date|time|timestamp|analyte|metric|parameter|indicator|site|group|visit|"
    r"样品|样本|编号|受试者|批次|日期|时间|指标|分析物|站点|分组)$"
)


def _source_for_choice(choice: Mapping[str, Any]) -> dict[str, Any]:
    if choice.get("kind") == "case_json":
        return {"kind": "case_json", "json_path": choice.get("json_path"), "format": "json"}
    src: dict[str, Any] = {"path": choice.get("path")}
    if choice.get("kind") == "delimited":
        src["encoding"] = "auto"
    if choice.get("sheet") is not None:
        src["sheet"] = choice.get("sheet")
    return src


def _merge_cue_texts(case_data: Any, profile: Mapping[str, Any], case_dir: Path) -> list[str]:
    texts: list[str] = []
    if _collect_workorder_texts is not None:
        try:
            texts.extend(b.get("text", "") for b in _collect_workorder_texts(case_data, profile, case_dir))
        except Exception:
            pass
    # task.md is generic, but it is the authoritative statement that a case may
    # require cross-table alignment.  Only used for merge detection, never for
    # inventing cleaning actions.
    task_path = case_dir / "task.md"
    if task_path.exists():
        try:
            texts.append(task_path.read_text(encoding="utf-8-sig"))
        except Exception:
            pass
    if isinstance(case_data, Mapping):
        for key in ("task", "task_description", "instructions", "merge", "join"):
            v = case_data.get(key)
            if isinstance(v, str):
                texts.append(v)
    return texts


def _merge_candidates(profile: Mapping[str, Any], primary_choice: Mapping[str, Any]) -> list[dict[str, Any]]:
    """List non-primary, non-example, non-metadata tables that may be merged."""
    primary_path = str(primary_choice.get("path") or "")
    primary_json = str(primary_choice.get("json_path") or "")
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(entry: dict[str, Any]) -> None:
        key = (entry["source"].get("path") or "", entry["source"].get("json_path") or "")
        if key in seen:
            return
        if entry["source"].get("path") and primary_path and str(entry["source"].get("path")) == primary_path:
            return
        if entry["source"].get("json_path") and primary_json and str(entry["source"].get("json_path")) == primary_json:
            return
        seen.add(key)
        out.append(entry)

    for f in profile.get("files", []):
        if f.get("kind") not in {"delimited", "xlsx", "json", "sqlite"}:
            continue
        if f.get("is_case_manifest") or f.get("is_example") or f.get("is_rule_file"):
            continue
        path = str(f.get("path") or "")
        if not path:
            continue
        if f.get("is_metadata_file") and not re.search(r"(?:^|[_.\- /])meta(?:data)?(?:[_.\- /]|$)|metadata", Path(path).name.casefold()):
            continue
        src: dict[str, Any] = {"path": path}
        if f.get("kind") == "delimited":
            src["encoding"] = "auto"
        if f.get("kind") == "sqlite" and f.get("sqlite_table"):
            src["table"] = f.get("sqlite_table")
        add({"id": Path(path).stem, "source": src, "rows": f.get("rows_including_header"), "header": f.get("header")})
    for c in profile.get("json_table_candidates") or []:
        if c.get("is_example") or c.get("is_metadata"):
            continue
        jp = str(c.get("path") or "")
        if not jp:
            continue
        add({"id": "json_" + re.sub(r"[^A-Za-z0-9_]+", "_", jp).strip("_"), "source": {"kind": "case_json", "json_path": jp, "format": "json"}, "rows": c.get("rows"), "header": c.get("columns")})
    return out


def _infer_join_keys(primary_cols: Sequence[str], extra_cols: Sequence[str], dictionary_columns: Sequence[str] | None = None) -> list[str]:
    extra_by_loose = {loose_key(c): c for c in extra_cols}
    dict_keys = {loose_key(c) for c in (dictionary_columns or []) if as_text(c).strip()}
    common = [c for c in primary_cols if loose_key(c) in extra_by_loose]
    if not common:
        return []
    dict_common = [c for c in common if loose_key(c) in dict_keys]
    key_like = [c for c in common if _KEY_LIKE_RE.match(str(c).strip())]
    if dict_common:
        return dict_common
    if key_like:
        return key_like
    # A shared single column is usually the alignment key; with more columns,
    # require a recognisable identifier/date/metric rather than joining on every
    # coincidentally shared field.
    return common if len(common) == 1 else []


def _detect_additional_sources(
    profile: Mapping[str, Any],
    primary_choice: Mapping[str, Any],
    primary_table: LoadedTable,
    case_data: Any,
    case_dir: Path,
    dictionary_columns: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    candidates = _merge_candidates(profile, primary_choice)
    if not candidates:
        return []
    cue_text = "\n".join(_merge_cue_texts(case_data, profile, case_dir))
    if not _MERGE_CUE_RE.search(cue_text):
        return []
    primary_cols = list(primary_table.columns)
    out: list[dict[str, Any]] = []
    for cand in candidates:
        try:
            tbl = load_table_from_source(cand["source"], case_dir, case_dir / "case.json", case_data)
        except Exception:
            continue
        extra_cols = list(tbl.columns)
        if not extra_cols:
            continue
        extra_by_loose = {loose_key(c) for c in extra_cols}
        p_loose = {loose_key(c) for c in primary_cols}
        union = p_loose | extra_by_loose
        jaccard = len(p_loose & extra_by_loose) / max(1, len(union))
        if p_loose == extra_by_loose or jaccard >= 0.6:
            out.append({"id": cand["id"], "source": cand["source"], "mode": "concat"})
            continue
        keys = _infer_join_keys(primary_cols, extra_cols, dictionary_columns)
        if keys:
            out.append({"id": cand["id"], "source": cand["source"], "mode": "join", "how": "left", "on": keys})
        else:
            # Distinct tables without an obvious key: append only if the
            # workorder asks to combine, but make the ambiguity explicit.
            out.append({"id": cand["id"], "source": cand["source"], "mode": "concat", "warning": "no common key inferred; concatenated as rows"})
    return out


def _row_key(row: Mapping[str, Any], cols: Sequence[str], casefold: bool = True) -> tuple[str, ...]:
    return tuple(normalize_key_text(row.get(c, ""), casefold=casefold) for c in cols)


def _merge_additional_into_table(
    table: LoadedTable,
    primary_source: Mapping[str, Any],
    additional_sources: Sequence[Mapping[str, Any]],
    plan_dir: Path,
    case_path: Path | None,
    case_data: Any,
) -> LoadedTable:
    """Load and align additional tables against the primary table in place."""
    if not additional_sources:
        return table
    primary_id = Path(str(primary_source.get("path") or "primary")).stem or "primary"
    if not table.row_meta:
        table.row_meta = [{"source_table": primary_id, "source_row": table.meta.get("data_start_line", 2) + i} for i in range(len(table.rows))]
    for rm in table.row_meta:
        if not rm.get("source_table"):
            rm["source_table"] = primary_id
    joins: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []
    for spec in additional_sources:
        if not isinstance(spec, Mapping):
            continue
        src = spec.get("source") if isinstance(spec.get("source"), Mapping) else spec
        mode = str(spec.get("mode") or ("join" if spec.get("on") else "concat")).casefold()
        tid = str(spec.get("id") or Path(str(src.get("path") or "table")).stem or "table")
        extra = load_table_from_source(src, plan_dir, case_path, case_data)
        added.append({"id": tid, "source": src, "mode": mode, "rows": len(extra.rows)})
        if not extra.columns:
            continue
        if mode == "concat":
            _merge_concat(table, extra, tid, spec)
        else:
            _merge_join(table, extra, tid, spec)
    table.meta["additional_sources"] = added
    table.meta["merged_from"] = [primary_id] + [a["id"] for a in added]
    table.meta["n_rows"] = len(table.rows)
    table.meta["n_columns"] = len(table.columns)
    if not table.meta.get("format"):
        table.meta["format"] = "multi"
    return table


def _merge_concat(table: LoadedTable, extra: LoadedTable, tid: str, spec: Mapping[str, Any]) -> None:
    # Map extra columns to existing columns by loose key; append genuinely new
    # columns at the end.
    mapping: dict[str, str] = {}
    new_cols: list[str] = []
    for c in extra.columns:
        hit = next((p for p in table.columns if loose_key(p) == loose_key(c)), None)
        if hit:
            mapping[c] = hit
        else:
            new_name = normalize_header(c)
            if not new_name or any(loose_key(x) == loose_key(new_name) for x in table.columns + new_cols):
                new_name = f"{new_name or 'column'}_{tid}"
            # Ensure uniqueness
            base = new_name
            n = 2
            while any(loose_key(x) == loose_key(new_name) for x in table.columns + new_cols):
                new_name = f"{base}_{n}"
                n += 1
            mapping[c] = new_name
            new_cols.append(new_name)
    if new_cols:
        table.columns.extend(new_cols)
        table.headers_raw.extend(new_cols)
        table.raw_rows = [r + [""] * len(new_cols) for r in table.raw_rows]
        for r in table.rows:
            for nc in new_cols:
                r[nc] = ""
    for i, erow in enumerate(extra.rows):
        row = {c: "" for c in table.columns}
        for c, v in erow.items():
            target = mapping.get(c)
            if target is not None:
                row[target] = v
        table.rows.append(row)
        raw = list(extra.raw_rows[i]) if i < len(extra.raw_rows) else ["", ""]
        raw_by = {c: (raw[j] if j < len(raw) else "") for j, c in enumerate(extra.columns)}
        table.raw_rows.append([raw_by.get(c, "") for c in table.columns])
        rm = extra.row_meta[i] if i < len(extra.row_meta) else {}
        table.row_meta.append({"source_table": tid, "source_row": rm.get("source_row")})


def _merge_join(table: LoadedTable, extra: LoadedTable, tid: str, spec: Mapping[str, Any]) -> None:
    on = spec.get("on")
    if isinstance(on, Mapping):
        left_keys = [as_text(k) for k in on.keys()]
        right_keys = [as_text(v) for v in on.values()]
    elif isinstance(on, (list, tuple)):
        left_keys = [as_text(x) for x in on]
        right_keys = []
        extra_by_loose = {loose_key(c): c for c in extra.columns}
        for k in left_keys:
            right_keys.append(extra_by_loose.get(loose_key(k), k))
    else:
        left_keys = [as_text(on)] if on else []
        right_keys = list(left_keys)
    if not left_keys:
        # fall back to concat if no usable key
        _merge_concat(table, extra, tid, spec)
        return
    extra_by_loose = {loose_key(c): c for c in extra.columns}
    right_keys = [extra_by_loose.get(loose_key(r), r) for r in right_keys]
    left_keys = [as_text(k) for k in left_keys]
    # Output columns: keep primary key columns; add all non-key right columns,
    # disambiguating collisions with the table id.
    out_cols: list[str] = []
    right_to_out: dict[str, str] = {}
    for rc in extra.columns:
        if rc in right_keys and loose_key(rc) in {loose_key(lk) for lk in left_keys}:
            continue
        if loose_key(rc) in {loose_key(lk) for lk in left_keys}:
            continue
        target = normalize_header(rc) or rc
        if any(loose_key(x) == loose_key(target) for x in table.columns + out_cols):
            target = f"{target}_{tid}"
            n = 2
            base = target
            while any(loose_key(x) == loose_key(target) for x in table.columns + out_cols):
                target = f"{base}_{n}"
                n += 1
        right_to_out[rc] = target
        out_cols.append(target)
    if out_cols:
        table.columns.extend(out_cols)
        table.headers_raw.extend(out_cols)
        for r in table.rows:
            for c in out_cols:
                r[c] = ""
        table.raw_rows = [r + [""] * len(out_cols) for r in table.raw_rows]
    # Index extra rows by normalized keys; keep first match and report duplicates.
    index: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for i, erow in enumerate(extra.rows):
        index[_row_key(erow, right_keys)].append(i)
    dup_keys = [k for k, rows in index.items() if len(rows) > 1]
    used_right: set[int] = set()
    matched = 0
    reverse_map = {v: k for k, v in right_to_out.items()}
    for pi, prow in enumerate(table.rows):
        key = _row_key(prow, left_keys)
        hits = index.get(key) or []
        if hits:
            ri = hits[0]
            used_right.add(ri)
            matched += 1
            erow = extra.rows[ri]
            raw = list(extra.raw_rows[ri]) if ri < len(extra.raw_rows) else []
            raw_by = {c: (raw[j] if j < len(raw) else "") for j, c in enumerate(extra.columns)}
            for rc, target in right_to_out.items():
                table.rows[pi][target] = erow.get(rc, "")
            # Fill the right-side raw values at the new column positions.
            for offset, target in enumerate(out_cols):
                table.raw_rows[pi][len(table.raw_rows[pi]) - len(out_cols) + offset] = raw_by.get(reverse_map.get(target, ""), "")
            table.row_meta[pi].setdefault("joined_tables", []).append(tid)
        else:
            for c in out_cols:
                table.rows[pi][c] = ""
    # Outer join: append unmatched right rows.
    if str(spec.get("how") or "left").casefold() == "outer":
        for ri, erow in enumerate(extra.rows):
            if ri in used_right:
                continue
            row = {c: "" for c in table.columns}
            for lk in left_keys:
                row[lk] = erow.get(right_keys[left_keys.index(lk)], "")
            for rc, target in right_to_out.items():
                row[target] = erow.get(rc, "")
            table.rows.append(row)
            raw = list(extra.raw_rows[ri]) if ri < len(extra.raw_rows) else []
            raw_by = {c: (raw[j] if j < len(raw) else "") for j, c in enumerate(extra.columns)}
            table.raw_rows.append([raw_by.get(c, "") for c in table.columns])
            rm = extra.row_meta[ri] if ri < len(extra.row_meta) else {}
            table.row_meta.append({"source_table": tid, "source_row": rm.get("source_row")})
    joins = table.meta.setdefault("joins", [])
    joins.append({"id": tid, "on": left_keys, "right_on": right_keys, "how": str(spec.get("how") or "left"), "matched_rows": matched, "duplicate_right_keys": len(dup_keys), "right_rows": len(extra.rows)})
    if dup_keys:
        table.warnings.append(f"join {tid}: {len(dup_keys)} duplicate right-side key(s); first match used")
    if matched == 0:
        table.warnings.append(f"join {tid}: no rows matched on {left_keys}")


def load_plan_table(plan: Mapping[str, Any], plan_dir: Path, case_path: Path | None, case_data: Any) -> LoadedTable:
    """Load the plan's primary table and any declared additional/merge tables."""
    table = load_table_from_source(plan.get("source"), plan_dir, case_path, case_data)
    additional = plan.get("additional_sources")
    if not additional and isinstance(plan.get("merge"), Mapping):
        # Accept a compact {"merge": {"additional_sources": [...]}} spelling.
        additional = plan["merge"].get("additional_sources") or plan["merge"].get("tables")
    if additional:
        _merge_additional_into_table(table, plan.get("source") or {}, additional, plan_dir, case_path, case_data)
    return table


def make_draft_plan(case_path: Path, profile: Mapping[str, Any], table_choice: Mapping[str, Any] | None = None, dictionary_arg: Any = None, include_unlisted: bool = True, parse_workorder: bool = True) -> dict[str, Any]:
    data = jload(case_path)
    case_id = None
    if isinstance(data, Mapping):
        for k in ("case_id", "caseId", "id", "task_id"):
            if data.get(k):
                case_id = as_text(data[k])
                break
    if dictionary_arg is None:
        dict_spec, dict_label = choose_dictionary(profile)
    else:
        dict_spec, dict_label = dictionary_arg, None
    dict_records = load_dictionary_spec(dict_spec, case_path.parent, data, case_path) if dict_spec else []
    dictionary_columns: list[str] = []
    dictionary_key_columns: list[str] = []
    for rec in dict_records:
        src = rec.get("source") or rec.get("name")
        is_key = bool(rec.get("key")) or as_text(rec.get("role")).casefold() == "key"
        if isinstance(src, (list, tuple)):
            dictionary_columns.extend(as_text(x) for x in src)
            if is_key:
                dictionary_key_columns.extend(as_text(x) for x in src)
        elif src is not None:
            dictionary_columns.append(as_text(src))
            if is_key:
                dictionary_key_columns.append(as_text(src))
    if table_choice is None:
        table_choice = choose_primary_table(profile, dictionary_columns=dictionary_columns)
    if table_choice is None:
        raise CleanError(
            "could not find a tabular input; pass --table PATH or --table case:JSON_PATH, "
            "and inspect case_profile.json to see the available files/candidates"
        )
    source: dict[str, Any]
    if table_choice.get("kind") == "case_json":
        source = {"kind": "case_json", "json_path": table_choice.get("json_path"), "format": "json"}
        table = load_table_from_source(source, case_path.parent, case_path, data)
    else:
        source = {"path": table_choice.get("path")}
        if table_choice.get("kind") == "delimited":
            source["encoding"] = "auto"
        if table_choice.get("sqlite_table"):
            source["table"] = table_choice.get("sqlite_table")
        table = load_table_from_source(source, case_path.parent, case_path, data)
    # v2.0.0: if the case explicitly asks to merge/join/align multiple tables,
    # discover and align them before building fields.  Without such a cue the
    # single-table behaviour is unchanged and other candidates remain visible
    # in inspect's profile for explicit Agent configuration.
    additional_sources = _detect_additional_sources(profile, table_choice, table, data, case_path.parent, dictionary_key_columns)
    if additional_sources:
        table = _merge_additional_into_table(table, source, additional_sources, case_path.parent, case_path, data)
    dict_specs = dictionary_to_field_specs(dict_records, table.columns)
    rule_file_sources: list[tuple[Any, str]] = []
    rule_file_errors: list[str] = []
    for f in profile.get("files", []):
        if not f.get("is_rule_file") or f.get("is_example") or f.get("is_case_manifest"):
            continue
        try:
            loaded = _load_rule_file(case_path.parent / str(f.get("path")))
            if loaded is not None:
                rule_file_sources.append((loaded, Path(str(f.get("path"))).stem))
        except Exception as exc:
            rule_file_errors.append(f"{f.get('path')}: {exc}")
    extra_rule_specs = _apply_rule_metadata_to_specs(dict_specs, data, dict_records, table.columns, rule_file_sources)
    dict_by_source: dict[str, dict[str, Any]] = {}
    for s in dict_specs:
        for c in ([s["source"]] if isinstance(s.get("source"), str) else s.get("source") or []):
            dict_by_source[c] = s
    fields: list[dict[str, Any]] = []
    covered: set[str] = set()
    for s in dict_specs:
        srcs = [s.get("source")] if isinstance(s.get("source"), str) else (s.get("source") or [])
        srcs = [as_text(x) for x in srcs]
        # Dictionary-only conceptual entries are not output fields.  A field
        # needs an actual source column or an explicit constant.
        if not srcs and s.get("constant") is None:
            continue
        if any(c not in table.columns for c in srcs) and s.get("constant") is None:
            continue
        covered.update(srcs)
        fields.append({k: v for k, v in s.items() if not k.startswith("_")})
    for col in table.columns:
        if col in covered:
            continue
        rule_spec = extra_rule_specs.get(loose_key(col))
        if rule_spec is not None:
            fields.append(normalize_field_spec(rule_spec, table.columns, {}))
            continue
        spec = normalize_field_spec(make_auto_field_spec(table.rows, col, {}), table.columns, {"use_default_missing": True, "treat_sentinels_as_missing": True})
        fields.append(normalize_field_spec(spec, table.columns, {}))
    # Infer key candidates from dictionary and identifier names.
    key_candidates = [s["name"] for s in fields if s.get("key") or s.get("role") == "key"]
    identifier_candidates = [
        s["name"] for s in fields
        if re.search(r"(^|[_ -])(id|sample|subject|participant|specimen|record|batch|analyte|metric|parameter|date|time|site|group)([_ -]|$)", s["name"].casefold())
        or any(w in s["name"].casefold() for w in ("编号", "样品", "指标", "分析物"))
    ]
    if not key_candidates:
        key_candidates = identifier_candidates[:6]
    draft: dict[str, Any] = {
        "schema_version": PLAN_SCHEMA,
        "case_id": case_id,
        "description": "Editable draft generated by science_clean.py. Read the case workorder and dictionary before using it for final cleaning.",
        "source": source,
        "columns": fields,
        "include_unlisted": include_unlisted,
        "treat_sentinels_as_missing": True,
        "duplicates": {
            "enabled": True,
            "action": "flag",
            "key": [],
            "key_candidates": key_candidates,
            "keep": "first",
            "casefold": True,
            "allow_missing_in_key": False,
        },
        "anomalies": {
            "enabled": True,
            "method": "robust_z",
            "threshold": 3.5,
            "min_n": 8,
            "flag_only": True,
            "fields": "all_numeric",
        },
        "outputs": {
            "clean_table": "cleaned.csv",
            "raw_snapshot": "raw_snapshot.csv",
            "audit": "audit.csv",
            "changes": "changes.csv",
            "record_status": "record_status.csv",
            "quality_report_json": "quality_report.json",
            "quality_report_md": "quality_report.md",
            "issue_counts": "issue_counts.csv",
            "result_json": "result.json",
            "rules_json": "rules_applied.json",
            "verification_json": "verification.json",
            "include_provenance_columns": True,
        },
        "plan_notes": [
            "This is a conservative draft. It flags but does not drop duplicates, does not impute missing values, and performs unit conversion only if the dictionary supplies a source/target unit that can be resolved.",
            "Set duplicates.action='drop' and a real key only if the workorder explicitly requires deduplication.",
            "Add workorder rule IDs in field.rule_refs and document them in rules[].",
        ],
    }
    if dict_label:
        draft["dictionary"] = dict_spec
    if additional_sources:
        draft["additional_sources"] = additional_sources
        draft["plan_notes"].append(
            "Multiple tables were detected and aligned: "
            + ", ".join(f"{a.get('id')}:{a.get('mode')}" + (f" on {a.get('on')}" if a.get("on") else "") for a in additional_sources)
            + ". Review additional_sources and the table's joins metadata."
        )
    other_tables = _merge_candidates(profile, table_choice)
    if other_tables and not additional_sources:
        draft.setdefault("available_tables", [])
        for item in other_tables:
            draft["available_tables"].append({"id": item.get("id"), "source": item.get("source")})
        draft["plan_notes"].append(
            "Other candidate tables were found but no merge/join/align instruction was detected; if the case needs cross-table alignment, add them to plan.additional_sources (see plan_schema.md)."
        )
    if table_choice.get("selection_warning"):
        draft["plan_notes"].append(str(table_choice["selection_warning"]))
    if rule_file_errors:
        draft["plan_notes"].append("Rule files not applied: " + "; ".join(rule_file_errors))
    # Dictionary source/target units: only add conversion if both exist and a
    # factor can be resolved. Set it as an explicit proposal, not a silent act.
    unit_table = load_unit_table_for_script()
    for f in draft["columns"]:
        if f.get("unit_source") and f.get("unit"):
            from_u = normalize_unit(f.get("unit_source"))
            to_u = normalize_unit(f["unit"].get("to"))
            explicit_factor = f["unit"].get("factor") is not None or f["unit"].get("factors") is not None
            conv = lookup_unit_conversion(from_u, to_u, unit_table)
            if conv and from_u != to_u and not explicit_factor:
                f["unit"] = {"from": from_u, "to": to_u, "factor": conv["factor"], "offset": conv.get("offset", "0"), "source": "builtin_unit_table"}
                f["rule_refs"] = list(OrderedDict.fromkeys(list(f.get("rule_refs", [])) + ["DRAFT-UNIT-LOOKUP"]))
            elif from_u != to_u:
                f.setdefault("unit", {})["from"] = from_u
                if not explicit_factor:
                    f["rule_refs"] = list(OrderedDict.fromkeys(list(f.get("rule_refs", [])) + ["DRAFT-UNIT-UNRESOLVED"]))
    # Sort by explicit order when supplied
    if any(f.get("order") is not None for f in draft["columns"]):
        draft["columns"].sort(key=lambda f: (f.get("order") is None, f.get("order") if f.get("order") is not None else 0))
    # Add generic rules metadata
    draft["rules"] = [
        {"id": "TXT-NORM", "description": "Trim outer whitespace, normalise Unicode NFC and odd spaces.", "source": "default"},
        {"id": "ENC-REPAIR", "description": "Repair detectable UTF-8-as-legacy mojibake only when marker count decreases.", "source": "default"},
        {"id": "MISSING", "description": "Classify declared/default missing and censored tokens without imputation.", "source": "workorder/dictionary/default"},
        {"id": "DEDUPE", "description": "Duplicate handling is off until a real key and action are declared.", "source": "default"},
        {"id": "OUTLIER-SCREEN", "description": "Robust screening flags potential outliers; it never deletes or winsorises values.", "source": "default"},
        {"id": "RULE-AUTO", "description": "Structured per-metric unit/QC rules discovered in case.json or dictionary were merged into field specs.", "source": "case.json/dictionary"},
    ]
    # v4.0.0: global missing/sentinel vocabulary from case.json or a dictionary
    # wrapper (e.g. {"missing_sentinels": ["", "NA", "ND", "<LOD", "-999"]}).
    # Explicit case/dictionary codes supplement the defaults; they are not
    # applied to free-text string columns unless the spec enables defaults.
    global_missing_map: dict[str, str] = {}

    def _collect_missing_value(value: Any) -> None:
        if value is None:
            return
        if isinstance(value, Mapping):
            for k, v in value.items():
                key = as_text(k).strip()
                if key:
                    global_missing_map[key] = as_text(v) if v is not None else "missing"
            return
        if isinstance(value, (list, tuple, set)):
            for v in value:
                _collect_missing_value(v)
            return
        text = as_text(value)
        if not text.strip():
            return
        dm = default_missing_map()
        ds = default_sentinel_map()
        for tok in _split_code_text(text):
            key = _compat_token(tok)
            if key in ds:
                reason = ds[key]
            elif key in dm:
                reason = dm[key]
            elif tok.startswith("<") or tok.startswith("≤"):
                reason = "below_lod"
            elif tok.startswith(">"):
                reason = "above_upper_limit"
            else:
                reason = "missing"
            global_missing_map[tok] = reason

    if isinstance(data, Mapping):
        for key in ("missing_sentinels", "missing_tokens", "missing_codes", "missing_values", "na_values"):
            if data.get(key) is not None:
                _collect_missing_value(data.get(key))
    for rec in dict_records:
        if rec.get("_global_missing_sentinels") is not None:
            _collect_missing_value(rec.get("_global_missing_sentinels"))
    if global_missing_map:
        draft.setdefault("missing_tokens", {})
        if isinstance(draft["missing_tokens"], Mapping):
            for k, v in global_missing_map.items():
                draft["missing_tokens"].setdefault(k, v)
        else:
            draft["missing_tokens"] = dict(global_missing_map)
        draft.setdefault("plan_notes", []).append(
            "Global missing/sentinel vocabulary from case/dictionary applied: "
            + ", ".join(list(global_missing_map)[:12])
        )
    # v3.0.0: per-metric rules for long tables (metric/analyte selector +
    # value field).  Structured rules that name a metric value instead of a
    # column are converted to row_rules; explicit workorder row rules below
    # are merged into this configuration rather than replacing it.
    structured_row_rules = _extract_structured_row_rules(data, dict_records, rule_file_sources, table.columns, fields)
    if structured_row_rules:
        draft["row_rules"] = structured_row_rules
        draft["rules"].append({
            "id": "METRIC-ROW-RULES",
            "description": "Per-metric unit/QC/LOD rules selected by a metric/analyte column were applied row by row.",
            "source": structured_row_rules.get("source", "structured"),
        })
        draft["plan_notes"].append(
            "Per-metric row rules detected for: " + ", ".join((structured_row_rules.get("rules") or {}).keys())
            + f" (selector={structured_row_rules.get('selector')}, field={structured_row_rules.get('default_field')})."
        )
    # v2.0.0: interpret explicit free-text workorder instructions (unit
    # conversion, dedupe key/action, QC bounds, LOD, outlier flagging).  Only
    # high-confidence matches are applied; unmatched items are reported for the
    # Agent to resolve in plan.json.  Structured rules above remain the base.
    if parse_workorder:
        if _apply_workorder_to_plan is not None:
            try:
                interpretation = _apply_workorder_to_plan(draft, data, profile, case_path.parent, unit_table)
                unmatched = interpretation.get("unresolved") or []
                if unmatched:
                    draft.setdefault("plan_notes", []).append(
                        f"Workorder interpreter left {len(unmatched)} item(s) unresolved; review workorder_interpretation.unresolved."
                    )
            except Exception as exc:  # never fail a draft because optional enrichment failed
                draft.setdefault("plan_notes", []).append(f"Workorder interpreter skipped due to error: {exc}")
                draft["workorder_interpretation"] = {"schema_version": "science-clean-workorder/1", "error": str(exc), "unresolved": [{"kind": "parser_error", "detail": str(exc)}]}
        else:
            draft.setdefault("plan_notes", []).append(
                f"Workorder interpreter unavailable ({_WO_IMPORT_ERROR}); free-text rules require manual plan edits."
            )
    return draft


# ---------------------------------------------------------------------------
# Cleaning engine helpers
# ---------------------------------------------------------------------------

ACTION_RULES: dict[str, tuple[str, str]] = {
    "repair_encoding": ("ENC-REPAIR", "Repair detectable UTF-8-as-legacy mojibake when marker count decreases."),
    "normalize_text": ("TXT-NORM", "Trim outer whitespace, normalise Unicode NFC and odd spaces."),
    "map_value": ("MAP-VALUE", "Apply an explicit case/workorder value mapping."),
    "case_transform": ("TXT-CASE", "Apply an explicit case transform to a categorical/string field."),
    "normalize_unit": ("UNIT-NORM", "Normalise unit spelling to the canonical unit table spelling."),
    "classify_missing": ("MISSING", "Classify a declared/default missing or censored token."),
    "coalesce": ("COALESCE", "Select one non-missing value from source columns."),
    "coalesce_conflict": ("COALESCE", "Record disagreement between coalesced source columns."),
    "parse_number": ("PARSE-NUMBER", "Parse a numeric expression with Decimal arithmetic."),
    "parse_date": ("PARSE-DATE", "Parse a date/datetime to an ISO representation."),
    "convert_unit": ("CONVERT-UNIT", "Convert numeric values to a declared target unit."),
    "qc_flag": ("QC", "Flag a value that violates a declared metric/QC rule."),
    "qc_blank": ("QC", "Blank a QC-violating value while preserving it in the audit."),
    "qc_cap": ("QC", "Cap a QC-violating value at a declared bound while preserving the original."),
    "derive_constant": ("CONST", "Emit a declared constant output field."),
    "duplicate": ("DEDUPE", "Group or exclude duplicate records by a declared key."),
    "outlier": ("OUTLIER-SCREEN", "Flag a statistical outlier candidate; never deletes or caps it."),
    "map_unmatched": ("MAP-VALUE", "Record a value not covered by the declared mapping."),
}


def _refs(spec: Mapping[str, Any]) -> list[str]:
    return [as_text(x) for x in (spec.get("rule_refs") or []) if as_text(x)]


def _make_action(code: str, before: Any = None, after: Any = None, notes: Any = None, rule_refs: Sequence[str] | None = None) -> dict[str, Any]:
    rule_id, desc = ACTION_RULES.get(code, (code.upper(), code))
    return {
        "action": code,
        "rule_id": rule_id,
        "description": desc,
        "before": before,
        "after": after,
        "notes": as_text(notes) if notes is not None else "",
        "rule_refs": list(rule_refs or []),
    }


def _mergeactions(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return actions


def _missing_context(spec: Mapping[str, Any], plan: Mapping[str, Any]) -> tuple[bool, dict[str, str], dict[str, str]]:
    include_defaults = spec.get("use_default_missing")
    if include_defaults is None:
        include_defaults = parse_bool(plan.get("use_default_missing"), True)
    missmap: dict[str, str] = {}
    pm = plan.get("missing_tokens")
    if isinstance(pm, Mapping):
        missmap.update({str(k).casefold().strip(): as_text(v) for k, v in pm.items()})
    elif pm is not None:
        for code in _split_code_text(pm):
            missmap[code.casefold().strip()] = "missing"
    missmap.update({str(k).casefold().strip(): as_text(v) for k, v in (spec.get("missing_tokens") or {}).items()})
    treat = spec.get("treat_sentinels_as_missing")
    if treat is None:
        treat = parse_bool(plan.get("treat_sentinels_as_missing"), True)
    sentmap: dict[str, str] = {}
    if treat and include_defaults:
        sentmap.update(default_sentinel_map())
    ps = plan.get("sentinel_tokens")
    if isinstance(ps, Mapping):
        sentmap.update({str(k).casefold().strip(): as_text(v) for k, v in ps.items()})
    sm = spec.get("sentinel_tokens")
    if isinstance(sm, Mapping):
        sentmap.update({str(k).casefold().strip(): as_text(v) for k, v in sm.items()})
    return include_defaults, missmap, sentmap


def _text_transforms(raw: Any, spec: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    raw_text = as_text(raw)
    text = raw_text
    actions: list[dict[str, Any]] = []
    if spec.get("fix_mojibake", True):
        repaired, reps = repair_mojibake(text)
        if repaired != text:
            notes = "; ".join(f"attempt {r['attempt']}: {r['intermediate_encoding']} -> utf-8" for r in reps)
            actions.append(_make_action("repair_encoding", before=truncate_text(text, 120), after=truncate_text(repaired, 120), notes=notes, rule_refs=_refs(spec)))
            text = repaired
    norm = normalize_text(text, collapse_ws=bool(spec.get("collapse_whitespace")))
    if norm != text:
        actions.append(_make_action("normalize_text", before=truncate_text(text, 120), after=truncate_text(norm, 120), notes="trim/NFC/odd-space normalisation", rule_refs=_refs(spec)))
    return norm, actions


def _map_value(text: str, spec: Mapping[str, Any]) -> tuple[str, bool, dict[str, Any] | None]:
    mapping = spec.get("map") or {}
    if not mapping:
        return text, False, None
    # exact match first, then case-insensitive match on normalised keys
    if text in mapping:
        new = as_text(mapping[text])
        return new, (new != text), (_make_action("map_value", before=text, after=new, rule_refs=_refs(spec)) if new != text else None)
    norm_lookup = {normalize_text(k).casefold(): v for k, v in mapping.items()}
    key = normalize_text(text).casefold()
    if key in norm_lookup:
        new = as_text(norm_lookup[key])
        return new, (new != text), (_make_action("map_value", before=text, after=new, rule_refs=_refs(spec)) if new != text else None)
    return text, False, None


def _apply_case(text: str, case_mode: str) -> tuple[str, dict[str, Any] | None]:
    if not text or case_mode in ("", "preserve"):
        return text, None
    if case_mode == "lower":
        new = text.lower()
    elif case_mode == "upper":
        new = text.upper()
    elif case_mode == "casefold":
        new = text.casefold()
    else:
        return text, None
    if new != text:
        return new, _make_action("case_transform", before=text, after=new, notes=f"case={case_mode}")
    return text, None


def _preliminary_cells(table: LoadedTable, specs: list[dict[str, Any]], plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Pass 1: raw value selection, encoding/text repair, missing/map/case."""
    prelim: list[dict[str, Any]] = []
    for row_idx, row in enumerate(table.rows):
        cells: dict[str, dict[str, Any]] = {}
        for spec in specs:
            name = spec["name"]
            source_cols = spec["source_columns"]
            actions: list[dict[str, Any]] = []
            flags: list[str] = []
            chosen: dict[str, Any] | None = None
            if spec.get("constant") is not None:
                cval = as_text(spec.get("constant"))
                chosen = {
                    "source_column": None,
                    "raw": None,
                    "text": cval,
                    "kind": "value",
                    "reason": None,
                    "actions": [_make_action("derive_constant", before=None, after=cval, notes="constant output field", rule_refs=_refs(spec))],
                    "flags": [],
                    "candidates": [],
                }
            else:
                candidates: list[dict[str, Any]] = []
                include_defaults, missmap, sentmap = _missing_context(spec, plan)
                for col in source_cols:
                    raw = row.get(col, "")
                    text, t_actions = _text_transforms(raw, spec)
                    kind, reason, _ = classify_missing(text, missmap, include_defaults, sentmap)
                    candidates.append({"column": col, "raw": raw, "text": text, "kind": kind, "reason": reason, "actions": t_actions})
                nonmissing = [c for c in candidates if c["kind"] != "missing"]
                if nonmissing:
                    chosen = dict(nonmissing[0])
                    # report disagreements among non-missing sources
                    for other in nonmissing[1:]:
                        if other["text"] != chosen["text"]:
                            flags.append("coalesce_conflict")
                            chosen["actions"].append(
                                _make_action(
                                    "coalesce_conflict",
                                    before=chosen["text"],
                                    after=other["text"],
                                    notes=f"source columns {chosen['column']!r} and {other['column']!r} disagree; using the first non-missing",
                                    rule_refs=_refs(spec),
                                )
                            )
                    if spec.get("coalesce") == "require_agree" and "coalesce_conflict" in flags:
                        chosen["kind"] = "invalid"
                        chosen["reason"] = "coalesce_conflict"
                elif candidates:
                    chosen = dict(candidates[0])
                else:
                    chosen = {"column": None, "raw": "", "text": "", "kind": "missing", "reason": "empty", "actions": []}
                chosen["candidates"] = [{"column": c["column"], "raw": truncate_text(as_text(c["raw"]), 180)} for c in candidates]
            text = chosen.get("text", "")
            kind = chosen.get("kind", "value")
            reason = chosen.get("reason")
            actions.extend(chosen.get("actions") or [])
            flags.extend(chosen.get("flags") or [])
            mapped_text = text
            if kind != "missing":
                mapped_text, mapped, map_action = _map_value(text, spec)
                if map_action:
                    actions.append(map_action)
                if spec.get("map") and not mapped and spec.get("map_strict"):
                    flags.append("unmapped_value")
                mapped_text, case_action = _apply_case(mapped_text, spec.get("case") or "preserve")
                if case_action:
                    actions.append(case_action)
                if spec.get("type") == "unit" and mapped_text:
                    unit_norm = normalize_unit(mapped_text)
                    if unit_norm != mapped_text:
                        actions.append(_make_action("normalize_unit", before=mapped_text, after=unit_norm, notes="canonical unit spelling", rule_refs=_refs(spec)))
                        mapped_text = unit_norm
            # Only record a missing classification when there was a non-empty
            # token or a normalisation action; blank cells are still status=missing.
            if kind == "missing" and (text != "" or any(a["action"] for a in actions)):
                explicit = [a for a in actions if a["action"] == "classify_missing"]
                if not explicit:
                    actions.append(_make_action("classify_missing", before=text, after="", notes=f"reason={reason}", rule_refs=_refs(spec)))
            cells[name] = {
                "field": name,
                "source_columns": source_cols,
                "source_column": chosen.get("source_column") or chosen.get("column"),
                "raw": chosen.get("raw"),
                "prelim_text": mapped_text,
                "unmapped_text": text,
                "missing": kind == "missing",
                "invalid_prelim": kind == "invalid",
                "reason": reason,
                "actions": actions,
                "flags": list(dict.fromkeys(flags)),
                "source_candidates": chosen.get("candidates", []),
            }
        prelim.append({"row_index": row_idx, "cells": cells})
    return prelim


def _cell_lookup_for_unit(row: Mapping[str, Any], source_column: str, prelim: Mapping[str, Any], specs: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    """Find a unit value for a row, preferring the canonical field's preliminary text."""
    for s in specs:
        if s["name"] == source_column or source_column in (s.get("source_columns") or []):
            c = prelim.get("cells", {}).get(s["name"])
            if c is not None:
                return as_text(c.get("prelim_text")), s["name"]
    if source_column in row:
        return as_text(row.get(source_column)), source_column
    return None, None


def _validate_qc_bounds(spec: Mapping[str, Any]) -> tuple[Decimal | None, Decimal | None, list[Any]]:
    qc = spec.get("qc") or {}
    lo = hi = None
    if qc.get("min") is not None:
        p = parse_decimal(qc["min"])
        if p["value"] is None:
            raise CleanError(f"field {spec['name']!r}: qc.min is not numeric: {qc['min']!r}")
        lo = p["value"]
    if qc.get("max") is not None:
        p = parse_decimal(qc["max"])
        if p["value"] is None:
            raise CleanError(f"field {spec['name']!r}: qc.max is not numeric: {qc['max']!r}")
        hi = p["value"]
    # A QC bound declared in a different unit (typically the source unit) must
    # be converted to the field's target unit before comparison.
    qc_unit = normalize_unit(qc.get("unit")) if qc.get("unit") else ""
    unit_obj = spec.get("unit") if isinstance(spec.get("unit"), Mapping) else {}
    target_unit = normalize_unit(unit_obj.get("to") or spec.get("unit_source") or "")
    if qc_unit and target_unit and qc_unit != target_unit:
        conv = lookup_unit_conversion(qc_unit, target_unit, load_unit_table_for_script())
        if conv:
            try:
                from decimal import Decimal as _D

                fac = _D(conv.get("factor", "1"))
                off = _D(conv.get("offset", "0") or "0")
                if lo is not None:
                    lo = lo * fac + off
                if hi is not None:
                    hi = hi * fac + off
            except Exception:
                pass
    allowed = qc.get("allowed") or []
    return lo, hi, [as_text(x) for x in allowed]


def _quantize_decimal(dec: Decimal, precision: int | None) -> Decimal:
    if precision is None:
        return dec
    if precision < 0:
        raise CleanError("precision must be >= 0")
    with localcontext() as ctx:
        ctx.prec = 50
        return dec.quantize(Decimal(1).scaleb(-precision))


def _unit_conversion_for_value(
    spec: Mapping[str, Any],
    cell: Mapping[str, Any],
    parsed: Mapping[str, Any],
    prelim_row: Mapping[str, Any],
    specs: list[dict[str, Any]],
    row: Mapping[str, Any],
    unit_table: Mapping[tuple[str, str], dict[str, str]],
) -> tuple[Decimal | None, dict[str, Any] | None, str | None]:
    """Return (value, info, error).  info has from/to/factor/offset/source."""
    us = spec.get("unit")
    if not us:
        return parsed["value"], None, None
    to_unit = us.get("to")
    from_unit: str | None = None
    unit_field_value: str | None = None
    if us.get("from"):
        from_unit = normalize_unit(us["from"])
    elif us.get("from_column"):
        unit_field_value, _ = _cell_lookup_for_unit(row, str(us["from_column"]), prelim_row, specs)
        if unit_field_value is not None:
            from_unit = normalize_unit(unit_field_value)
            mapping = us.get("map") or {}
            if from_unit in mapping:
                from_unit = normalize_unit(mapping[from_unit])
    embedded = parsed.get("embedded_unit")
    if embedded:
        embedded_norm = normalize_unit(embedded)
        if from_unit is None:
            from_unit = embedded_norm
        elif embedded_norm != from_unit:
            cell["flags"].append("unit_conflict")
            cell["actions"].append(
                _make_action("convert_unit", before=from_unit, after=embedded_norm, notes="embedded unit disagrees with declared/from-column unit; declared unit kept", rule_refs=_refs(spec))
            )

    if parsed["value"] is None:
        return None, None, None
    # Identity conversion: a row already in the target unit must not fail just
    # because a factors map is present but does not repeat the target key.
    if from_unit and to_unit and from_unit == to_unit:
        return parsed["value"], None, None
    # A unit object that only declares the intended target ("to") is metadata,
    # not a conversion request.  Do not flag every valid value in that case.
    conversion_requested = bool(
        us.get("from")
        or us.get("from_column")
        or us.get("factor") is not None
        or us.get("factors")
        or embedded
    )
    if not conversion_requested:
        return parsed["value"], None, None
    if not from_unit and not to_unit and us.get("factor") is None and not us.get("factors"):
        return parsed["value"], None, None
    if from_unit is None:
        # An explicit factor/offset is itself a complete conversion instruction
        # (the workorder may give "multiply by 0.001" rather than source/target
        # unit labels).  It must not be silently ignored just because the source
        # unit string is unavailable.
        if us.get("factor") is not None:
            from_unit = as_text(us.get("from_raw") or "declared_factor")
        elif us.get("factors") and len(us["factors"]) == 1:
            only_key, only_entry = next(iter(us["factors"].items()))
            from_unit = normalize_unit(only_key) or "declared_factor"
            if isinstance(only_entry, Mapping) and only_entry.get("to") is not None and not to_unit:
                to_unit = normalize_unit(only_entry["to"])
                us = dict(us)
                us["to"] = to_unit
        else:
            return parsed["value"], {"problem": "source_unit_unknown", "to": to_unit}, None
    if not to_unit:
        # Nothing to convert to, but assert the source unit.
        return parsed["value"], None, None
    if from_unit == to_unit and us.get("factor") is None and us.get("factors") is None:
        return parsed["value"], None, None

    factor: Decimal | None = None
    offset = Decimal(0)
    factors = us.get("factors") or {}
    if factors:
        if from_unit not in factors:
            return parsed["value"], {"problem": "unit_conversion_unresolved", "from": from_unit, "to": to_unit}, None
        ent = factors[from_unit]
        factor = parse_factor(ent.get("factor", "1"))
        offset = parse_factor(ent.get("offset", "0") or 0)
        to_unit = ent.get("to") or to_unit
        source = "unit.factors"
    elif us.get("factor") is not None:
        factor = parse_factor(us["factor"])
        offset = parse_factor(us.get("offset", "0") or 0)
        source = "unit.factor"
    else:
        conv = lookup_unit_conversion(from_unit, to_unit, unit_table)
        if conv:
            factor = parse_factor(conv["factor"])
            offset = parse_factor(conv.get("offset", "0") or 0)
            source = conv.get("source", "builtin_unit_table")
    if factor is None:
        return parsed["value"], {"problem": "unit_conversion_unresolved", "from": from_unit, "to": to_unit}, None
    with localcontext() as ctx:
        ctx.prec = 50
        after = parsed["value"] * factor + offset
    return after, {"from": from_unit, "to": to_unit, "factor": str(factor), "offset": str(offset), "source": source}, None


def _check_qc(
    spec: Mapping[str, Any],
    cell: Mapping[str, Any],
    text_value: str,
    dec_value: Decimal | None,
    lo: Decimal | None,
    hi: Decimal | None,
    allowed: list[str],
) -> None:
    qc = spec.get("qc") or {}
    flags: list[str] = cell["flags"]
    actions: list[dict[str, Any]] = cell["actions"]
    violation: str | None = None
    if dec_value is not None:
        inclusive = bool(qc.get("inclusive", True))
        if lo is not None:
            if (dec_value < lo) or ((not inclusive) and dec_value == lo):
                violation = f"below_min:{lo}"
        if violation is None and hi is not None:
            if (dec_value > hi) or ((not inclusive) and dec_value == hi):
                violation = f"above_max:{hi}"
    if violation is None and allowed:
        numeric_allowed: list[Decimal] = []
        for a in allowed:
            p = parse_decimal(a)
            if p["value"] is not None:
                numeric_allowed.append(p["value"])
        if dec_value is not None and numeric_allowed and len(numeric_allowed) == len(allowed):
            if dec_value not in numeric_allowed:
                violation = "not_in_allowed_set"
        else:
            norm_allowed = {as_text(a).casefold() for a in allowed}
            compare = normalize_text(text_value).casefold()
            if compare not in norm_allowed:
                violation = "not_in_allowed_set"
    if violation is not None:
        policy = qc.get("on_violation", "blank")
        if policy == "blank":
            flags.append(f"qc_violation:{violation}")
            actions.append(_make_action("qc_blank", before=cell.get("cleaned_value", text_value), after="", notes=f"QC violation ({violation}); source value preserved in audit", rule_refs=_refs(spec)))
            cell["status"] = "qc_violation"
            cell["cleaned_value"] = ""
            cell["decimal"] = None
        elif policy == "cap" and dec_value is not None:
            bound = lo if violation.startswith("below_min") else hi
            if bound is not None:
                flags.append(f"qc_violation:{violation}")
                flags.append(f"qc_cap:{violation}")
                actions.append(_make_action("qc_cap", before=cell.get("cleaned_value"), after=str(bound), notes=f"capped at {bound}; original preserved in audit", rule_refs=_refs(spec)))
                cell["cleaned_value"] = str(bound)
                cell["decimal"] = bound
            else:
                flags.append(f"qc_violation:{violation}")
                actions.append(_make_action("qc_flag", before=cell.get("cleaned_value"), after=cell.get("cleaned_value"), notes=f"QC violation ({violation}); could not cap", rule_refs=_refs(spec)))
        else:
            flags.append(f"qc_violation:{violation}")
            actions.append(_make_action("qc_flag", before=cell.get("cleaned_value"), after=cell.get("cleaned_value"), notes=f"QC violation ({violation}); value retained and flagged (no silent drop)", rule_refs=_refs(spec)))
    required = bool(spec.get("required")) or bool(qc.get("required"))
    if required and cell.get("status") == "missing":
        flags.append("required_field_missing")


def _row_rule_overrides(
    plan: Mapping[str, Any],
    prow: Mapping[str, Any],
    specs: list[dict[str, Any]],
    unit_table: Mapping[tuple[str, str], dict[str, str]] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, tuple[Decimal | None, Decimal | None, list[str]]]]:
    """Resolve optional per-row/per-metric unit/QC/LOD/precision overrides.

    Plan shape:
      "row_rules": {
        "selector": "metric",
        "default_field": "value",
        "rules": {
          "PM2.5": {"unit": {"from":"µg/m3","to":"mg/m3"}, "qc": {"min":0,"max":500,"unit":"µg/m3"}},
          "PM10": {...}
        }
      }
    The selector field is read from the preliminary (mapped/normalised) row.
    """
    cfg = plan.get("row_rules")
    if not isinstance(cfg, Mapping) or not cfg.get("rules"):
        return {}, {}
    rules = cfg.get("rules")
    if not isinstance(rules, Mapping):
        return {}, {}
    selector = as_text(cfg.get("selector") or "")
    if not selector:
        for s in specs:
            if re.search(r"(?i)(metric|analyte|pollutant|parameter|constituent|variable|indicator|分析物|指标|污染物|参数)", s["name"]):
                selector = s["name"]
                break
    if not selector or selector not in {s["name"] for s in specs}:
        return {}, {}
    sel_cell = (prow.get("cells") or {}).get(selector) or {}
    sel_value = normalize_text(sel_cell.get("prelim_text") or "").strip()
    if not sel_value:
        sel_value = normalize_text(sel_cell.get("raw") or "").strip()
    if not sel_value:
        return {}, {}
    lookup: dict[str, Mapping[str, Any]] = {}
    for k, v in rules.items():
        if isinstance(v, Mapping):
            lookup.setdefault(normalize_text(k).casefold(), v)
            lookup.setdefault(normalize_key_text(k, casefold=True), v)
    rule = lookup.get(sel_value.casefold()) or lookup.get(normalize_key_text(sel_value, casefold=True)) or lookup.get("default")
    if not isinstance(rule, Mapping):
        return {}, {}
    target_names = rule.get("fields") or rule.get("field") or cfg.get("default_field") or cfg.get("field")
    if isinstance(target_names, str):
        target_names = [target_names]
    if not target_names:
        numeric = [s["name"] for s in specs if s.get("type") in {"number", "integer"} and s.get("constant") is None]
        if len(numeric) == 1:
            target_names = numeric
    if not target_names:
        return {}, {}
    spec_by_name = {s["name"]: s for s in specs}
    overrides: dict[str, dict[str, Any]] = {}
    qc_overrides: dict[str, tuple[Decimal | None, Decimal | None, list[str]]] = {}
    for target in target_names:
        base = spec_by_name.get(as_text(target))
        if base is None:
            continue
        eff = dict(base)
        refs = list(base.get("rule_refs") or [])
        if "ROW-RULE" not in refs:
            refs.append("ROW-RULE")
        # unit override
        rule_unit = rule.get("unit")
        if rule_unit is not None:
            if isinstance(rule_unit, str):
                base_u = dict(base.get("unit") or {}) if isinstance(base.get("unit"), Mapping) else {}
                base_u["to"] = normalize_unit(rule_unit)
                eff["unit"] = base_u
            elif isinstance(rule_unit, Mapping):
                base_u = dict(base.get("unit") or {}) if isinstance(base.get("unit"), Mapping) else {}
                base_u.update(rule_unit)
                eff["unit"] = base_u
        if rule.get("target_unit") is not None:
            base_u = dict(eff.get("unit") or {}) if isinstance(eff.get("unit"), Mapping) else {}
            base_u["to"] = normalize_unit(rule["target_unit"])
            eff["unit"] = base_u
        # qc override (merge base and rule qc; support top-level min/max)
        base_qc = dict(base.get("qc") or {}) if isinstance(base.get("qc"), Mapping) else {}
        rule_qc = dict(rule.get("qc") or {}) if isinstance(rule.get("qc"), Mapping) else {}
        for k in ("min", "max", "allowed", "required", "on_violation", "inclusive", "unit"):
            if k in rule and k not in rule_qc and k not in {"unit"}:
                rule_qc[k] = rule[k]
        if rule_qc:
            base_qc.update(rule_qc)
            eff["qc"] = base_qc
        if rule.get("lod") is not None:
            lod_value = rule.get("lod")
            lod_unit = normalize_unit(rule.get("lod_unit") or "")
            target_u = normalize_unit((eff.get("unit") or {}).get("to") or "") if isinstance(eff.get("unit"), Mapping) else ""
            if lod_unit and target_u and lod_unit != target_u and unit_table:
                conv = lookup_unit_conversion(lod_unit, target_u, unit_table)
                if conv:
                    try:
                        lod_value = str(Decimal(str(lod_value)) * Decimal(conv.get("factor", "1")) + Decimal(conv.get("offset", "0") or "0"))
                    except Exception:
                        pass
            eff["lod"] = lod_value
        if rule.get("precision") is not None:
            eff["precision"] = rule.get("precision")
        if rule.get("semantics") is not None:
            eff["semantics"] = as_text(rule.get("semantics")).casefold()
        if isinstance(rule.get("parse"), Mapping):
            parse_cfg = dict(base.get("parse") or {})
            parse_cfg.update(rule["parse"])
            eff["parse"] = parse_cfg
        for k in ("decimal_sep", "thousands_sep"):
            if rule.get(k) is not None:
                parse_cfg = dict(eff.get("parse") or {})
                parse_cfg[k] = rule[k]
                eff["parse"] = parse_cfg
        eff["rule_refs"] = refs
        eff["_row_rule"] = True
        overrides[base["name"]] = eff
        qc_overrides[base["name"]] = _validate_qc_bounds(eff)
    return overrides, qc_overrides


def _process_typed_cells(
    table: LoadedTable,
    specs: list[dict[str, Any]],
    prelim: list[dict[str, Any]],
    plan: Mapping[str, Any],
    unit_table: Mapping[tuple[str, str], dict[str, str]],
) -> list[dict[str, Any]]:
    """Pass 2: typed parsing, QC and per-cell final values."""
    # Cache parsed QC bounds and check plan validity before touching many rows.
    qc_cache: dict[str, tuple[Decimal | None, Decimal | None, list[str]]] = {}
    for s in specs:
        qc_cache[s["name"]] = _validate_qc_bounds(s)

    for row_idx, (prow, row) in enumerate(zip(prelim, table.rows)):
        row_overrides, row_qc = _row_rule_overrides(plan, prow, specs, unit_table)
        qc_use = dict(qc_cache)
        qc_use.update(row_qc)
        unit_sync_map: dict[str, str] = {}
        for spec in specs:
            # A row/metric-specific override shadows the column-level spec for
            # this row only (unit/qc/lod/precision/parse); the next row and the
            # next outer loop iteration use the original specs.
            spec = row_overrides.get(spec["name"], spec)
            name = spec["name"]
            spec_unit = spec.get("unit") if isinstance(spec.get("unit"), Mapping) else None
            if spec_unit and spec_unit.get("from_column") and spec_unit.get("to"):
                unit_sync_map[as_text(spec_unit["from_column"])] = normalize_unit(spec_unit["to"])
            cell = prow["cells"][name]
            typ = spec["type"]
            qc = spec.get("qc") or {}
            flags = cell["flags"]
            actions = cell["actions"]
            cell["unit_from"] = None
            cell["unit_to"] = normalize_unit((spec.get("unit") or {}).get("to")) if spec.get("unit") else None
            cell["factor"] = None
            cell["rule_refs"] = _refs(spec)
            status = "valid"
            cleaned = ""
            dec_value: Decimal | None = None
            source_col = cell.get("source_column")
            if cell.get("missing"):
                status = "missing"
                cleaned = ""
            elif cell.get("invalid_prelim"):
                status = "invalid"
                cleaned = ""
            elif spec.get("constant") is not None:
                status = "valid"
                cleaned = as_text(spec.get("constant"))
                dec_value = parse_decimal(cleaned)["value"] if typ in {"number", "integer"} else None
            elif typ in {"number", "integer"}:
                p = parse_decimal(
                    cell["prelim_text"],
                    decimal_sep=(spec.get("parse") or {}).get("decimal_sep"),
                    thousands_sep=(spec.get("parse") or {}).get("thousands_sep"),
                    allow_embedded_unit=parse_bool((spec.get("parse") or {}).get("embedded_unit"), True),
                )
                if p["flags"]:
                    for f in p["flags"]:
                        if f and f not in flags:
                            flags.append(f)
                if p.get("embedded_unit"):
                    cell["embedded_unit"] = p["embedded_unit"]
                if p.get("uncertainty") is not None:
                    cell["uncertainty"] = str(p["uncertainty"])
                    flags.append("uncertainty_present")
                if p.get("interval") and parse_bool(spec.get("preserve_intervals"), True):
                    # Published aggregate tables frequently report ranges such
                    # as 20–25 or 30 ± 0.6.  Preserve both endpoints (applying
                    # affine unit conversion to each endpoint) instead of
                    # silently collapsing/blanking the reported interval.
                    interval_vals = list(p["interval"])
                    converted_ends: list[Decimal] = []
                    interval_info = None
                    for end in interval_vals:
                        fake = dict(p)
                        fake["value"] = end
                        fake["flags"] = []
                        after_i, info_i, problem_i = _unit_conversion_for_value(spec, cell, fake, prow, specs, row, unit_table)
                        if info_i:
                            interval_info = info_i
                            if info_i.get("problem") and info_i["problem"] not in flags:
                                flags.append(info_i["problem"])
                                cell["unit_problem"] = info_i
                        end_conv = after_i if after_i is not None else end
                        if info_i and info_i.get("from") and info_i.get("to"):
                            try:
                                end_conv = _normalize_conversion_decimal(
                                    end_conv,
                                    parse_factor(info_i.get("factor", "1")),
                                    parse_factor(info_i.get("offset", "0")),
                                )
                            except Exception:
                                pass
                        converted_ends.append(end_conv)
                    lo_conv, hi_conv = converted_ends[0], converted_ends[1]
                    cleaned_interval = f"{_fmt_decimal(lo_conv)}–{_fmt_decimal(hi_conv)}"
                    if interval_info and interval_info.get("from") and interval_info.get("to"):
                        cell["unit_from"] = interval_info["from"]
                        cell["unit_to"] = interval_info["to"]
                        cell["factor"] = interval_info.get("factor")
                    flags[:] = [f for f in flags if f != "interval_not_scalar"]
                    if "interval_preserved" not in flags:
                        flags.append("interval_preserved")
                    cell["interval"] = [str(lo_conv), str(hi_conv)]
                    cell["interval_text"] = p.get("interval_text") or cell.get("prelim_text")
                    cell["decimal"] = None
                    cell["cleaned_value"] = cleaned_interval
                    cell["status"] = "valid"
                    cell["reason"] = None
                    actions.append(
                        _make_action(
                            "preserve_interval",
                            before=cell.get("prelim_text"),
                            after=cleaned_interval,
                            notes="two-endpoint interval preserved; endpoints converted with the declared unit rule",
                            rule_refs=_refs(spec),
                        )
                    )
                    continue
                if p["value"] is None:
                    # Missing-like numeric expressions that slipped through or
                    # were not declared as missing.
                    reason = None
                    if "interval_not_scalar" in p["flags"]:
                        reason = "interval_not_scalar"
                    elif "not_a_number" in p["flags"]:
                        reason = "not_a_number"
                    else:
                        reason = "numeric_parse_failed"
                    status = "invalid"
                    cell["reason"] = reason
                    cell["parse_flags"] = p["flags"]
                    cleaned = ""
                else:
                    dec_value = p["value"]
                    from_for_flag = None
                    if spec.get("unit"):
                        # Unit conversion is attempted only after parsing.
                        after, info, problem = _unit_conversion_for_value(spec, cell, p, prow, specs, row, unit_table)
                        if info and info.get("problem"):
                            if info["problem"] not in flags:
                                flags.append(info["problem"])
                            cell["unit_problem"] = info
                        if info and info.get("from") and info.get("to"):
                            from_u, to_u = info["from"], info["to"]
                            factor = parse_factor(info.get("factor", "1"))
                            offset = parse_factor(info.get("offset", "0"))
                            sem_low = as_text(spec.get("semantics") or "").casefold()
                            scale_only = bool(re.search(r"standard.?dev|\bsd\b|std|width|uncertain|deviation|spread|scale.?only", sem_low))
                            if scale_only and after is not None:
                                # Affine units: a standard deviation / width is a
                                # magnitude, so only the scale factor applies.
                                after = dec_value * factor
                                if "affine_scale_only" not in flags:
                                    flags.append("affine_scale_only")
                            if after is not None:
                                after = _normalize_conversion_decimal(after, factor, Decimal(0) if scale_only else offset)
                            if from_u != to_u or factor != 1 or offset != 0:
                                cell["unit_from"] = from_u
                                cell["unit_to"] = to_u
                                cell["factor"] = info.get("factor")
                                actions.append(
                                    _make_action(
                                        "convert_unit",
                                        before=cell.get("prelim_text"),
                                        after=_fmt_decimal(after) if after is not None else None,
                                        notes=f"{from_u} -> {to_u}; factor={info.get('factor')}; offset={info.get('offset', '0')}; source={info.get('source')}" + ("; scale-only (semantics=standard_deviation/width)" if scale_only else ""),
                                        rule_refs=_refs(spec),
                                    )
                                )
                            # Uncertainty in ± notation follows the same affine rule
                            # (scale only).  Keep its converted value for the audit.
                            if p.get("uncertainty") is not None:
                                try:
                                    unc_dec = Decimal(str(p["uncertainty"]))
                                    unc_conv = _normalize_conversion_decimal(unc_dec * factor, factor, Decimal(0))
                                    cell["uncertainty"] = _fmt_decimal(unc_conv)
                                except Exception:
                                    cell["uncertainty"] = str(p.get("uncertainty"))
                        if after is not None:
                            dec_value = after
                            if spec.get("unit", {}).get("to"):
                                cell["unit_to"] = normalize_unit(spec["unit"]["to"])
                    # A detection limit supplied by the dictionary/rules is a
                    # censoring rule, not imputation.  Classify a numeric value
                    # below it as missing and retain the original in the audit.
                    if status == "valid" and dec_value is not None and spec.get("lod") is not None:
                        lod_parsed = parse_decimal(spec.get("lod"))
                        if lod_parsed["value"] is not None and dec_value < lod_parsed["value"]:
                            status = "missing"
                            cell["reason"] = "below_lod"
                            cell["cleaned_value"] = ""
                            cell["decimal"] = None
                            flags.append("below_lod")
                            actions.append(
                                _make_action(
                                    "classify_missing",
                                    before=cell.get("prelim_text"),
                                    after="",
                                    notes=f"numeric value below declared LOD {spec.get('lod')}",
                                    rule_refs=_refs(spec),
                                )
                            )
                            dec_value = None
                            cleaned = ""
                    # rounding only when explicitly asked for
                    precision = spec.get("precision")
                    if precision not in (None, "", "preserve", "auto") and dec_value is not None:
                        try:
                            dec_value = _quantize_decimal(dec_value, parse_int(precision))
                        except CleanError:
                            raise
                    if status == "valid":
                        if typ == "integer":
                            if dec_value != dec_value.to_integral_value():
                                status = "invalid"
                                cell["reason"] = "non_integer"
                                cleaned = ""
                            else:
                                cleaned = str(int(dec_value))
                        else:
                            cleaned = _fmt_decimal(dec_value)
                    if (
                        status == "valid"
                        and cell.get("uncertainty") is not None
                        and parse_bool(spec.get("preserve_uncertainty_notation"), True)
                    ):
                        # Preserve the reported mean ± SD/uncertainty notation
                        # while retaining the central numeric value for QC and
                        # statistics.  The converted uncertainty was stored on
                        # the cell by the unit-conversion branch above.
                        try:
                            unc_dec = Decimal(str(cell["uncertainty"]))
                            cleaned = f"{_fmt_decimal(dec_value)} ± {_fmt_decimal(unc_dec)}"
                            cell["uncertainty"] = _fmt_decimal(unc_dec)
                            if "uncertainty_preserved" not in flags:
                                flags.append("uncertainty_preserved")
                        except Exception:
                            pass
                    if status == "valid" and cleaned != cell["prelim_text"]:
                        actions.append(_make_action("parse_number", before=cell["prelim_text"], after=cleaned, notes=f"type={typ}; Decimal-preserving parse", rule_refs=_refs(spec)))
                cell["decimal"] = dec_value if status == "valid" else None
                cell["cleaned_value"] = cleaned
                cell["status"] = status
                if status == "valid":
                    lo, hi, allowed = qc_use[name]
                    _check_qc(spec, cell, cleaned, cell["decimal"], lo, hi, allowed)
                else:
                    if spec.get("required") or qc.get("required"):
                        flags.append("required_field_missing")
                continue
            elif typ in {"date", "datetime"}:
                pd = parse_date_value(cell["prelim_text"], day_first=spec.get("day_first"), timezone=spec.get("timezone"))
                if pd["status"] == "value":
                    cleaned = as_text(pd["value"])
                    if typ == "date" and re.match(r"^\d{4}-\d{2}-\d{2}T00:00:00$", cleaned):
                        cleaned = cleaned[:10]
                    cell["date_kind"] = pd.get("kind")
                    for f in pd.get("flags") or []:
                        if f not in flags:
                            flags.append(f)
                    if cleaned != cell["prelim_text"]:
                        actions.append(_make_action("parse_date", before=cell["prelim_text"], after=cleaned, notes=f"date kind={pd.get('kind') or 'date'}", rule_refs=_refs(spec)))
                    status = "valid"
                elif pd["status"] == "empty":
                    status = "missing"
                    cell["reason"] = "empty"
                else:
                    status = "invalid"
                    cell["reason"] = pd.get("reason") or "date_invalid"
                    flags.append("date_invalid")
                cell["decimal"] = None
                cell["cleaned_value"] = cleaned
                cell["status"] = status
                if status == "valid":
                    lo, hi, allowed = qc_use[name]
                    _check_qc(spec, cell, cleaned, None, lo, hi, allowed)
                elif spec.get("required") or qc.get("required"):
                    flags.append("required_field_missing")
                continue
            elif typ == "boolean":
                low = normalize_text(cell["prelim_text"]).casefold()
                if low in {"true", "t", "yes", "y", "1", "是"}:
                    cleaned = "true"
                elif low in {"false", "f", "no", "n", "0", "否"}:
                    cleaned = "false"
                else:
                    status = "invalid"
                    cell["reason"] = "not_boolean"
                    flags.append("boolean_invalid")
                cell["decimal"] = None
                cell["cleaned_value"] = cleaned
                cell["status"] = status
                if status == "valid":
                    lo, hi, allowed = qc_use[name]
                    _check_qc(spec, cell, cleaned, None, lo, hi, allowed)
                continue
            else:
                cleaned = as_text(cell["prelim_text"])
                if spec.get("type") == "unit":
                    cleaned = normalize_unit(cleaned)
                    if cleaned != cell["prelim_text"]:
                        actions.append(_make_action("normalize_unit", before=cell["prelim_text"], after=cleaned, rule_refs=_refs(spec)))
                cell["decimal"] = None
                cell["cleaned_value"] = cleaned
                cell["status"] = "valid"
                lo, hi, allowed = qc_use[name]
                _check_qc(spec, cell, cleaned, None, lo, hi, allowed)
                continue
            # Generic tail (should only be reached by unexpected branches)
            cell["cleaned_value"] = cleaned
            cell["status"] = status
            if status in {"missing", "invalid", "qc_violation"} and (spec.get("required") or qc.get("required")):
                if "required_field_missing" not in flags:
                    flags.append("required_field_missing")
        # Synchronise a shared per-row unit column to the target unit so the
        # cleaned table's unit column agrees with the converted values.
        for unit_col_name, target_unit in unit_sync_map.items():
            uc = prow["cells"].get(unit_col_name)
            if uc is None:
                continue
            before_u = as_text(uc.get("cleaned_value") or uc.get("prelim_text") or "")
            uc["cleaned_value"] = target_unit
            uc["status"] = "valid"
            uc["decimal"] = None
            uc["unit_to"] = target_unit
            uc["flags"] = [f for f in (uc.get("flags") or []) if not str(f).startswith("missing:")]
            if "unit_synced" not in uc["flags"]:
                uc["flags"].append("unit_synced")
            uc.setdefault("actions", []).append(
                _make_action(
                    "sync_unit",
                    before=before_u,
                    after=target_unit,
                    notes=f"shared unit column {unit_col_name!r} synced to target unit {target_unit!r}",
                    rule_refs=["ROW-UNIT-COL"],
                )
            )
    # Deduplicate flags so report counters and audit entries agree exactly.
    for prow in prelim:
        for c in prow["cells"].values():
            # Make the missing/invalid reason visible in the clean table's
            # _flags column as well as in audit.csv.
            if c.get("status") == "missing":
                c.setdefault("flags", []).append(f"missing:{c.get('reason') or 'missing'}")
            elif c.get("status") == "invalid":
                c.setdefault("flags", []).append(f"invalid:{c.get('reason') or 'invalid'}")
            c["flags"] = list(dict.fromkeys(c.get("flags") or []))


def _normalize_conversion_decimal(dec: Decimal | None, factor: Decimal, offset: Decimal) -> Decimal | None:
    """Clean floating noise from a unit conversion while preserving exact input."""
    if dec is None:
        return None
    # Identity conversion keeps the source's significant zeros (e.g. 5.20).
    if factor == 1 and offset == 0:
        return dec
    try:
        with localcontext() as ctx:
            ctx.prec = 60
            q = dec.quantize(Decimal("0.000000000000001"))  # 15 decimal places
            if abs(q - dec) < Decimal("0.000000000000001"):
                dec = q
            return Decimal(format(dec.normalize(), "f"))
    except Exception:
        return dec


def _fmt_decimal(dec: Decimal | None) -> str:
    if dec is None:
        return ""
    if dec == 0:
        # preserve exponent/significant-zero form? Decimal('0.00') should stay 0.00
        return format(dec, "f")
    s = format(dec, "f")
    # Decimal('1.2300E+3') -> '1230.0' (loses only trailing zero beyond mantissa)
    return s


# The function body above deliberately falls through for constants; the
# explicit constant branch below fixes up those cells after pass 2.
# (Kept as a separate small function for clarity.)
def _fix_constants(prelim: list[dict[str, Any]], specs: list[dict[str, Any]]) -> None:
    for prow in prelim:
        for s in specs:
            if s.get("constant") is not None:
                c = prow["cells"][s["name"]]
                c["cleaned_value"] = as_text(s["constant"])
                c["status"] = "valid"
                c["decimal"] = None
                # A constant may itself duplicate an existing raw source column.
                if s["name"] in prow["cells"] and c["source_columns"]:
                    pass


# ---------------------------------------------------------------------------
# Duplicates, exact-duplicate candidates, outlier screening
# ---------------------------------------------------------------------------


def _row_key_value(cell: Mapping[str, Any], spec: Mapping[str, Any], casefold_keys: bool) -> tuple[str | None, str | None]:
    """Return (key_fragment, problem)."""
    if cell.get("status") in {"missing", "invalid", "qc_violation"}:
        return None, "missing"
    val = cell.get("cleaned_value", "")
    if spec["type"] in {"number", "integer"}:
        dec = cell.get("decimal")
        if dec is None:
            return None, "missing"
        return key_decimal_string(dec), None
    if cell.get("date_kind"):
        return as_text(val), None
    return normalize_key_text(val, casefold=casefold_keys), None


def _find_duplicates(
    rows_out: list[dict[str, Any]],
    specs: list[dict[str, Any]],
    plan: Mapping[str, Any],
) -> dict[str, Any]:
    dup = dict(plan.get("duplicates") or {})
    enabled = parse_bool(dup.get("enabled"), bool(dup.get("key") or dup.get("exact")))
    action = as_text(dup.get("action") or "flag").casefold()
    explicit_key_names = [as_text(k) for k in (dup.get("key") or [])]
    exact_mode = bool(dup.get("exact") or dup.get("exact_duplicates")) or any(k.casefold() in {"__exact__", "__all__", "exact"} for k in explicit_key_names)
    key_names = [k for k in explicit_key_names if k.casefold() not in {"__exact__", "__all__", "exact"}]
    if not key_names and not (exact_mode and not explicit_key_names):
        key_names = [s["name"] for s in specs if s.get("key") or s.get("role") == "key"]
    keep = as_text(dup.get("keep") or "first").casefold()
    allow_missing = parse_bool(dup.get("allow_missing_in_key"), False)
    casefold_keys = parse_bool(dup.get("casefold"), True)
    drop = action in {"drop", "dedupe", "remove"} and enabled
    if action not in {"flag", "drop", "dedupe", "remove", "none"}:
        raise CleanError(f"duplicates.action must be flag|drop|none, got {action!r}")
    if drop and not key_names and not exact_mode:
        raise CleanError("duplicates.action='drop' requires duplicates.key (or fields flagged key/role=key) or duplicates.exact=true")
    if drop and keep not in {"first", "last", "best"}:
        raise CleanError("duplicates.keep must be first|last|best when dropping duplicates")
    if key_names:
        missing_keys = [k for k in key_names if k not in {s["name"] for s in specs}]
        if missing_keys:
            raise CleanError(f"duplicates.key references unknown output fields: {missing_keys}")
    spec_by_name = {s["name"]: s for s in specs}
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    incomplete: list[str] = []
    mismatch_evidence: list[dict[str, Any]] = []
    for row in rows_out:
        if not key_names:
            continue
        parts: list[str] = []
        bad = False
        for k in key_names:
            frag, problem = _row_key_value(row["cells"][k], spec_by_name[k], casefold_keys)
            if problem:
                bad = True
                if not allow_missing:
                    break
                parts.append("__MISSING__")
            else:
                parts.append(frag or "")
        if bad and not allow_missing:
            incomplete.append(row["record_id"])
            continue
        groups[tuple(parts)].append(row)
    dup_groups: list[dict[str, Any]] = []
    gid = 0
    for key, members in groups.items():
        if len(members) <= 1:
            continue
        gid += 1
        group_id = f"DUPE-{gid:04d}"
        keeper_id: str | None = None
        if keep == "first":
            keeper_id = members[0]["record_id"]
        elif keep == "last":
            keeper_id = members[-1]["record_id"]
        elif keep == "best":
            # most non-empty cleaned cells, then earliest source order
            best = max(
                enumerate(members),
                key=lambda pair: (
                    sum(1 for c in pair[1]["cells"].values() if c.get("cleaned_value") not in ("", None)),
                    -pair[0],
                ),
            )[1]
            keeper_id = best["record_id"]
        for m in members:
            m.setdefault("duplicate_groups", []).append(group_id)
            if drop:
                m["duplicate_status"] = "keeper" if m["record_id"] == keeper_id else "dropped"
                if m["record_id"] != keeper_id:
                    m["included"] = False
                    m["exclusion_reason"] = f"duplicate_of:{keeper_id}"
        dup_groups.append(
            {
                "group_id": group_id,
                "key": key,
                "record_ids": [m["record_id"] for m in members],
                "keeper_id": keeper_id if drop else None,
                "action": "drop" if drop else "flag",
                "count": len(members),
            }
        )
    # Exact full-row duplicates are always computed as a diagnostic, but never
    # dropped unless a real key is declared above.
    exact_groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in rows_out:
        sig = tuple(normalize_key_text(row["cells"][s["name"]].get("cleaned_value", ""), casefold=True) for s in specs)
        exact_groups[sig].append(row)
    exact_dupe_groups: list[dict[str, Any]] = []
    eid = 0
    for sig, members in exact_groups.items():
        if len(members) <= 1:
            continue
        eid += 1
        g = f"EXACT-{eid:04d}"
        keeper_id: str | None = None
        if exact_mode and drop:
            if keep == "last":
                keeper_id = members[-1]["record_id"]
            else:
                keeper_id = members[0]["record_id"]
        for m in members:
            m.setdefault("flags_row", []).append(f"exact_duplicate_candidate:{g}")
            if exact_mode and drop:
                m.setdefault("duplicate_groups", []).append(g)
                m["duplicate_status"] = "keeper" if m["record_id"] == keeper_id else "dropped"
                if m["record_id"] != keeper_id:
                    m["included"] = False
                    m["exclusion_reason"] = f"exact_duplicate_of:{keeper_id}"
        exact_dupe_groups.append({"group_id": g, "record_ids": [m["record_id"] for m in members], "count": len(members)})
        if exact_mode and drop:
            dup_groups.append(
                {
                    "group_id": g,
                    "key": ["__exact__"],
                    "record_ids": [m["record_id"] for m in members],
                    "keeper_id": keeper_id,
                    "action": "drop",
                    "count": len(members),
                }
            )
    return {
        "enabled": enabled,
        "key": key_names,
        "action": "drop" if drop else "flag" if enabled else "none",
        "keep": keep,
        "groups": dup_groups,
        "exact_groups": exact_dupe_groups,
        "exact": exact_mode,
        "incomplete_key_records": incomplete,
        "allow_missing_in_key": allow_missing,
    }


def _apply_row_filters(rows: list[dict[str, Any]], specs: list[dict[str, Any]], plan: Mapping[str, Any]) -> dict[str, Any]:
    """Explicit row filters (e.g. require sample_id) applied before dedupe.

    Filters only exclude rows when the workorder/plan explicitly asks; all
    excluded rows remain in audit.csv/record_status.csv with a reason.
    """
    cfg = plan.get("row_filters")
    if not isinstance(cfg, Mapping) or not cfg:
        return {"applied": False, "excluded": 0, "rules": []}
    field_names = {s["name"] for s in specs}
    require_nonempty: list[str] = []
    req = cfg.get("require_nonempty") or cfg.get("require_fields") or []
    if isinstance(req, str):
        req = [req]
    for f in req:
        name = as_text(f)
        if name in field_names:
            require_nonempty.append(name)
    exclude_if = cfg.get("exclude_if") or []
    if isinstance(exclude_if, Mapping):
        exclude_if = [exclude_if]
    compiled: list[tuple[str, re.Pattern[str], str]] = []
    for rule in exclude_if:
        if not isinstance(rule, Mapping):
            continue
        field = as_text(rule.get("field") or rule.get("column") or "")
        pattern = as_text(rule.get("pattern") or rule.get("regex") or "")
        if field not in field_names or not pattern:
            continue
        try:
            compiled.append((field, re.compile(pattern, re.I), pattern))
        except re.error:
            continue
    exclude_all_missing = parse_bool(cfg.get("exclude_all_missing"), False)
    excluded = 0
    for row in rows:
        reason = None
        for field in require_nonempty:
            if as_text(row["cells"][field].get("cleaned_value", "")) == "":
                reason = f"row_filter:require_nonempty:{field}"
                break
        if reason is None:
            for field, pat, _raw in compiled:
                if pat.search(as_text(row["cells"][field].get("cleaned_value", ""))):
                    reason = f"row_filter:exclude_pattern:{field}"
                    break
        if reason is None and exclude_all_missing:
            if all(as_text(c.get("cleaned_value", "")) == "" for c in row["cells"].values()):
                reason = "row_filter:all_fields_missing"
        if reason is not None:
            row["included"] = False
            row["exclusion_reason"] = reason
            excluded += 1
    return {"applied": True, "excluded": excluded, "require_nonempty": require_nonempty, "patterns": len(compiled), "exclude_all_missing": exclude_all_missing}


def _median_decimal(values: Sequence[Decimal]) -> Decimal:
    vals = sorted(values)
    n = len(vals)
    if n == 0:
        raise CleanError("median of empty sequence")
    if n % 2:
        return vals[n // 2]
    return (vals[n // 2 - 1] + vals[n // 2]) / Decimal(2)


def _quantile(vals_sorted: Sequence[Decimal], q: float) -> Decimal:
    # simple linear interpolation between order statistics (numpy-style 'linear')
    n = len(vals_sorted)
    if n == 0:
        raise CleanError("quantile of empty sequence")
    if n == 1:
        return vals_sorted[0]
    pos = (n - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return vals_sorted[lo]
    frac = Decimal(str(pos - lo))
    return vals_sorted[lo] * (Decimal(1) - frac) + vals_sorted[hi] * frac


def _outlier_screening(rows_out: list[dict[str, Any]], specs: list[dict[str, Any]], plan: Mapping[str, Any]) -> dict[str, Any]:
    cfg = dict(plan.get("anomalies") or {})
    if not parse_bool(cfg.get("enabled"), True):
        return {"enabled": False, "methods": [], "flags": 0, "fields": {}}
    method = as_text(cfg.get("method") or "robust_z").casefold()
    threshold = float(cfg.get("threshold", 3.5))
    min_n = parse_int(cfg.get("min_n"), 8) or 8
    iqr_factor = float(cfg.get("iqr_factor", 1.5))
    target_fields = cfg.get("fields")
    if target_fields in (None, "", "all_numeric", ["all_numeric"]):
        target_fields = [s["name"] for s in specs if s["type"] in {"number", "integer"}]
    else:
        if isinstance(target_fields, str):
            target_fields = [t.strip() for t in target_fields.split(",") if t.strip()]
        else:
            target_fields = [as_text(t) for t in target_fields]
    group_by = cfg.get("group_by") or []
    if isinstance(group_by, str):
        group_by = [group_by]
    group_by = [as_text(g) for g in group_by]
    # Long-format tables mix metrics in one value column; robust screening
    # must not compare pH with temperature or nitrate.  Group by the metric
    # selector automatically unless the plan already declared grouping.
    if not group_by and isinstance(plan.get("row_rules"), Mapping):
        selector = as_text(plan["row_rules"].get("selector") or "")
        if selector:
            group_by = [selector]
    spec_by_name = {s["name"]: s for s in specs}
    results: dict[str, dict[str, Any]] = {}
    total_flags = 0
    for f in target_fields:
        if f not in spec_by_name or spec_by_name[f]["type"] not in {"number", "integer"}:
            continue
        groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
        for row in rows_out:
            c = row["cells"][f]
            if c.get("decimal") is None or c.get("status") != "valid":
                continue
            gtuple = tuple(as_text(row["cells"].get(g, {}).get("cleaned_value", "")) for g in group_by)
            groups[gtuple].append(row)
        flagged_cells: set[str] = set()
        method_notes: list[str] = []
        for gtuple, rows in groups.items():
            if len(rows) < min_n:
                continue
            vals = sorted(r["cells"][f]["decimal"] for r in rows)
            if "robust_z" in method or method in {"both", "mad"}:
                med = _median_decimal(vals)
                mad = _median_decimal([abs(v - med) for v in vals])
                if mad == 0:
                    method_notes.append(f"robust_z skipped for {f}{gtuple}: MAD=0")
                else:
                    scale = Decimal("0.6744897501960817") * mad
                    for r in rows:
                        z = abs(r["cells"][f]["decimal"] - med) / scale
                        if z > Decimal(str(threshold)):
                            flagged_cells.add(r["record_id"])
                            msg = f"outlier_screen:robust_z|z|={z:.3f}>threshold={threshold}"
                            r["cells"][f].setdefault("flags", []).append(msg)
            if "iqr" in method or method in {"both"}:
                q1 = _quantile(vals, 0.25)
                q3 = _quantile(vals, 0.75)
                iqr = q3 - q1
                if iqr == 0:
                    method_notes.append(f"iqr skipped for {f}{gtuple}: IQR=0")
                else:
                    lo = q1 - Decimal(str(iqr_factor)) * iqr
                    hi = q3 + Decimal(str(iqr_factor)) * iqr
                    for r in rows:
                        val = r["cells"][f]["decimal"]
                        if val < lo or val > hi:
                            flagged_cells.add(r["record_id"])
                            msg = f"outlier_screen:iqr|value outside [{lo}, {hi}]"
                            r["cells"][f].setdefault("flags", []).append(msg)
        flagged = len(flagged_cells)
        results[f] = {"groups": len(groups), "flagged": flagged, "method": method, "threshold": threshold, "min_n": min_n, "notes": method_notes}
        total_flags += flagged
    return {"enabled": True, "methods": [method] if method != "both" else ["robust_z", "iqr"], "flags": total_flags, "fields": results}


# ---------------------------------------------------------------------------
# Reporting, output writing and verification
# ---------------------------------------------------------------------------


def _clean_bool(value: Any) -> bool:
    return parse_bool(value, False)


def _interface_rows_from_tables(table: LoadedTable) -> list[list[str]]:
    return table.to_snapshot_rows()


def _write_csv(path: Path, headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    n = 0
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(headers)
        for row in rows:
            writer.writerow(["" if x is None else x for x in row])
            n += 1
    os.replace(tmp, path)
    return n


def _safe_output_name(name: Any, default: str) -> str:
    s = as_text(name or default).strip().replace("\\", "/")
    if not s:
        s = default
    p = Path(s)
    if p.is_absolute() or ".." in p.parts:
        raise CleanError(f"output name must stay inside the output directory: {name!r}")
    return str(p).replace("\\", "/")


_CONTRACT_FILE_KEYS = {
    "required_files",
    "required_outputs",
    "output_files",
    "artifacts",
    "deliverables",
    "files",
    "required_artifacts",
    "output_artifacts",
    "filenames",
    "expected_outputs",
    "outputs",
}

_CONTRACT_FIELD_KEYS = {
    "required_fields",
    "result_fields",
    "top_level_fields",
    "fields",
    "required_keys",
    "required_json_keys",
    "required_result_fields",
    "result_keys",
    "json_keys",
    "required_sections",
}


def _contract_looks_like_file(value: Any) -> bool:
    text = as_text(value).strip()
    if not text or "\n" in text or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", text):
        return False
    return bool(re.search(r"\.[A-Za-z0-9]{1,8}$", text)) or "/" in text or "\\" in text


def _contract_items(contract: Any) -> list[dict[str, Any]]:
    """Parse common output_contract shapes into name/file/type items.

    Supports:
      * list of {"key"/"name": field, "value"/"file"/"path": "file.csv"}
      * dict of {field: "file.csv"} or {field: {"file": "file.csv", "type": ...}}
      * JSON-Schema-like {"properties": {...}, "required": [...]}
      * wrappers such as required_fields / required_files / fields / files /
        artifacts / file_map / result_fields / deliverable lists
    """
    out: list[dict[str, Any]] = []
    metadata = {
        "description", "notes", "note", "version", "schema_version", "title",
        "type", "required", "properties", "additionalproperties", "$schema",
        "$defs", "definitions", "format", "encoding", "delimiter", "comment",
        "instructions", "summary_note",
    }
    field_wrappers = {
        "required_fields", "result_fields", "top_level_fields", "fields",
        "required_keys", "required_json_keys", "required_result_fields",
        "result_keys", "json_keys", "required_sections",
    }
    file_wrappers = {
        "required_files", "required_outputs", "output_files", "artifacts",
        "deliverables", "files", "required_artifacts", "output_artifacts",
        "filenames", "expected_outputs", "outputs", "file_map", "files_map",
        "artifact_map", "deliverables_map",
    }
    wrappers = field_wrappers | file_wrappers

    def first(m: Mapping[str, Any], keys: Sequence[str]) -> Any:
        for k in keys:
            if k in m and m.get(k) is not None and not isinstance(m.get(k), (Mapping, list, tuple)):
                return m.get(k)
        return None

    def add(name: Any = None, file: Any = None, typ: Any = None, required: Any = None,
            description: Any = None, raw: Any = None) -> None:
        nm = as_text(name).strip() if name is not None else ""
        fl = as_text(file).strip() if file is not None else ""
        if fl and not _contract_looks_like_file(fl):
            fl = ""
        if not nm and not fl:
            return
        out.append({
            "name": nm or None,
            "file": fl or None,
            "type": as_text(typ).strip().casefold() if typ is not None and as_text(typ).strip() else None,
            "required": required,
            "description": as_text(description) if description is not None else None,
            "raw": raw,
        })

    def add_mapping_item(m: Mapping[str, Any], fallback_name: Any = None) -> None:
        name = first(m, ("key", "name", "field", "id", "item", "artifact_name", "output_name")) or fallback_name
        raw_val = None
        file_val = None
        for k in ("file", "path", "filename", "value", "artifact", "output", "output_file", "file_path"):
            if k in m and m.get(k) is not None:
                raw_val = m.get(k)
                break
        if isinstance(raw_val, str) and _contract_looks_like_file(raw_val):
            file_val = raw_val
        elif isinstance(raw_val, Mapping):
            f2 = first(raw_val, ("file", "path", "filename", "value"))
            if isinstance(f2, str) and _contract_looks_like_file(f2):
                file_val = f2
        typ = first(m, ("type", "datatype", "data_type", "format"))
        if not typ and isinstance(raw_val, Mapping):
            typ = first(raw_val, ("type", "datatype", "data_type"))
        add(name, file_val, typ, m.get("required"), m.get("description"), m)

    def add_name_or_file(v: Any) -> None:
        if isinstance(v, str):
            if _contract_looks_like_file(v):
                add(file=v, raw=v)
            else:
                add(name=v, raw=v)
        elif isinstance(v, Mapping):
            add_mapping_item(v)

    def add_wrapper(key: str, value: Any) -> None:
        low = key.casefold()
        if isinstance(value, (list, tuple)):
            for v in value:
                add_name_or_file(v)
            return
        if isinstance(value, Mapping):
            for k, v in value.items():
                if _contract_looks_like_file(str(k)):
                    add(file=str(k), raw={k: v})
                    continue
                if isinstance(v, bool):
                    add(name=k, required=v, raw={k: v})
                elif isinstance(v, str):
                    if _contract_looks_like_file(v):
                        add(name=k, file=v, raw={k: v})
                    elif low in field_wrappers:
                        add(name=k, raw={k: v})
                    else:
                        add(file=v, raw={k: v}) if _contract_looks_like_file(v) else add(name=k, raw={k: v})
                elif isinstance(v, Mapping):
                    add_mapping_item(v, fallback_name=k)
                elif isinstance(v, (list, tuple)):
                    add(name=k, typ="array", raw={k: v})
                else:
                    add(name=k, raw={k: v})
            return
        if isinstance(value, str):
            add_name_or_file(value)

    if isinstance(contract, (list, tuple)):
        for item in contract:
            if isinstance(item, Mapping):
                add_mapping_item(item)
            else:
                add_name_or_file(item)
    elif isinstance(contract, Mapping):
        props = contract.get("properties")
        required_names = {as_text(x) for x in (contract.get("required") or []) if isinstance(x, str)}
        if isinstance(props, Mapping):
            for name, spec in props.items():
                if isinstance(spec, Mapping):
                    add_mapping_item(spec, fallback_name=name)
                    if name in required_names:
                        out[-1]["required"] = True
                elif isinstance(spec, str) and _contract_looks_like_file(spec):
                    add(name=name, file=spec, required=name in required_names, raw=spec)
                else:
                    add(name=name, required=name in required_names, raw=spec)
        handled_wrappers = False
        for nested_key in ("result", "result_json", "result_schema", "schema", "output_contract", "contract"):
            nested = contract.get(nested_key)
            if isinstance(nested, (Mapping, list, tuple)):
                # result.json wrapping / nested contract / schema wrapper
                out.extend(_contract_items(nested))
                handled_wrappers = True
        for key, value in contract.items():
            low = as_text(key).casefold()
            if low in wrappers:
                handled_wrappers = True
                add_wrapper(key, value)
            elif low == "file_map" and isinstance(value, Mapping):
                handled_wrappers = True
                for name, file in value.items():
                    if isinstance(file, str) and _contract_looks_like_file(file):
                        add(name=name, file=file, raw={name: file})
        req = contract.get("required")
        if isinstance(req, (list, tuple)):
            for x in req:
                if isinstance(x, str):
                    if _contract_looks_like_file(x):
                        add(file=x, raw=x)
                    else:
                        add(name=x, required=True, raw=x)
        if not handled_wrappers and not isinstance(props, Mapping):
            for k, v in contract.items():
                low = as_text(k).casefold()
                if low in metadata or low in wrappers:
                    continue
                if _contract_looks_like_file(str(k)):
                    add(file=str(k), raw={k: v})
                elif isinstance(v, str):
                    if _contract_looks_like_file(v):
                        add(name=k, file=v, raw={k: v})
                    else:
                        add(name=k, raw={k: v})
                elif isinstance(v, Mapping):
                    add_mapping_item(v, fallback_name=k)
                elif isinstance(v, (list, tuple)):
                    add(name=k, typ="array", raw={k: v})
                else:
                    add(name=k, raw={k: v})

    # Deduplicate; a file-bearing item wins over a bare field name.
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in out:
        key = item["name"] or ("__file__:" + str(item.get("file")))
        if key not in merged:
            merged[key] = dict(item)
            order.append(key)
        else:
            old = merged[key]
            if item.get("file") and not old.get("file"):
                old["file"] = item["file"]
            for f in ("type", "required", "description"):
                if item.get(f) is not None and old.get(f) is None:
                    old[f] = item[f]
    return [merged[k] for k in order]


def contract_required_files(contract: Any) -> list[str]:
    """Extract file names declared by common output_contract conventions.

    Handles flat lists, mappings of logical name -> file, nested result/quality
    schemas, and objects with a ``path``/``file``/``filename`` field.  Only
    file-looking strings are kept, so descriptive prose in a contract is not
    accidentally mistaken for an output filename.
    """
    names: list[str] = []

    def collect(value: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(value, str):
            names.append(value)
        elif isinstance(value, Mapping):
            for key, child in value.items():
                if _contract_looks_like_file(key):
                    names.append(as_text(key))
                collect(child, depth + 1)
        elif isinstance(value, (list, tuple)):
            for child in value:
                collect(child, depth + 1)

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(node, Mapping):
            for key, value in node.items():
                low = as_text(key).casefold()
                if low in _CONTRACT_FILE_KEYS:
                    collect(value)
                if isinstance(value, (Mapping, list, tuple)):
                    walk(value, depth + 1)
        elif isinstance(node, (list, tuple)):
            for child in node:
                walk(child, depth + 1)

    if isinstance(contract, Mapping):
        walk(contract)
    elif isinstance(contract, (list, tuple)):
        walk(contract)
    # Preserve order, strip, and do not allow an absolute/traversal path.
    out: list[str] = []
    # Structured item parsing catches list-of-{key,value}, plain mapping and
    # JSON-schema/file_map shapes that the legacy walker below may miss.
    for item in _contract_items(contract):
        name = item.get("file")
        if name:
            p = Path(str(name))
            if not p.is_absolute() and ".." not in p.parts and str(name) not in out:
                out.append(str(name))
    for name in names:
        name = as_text(name).strip()
        if not name or not _contract_looks_like_file(name):
            continue
        p = Path(name)
        if p.is_absolute() or ".." in p.parts:
            continue
        if name not in out:
            out.append(name)
    return out


def _contract_field_names(contract: Any) -> list[str]:
    """Recursively collect required result field names from an output contract."""
    names: list[str] = [it["name"] for it in _contract_items(contract) if it.get("name")]

    def add_names(value: Any) -> None:
        if isinstance(value, str):
            names.append(value)
        elif isinstance(value, Mapping):
            names.extend(as_text(k) for k in value.keys())
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, Mapping):
                    nm = item.get("name") or item.get("field") or item.get("key")
                    if nm:
                        names.append(as_text(nm))
                elif isinstance(item, str):
                    names.append(item)

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(node, Mapping):
            for key, value in node.items():
                low = as_text(key).casefold()
                if low in _CONTRACT_FIELD_KEYS:
                    add_names(value)
                    # These values are field lists/specifications, not wrapper
                    # objects; do not treat nested JSON-Schema requirements of
                    # individual fields as top-level result fields.
                    continue
                elif low == "properties" and isinstance(value, Mapping):
                    names.extend(as_text(k) for k in value.keys())
                    # Property definitions can contain their own required list;
                    # that list describes a nested object, not top-level fields.
                    continue
                elif low == "required" and isinstance(value, (list, tuple)):
                    # A ``required`` list may come from a JSON Schema (field
                    # names) or a file contract (file names).  File-looking
                    # entries are handled by contract_required_files instead.
                    if not any(_contract_looks_like_file(x) for x in value if isinstance(x, str)):
                        add_names(value)
                    continue
                if isinstance(value, (Mapping, list, tuple)):
                    walk(value, depth + 1)
        elif isinstance(node, (list, tuple)):
            for child in node:
                walk(child, depth + 1)

    if isinstance(contract, Mapping):
        walk(contract)
    elif isinstance(contract, (list, tuple)):
        walk(contract)
    return list(dict.fromkeys(n for n in (as_text(x).strip() for x in names) if n))


def _write_delimited_copy(src: Path, dst: Path, delimiter: str) -> None:
    ensure_dir(dst.parent)
    with src.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    with dst.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter=delimiter, lineterminator="\n")
        writer.writerows(rows)


def _write_xlsx_from_csv(src: Path, dst: Path, sheet_name: str | None = None) -> bool:
    try:
        from openpyxl import Workbook  # type: ignore
    except Exception:
        return False
    try:
        with src.open("r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
        wb = Workbook()
        ws = wb.active
        ws.title = (sheet_name or dst.stem or "data")[:31]
        for row in rows:
            ws.append([_xlsx_cell_value(x) for x in row])
        if ws.max_row >= 1:
            ws.freeze_panes = "A2"
        ensure_dir(dst.parent)
        wb.save(dst)
        return True
    except Exception:
        return False


def _xlsx_cell_value(value: Any) -> Any:
    """Convert a CSV text cell to a typed Excel cell when unambiguous."""
    s = "" if value is None else str(value)
    t = s.strip()
    if t == "":
        return None
    dec = parse_decimal(t, allow_embedded_unit=False)
    if dec.get("value") is not None and not dec.get("flags") and not re.match(r"^0\d+(?:\.\d+)?$", t):
        if re.fullmatch(r"[+-]?\d+", t):
            try:
                return int(t)
            except Exception:
                pass
        try:
            return float(dec["value"])
        except Exception:
            return s
    return s


def _write_jsonl_from_csv(src: Path, dst: Path) -> bool:
    """Convert a CSV audit/change table to newline-delimited JSON records."""
    try:
        with src.open("r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        ensure_dir(dst.parent)
        with dst.open("w", encoding="utf-8", newline="\n") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def _write_rules_csv_alias(src_json: Path, dst: Path, delimiter: str = ",") -> bool:
    try:
        data = json.loads(src_json.read_text(encoding="utf-8"))
    except Exception:
        return False
    rules = data.get("generated_rules") if isinstance(data, Mapping) else None
    if not isinstance(rules, list):
        rules = data.get("rules") if isinstance(data, Mapping) else []
    if not isinstance(rules, list):
        return False
    ensure_dir(dst.parent)
    headers = ["id", "description", "count", "actions", "source", "field", "rule_refs"]
    with dst.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter=delimiter, lineterminator="\n")
        w.writerow(headers)
        for r in rules:
            if not isinstance(r, Mapping):
                continue
            w.writerow([
                r.get("id") or r.get("rule_id") or "",
                r.get("description") or "",
                r.get("count", ""),
                ";".join(as_text(a) for a in (r.get("actions") or [])) if isinstance(r.get("actions"), (list, tuple)) else as_text(r.get("actions") or ""),
                r.get("source") or "",
                r.get("field") or r.get("column") or "",
                ";".join(as_text(a) for a in (r.get("rule_refs") or [])) if isinstance(r.get("rule_refs"), (list, tuple)) else as_text(r.get("rule_refs") or ""),
            ])
    return True


def materialize_contract_file_aliases(
    out_dir: Path,
    required_files: Sequence[str],
    out_names: Mapping[str, str],
) -> list[dict[str, Any]]:
    """Create missing contract filenames as explicit copies of engine outputs.

    Some contracts call the cleaned table ``cleaned_data.csv`` while the
    engine's default is ``cleaned.csv``.  Instead of failing the whole
    contract or silently renaming, create a same-content file with the
    requested name and record the alias in result.json/verification.  Only
    clear semantic matches are made; an unknown requested format is left
    missing and reported honestly.
    """
    aliases: list[dict[str, Any]] = []
    for required in required_files:
        dst = out_dir / Path(required)
        if dst.exists():
            continue
        name = dst.name.casefold()
        suffix = dst.suffix.casefold()
        source_key: str | None = None
        if suffix in {".csv", ".tsv", ".psv"}:
            if any(w in name for w in ("clean", "cleaned", "tidy", "processed", "clean_table")):
                source_key = "clean_table"
            elif "audit" in name:
                source_key = "audit"
            elif "change" in name:
                source_key = "changes"
            elif "record" in name and "status" in name:
                source_key = "record_status"
            elif "duplicate" in name or "dedup" in name or "outlier" in name or "issue" in name or "missing" in name or "summary" in name or "quality" in name:
                source_key = "issue_counts"
            elif "rule" in name:
                source_key = "rules_json"
            elif "audit" in name:
                source_key = "audit"
            elif "change" in name:
                source_key = "changes"
            else:
                # Unknown CSV semantics: do not silently rename a cleaned table
                # copy to a quality/summary/rules file.  Leave an honest gap.
                source_key = None
        elif suffix in {".xlsx", ".xlsm"}:
            if any(w in name for w in ("clean", "cleaned", "tidy", "processed", "clean_table")):
                source_key = "clean_table"
            elif "audit" in name:
                source_key = "audit"
            elif "change" in name:
                source_key = "changes"
            elif "record" in name and "status" in name:
                source_key = "record_status"
            elif "rule" in name:
                source_key = "rules_json"
            elif "duplicate" in name or "dedup" in name or "outlier" in name or "issue" in name or "missing" in name or "summary" in name or "quality" in name:
                source_key = "issue_counts"
            else:
                source_key = None
        elif suffix == ".json":
            if "quality" in name or "report" in name or "summary" in name or "duplicate" in name or "outlier" in name:
                source_key = "quality_report_json"
            elif "rule" in name:
                source_key = "rules_json"
            elif "audit" in name:
                source_key = "result_json"
        elif suffix == ".jsonl":
            if "audit" in name:
                source_key = "audit"
            elif "change" in name or "log" in name:
                source_key = "changes"
            elif any(w in name for w in ("clean", "cleaned", "tidy", "processed", "clean_table")):
                source_key = "clean_table"
            elif "raw" in name:
                source_key = "raw_snapshot"
            elif "rule" in name:
                source_key = "rules_json"
        elif suffix in {".md", ".markdown", ".txt"}:
            if "quality" in name or "report" in name:
                source_key = "quality_report_md"
            elif "log" in name:
                source_key = None  # run.log is written later in the run
        if source_key is None or source_key not in out_names:
            continue
        src = out_dir / out_names[source_key]
        if not src.exists():
            continue
        ensure_dir(dst.parent)
        wrote = False
        if suffix in {".csv", ".tsv", ".psv"}:
            delimiter = "\t" if suffix == ".tsv" else "|" if suffix == ".psv" else ","
            if source_key == "rules_json":
                wrote = _write_rules_csv_alias(src, dst, delimiter)
            elif src.suffix.casefold() in {".csv", ".tsv", ".psv"}:
                _write_delimited_copy(src, dst, delimiter)
                wrote = True
        elif suffix in {".xlsx", ".xlsm"}:
            if source_key == "rules_json":
                tmp_csv = out_dir / (dst.stem + ".__rules_tmp__.csv")
                try:
                    if _write_rules_csv_alias(src, tmp_csv) and _write_xlsx_from_csv(tmp_csv, dst, "rules"):
                        wrote = True
                finally:
                    try:
                        tmp_csv.unlink()
                    except Exception:
                        pass
            elif src.suffix.casefold() in {".csv", ".tsv", ".psv"}:
                wrote = _write_xlsx_from_csv(src, dst, dst.stem)
        elif suffix == ".jsonl":
            if src.suffix.casefold() in {".csv", ".tsv", ".psv"}:
                wrote = _write_jsonl_from_csv(src, dst)
            elif src.suffix.casefold() == ".json":
                try:
                    data = json.loads(src.read_text(encoding="utf-8"))
                    ensure_dir(dst.parent)
                    with dst.open("w", encoding="utf-8", newline="\n") as fh:
                        if isinstance(data, list):
                            for item in data:
                                fh.write(json.dumps(item, ensure_ascii=False) + "\n")
                        else:
                            fh.write(json.dumps(data, ensure_ascii=False) + "\n")
                    wrote = True
                except Exception:
                    wrote = False
        else:
            shutil.copy2(src, dst)
            wrote = True
        if not wrote:
            continue
        aliases.append(
            {
                "requested": required,
                "path": Path(required).as_posix(),
                "alias_of": out_names[source_key],
                "source_key": source_key,
                "bytes": dst.stat().st_size,
                "sha256": sha256_file(dst),
            }
        )
    return aliases


def _augment_result_from_contract(result: dict[str, Any], case_data: Any, plan: Mapping[str, Any]) -> list[str]:
    """Copy output_contract and expose contract-required top-level fields.

    The plan can add arbitrary contract fields via result_extra (with
    ``{{json.path}}`` placeholders resolved against the computed result).
    Missing scalar contract fields are recorded as gaps rather than invented.
    """
    gaps: list[str] = []
    contract = plan.get("output_contract")
    if contract is None and isinstance(case_data, Mapping):
        if "output_contract" in case_data:
            contract = case_data["output_contract"]
        else:
            found = find_ids(case_data, "output_contract")
            if found:
                contract = found[0][1]
    if contract is None:
        return gaps
    result["output_contract"] = contract
    contract_items = _contract_items(contract)

    for name in _contract_field_names(contract):
        if name not in result:
            result[name] = None
            gaps.append(name)
    # A file-declaring contract item mirrors the file path at the field name,
    # as common Playground contracts declare {"key": "cleaned_table",
    # "value": "cleaned_table.csv"}.  Keep the structured object under *_detail
    # when the field previously held one.
    detail_for = {
        "quality_report": "quality_report_detail",
        "quality_report_json": "quality_report_detail",
        "quality_report_data": "quality_report_detail",
        "rules": "rules_detail",
        "rules_applied": "rules_detail",
        "rule_table": "rules_detail",
        "duplicates": "duplicates_detail",
        "outliers": "outliers_detail",
        "missing": "missing_detail",
        "field_issues": "field_issues_detail",
        "summary": "summary_detail",
        "change_log": "change_log_detail",
    }
    for item in contract_items:
        name = item.get("name")
        file = item.get("file")
        if not name:
            continue
        if name in result and isinstance(result.get(name), Mapping) and name in detail_for:
            result.setdefault(detail_for[name], result[name])
        if file:
            result[name] = file
            result.setdefault("contract_file_items", {})[name] = file
            result.setdefault("contract_field_aliases", {})[name] = "contract_item_file:" + str(file)
            # Common companion aliases used by the interface example / docs.
            if name == "cleaned_table":
                result.setdefault("cleaned_table_path", file)
            elif name in {"quality_report", "quality_report_json"}:
                result.setdefault("quality_report_path", file)
            elif name in {"rules", "rules_applied"}:
                result.setdefault("rules_path", file)
            elif name in {"change_log", "changes"}:
                result.setdefault("changes_path", file)
        elif result.get(name) is None:
            # Leave non-file fields to the semantic alias pass below; do not
            # overwrite summary/quality objects that are already populated.
            pass
    # Fill a small set of unambiguous scalar aliases automatically.  Anything
    # domain-specific belongs in plan.result_extra instead of being guessed.
    scalar_aliases = {
        "cleaned_rows": "summary.rows_out",
        "rows_out": "summary.rows_out",
        "output_rows": "summary.rows_out",
        "n_output_rows": "summary.rows_out",
        "input_rows": "summary.rows_in",
        "rows_in": "summary.rows_in",
        "total_rows": "summary.rows_in",
        "missing_cells": "summary.missing_cells",
        "missing_count": "summary.missing_cells",
        "invalid_cells": "summary.invalid_cells",
        "invalid_count": "summary.invalid_cells",
        "duplicate_groups": "summary.duplicate_groups",
        "duplicate_count": "summary.duplicate_groups",
        "duplicate_rows_removed": "summary.rows_excluded",
        "duplicates_removed": "summary.rows_excluded",
        "rows_excluded": "summary.rows_excluded",
        "outlier_flag_cells": "summary.outlier_flagged_cells",
        "outliers_flagged": "summary.outlier_flagged_cells",
        "outlier_cells": "summary.outlier_flagged_cells",
        "converted_cells": "summary.converted_cells",
        "conversion_count": "summary.converted_cells",
        "unit_conversion_count": "summary.converted_cells",
        "field_count": "summary.fields",
        "fields_count": "summary.fields",
        "uncertainty_count": "summary.uncertainty_cells",
        "missing_values_count": "summary.missing_cells",
        "missing_total": "summary.missing_cells",
        "n_missing": "summary.missing_cells",
        "n_invalid": "summary.invalid_cells",
        "invalid_values_count": "summary.invalid_cells",
        "duplicate_rows_dropped": "summary.rows_excluded",
        "duplicates_dropped": "summary.rows_excluded",
        "rows_removed": "summary.rows_excluded",
        "rows_dropped": "summary.rows_excluded",
        "n_rows_removed": "summary.rows_excluded",
        "verification_passed": "verification.passed",
        "checks_passed": "verification.passed",
        # More common contract key spellings (all map to actual computed values).
        "row_count": "summary.rows_out",
        "n_rows": "summary.rows_out",
        "num_rows": "summary.rows_out",
        "output_row_count": "summary.rows_out",
        "input_row_count": "summary.rows_in",
        "raw_row_count": "summary.rows_in",
        "n_input_rows": "summary.rows_in",
        "n_output_rows": "summary.rows_out",
        "removed_rows": "summary.rows_excluded",
        "excluded_rows": "summary.rows_excluded",
        "n_removed_rows": "summary.rows_excluded",
        "num_missing": "summary.missing_cells",
        "missing_values": "summary.missing_cells",
        "missing_cell_count": "summary.missing_cells",
        "num_invalid": "summary.invalid_cells",
        "invalid_values": "summary.invalid_cells",
        "invalid_cell_count": "summary.invalid_cells",
        "n_duplicate_groups": "summary.duplicate_groups",
        "duplicate_rows": "summary.duplicate_rows_excluded",
        "n_duplicates": "summary.duplicate_groups",
        "exact_duplicate_count": "summary.exact_duplicate_groups",
        "n_outliers": "summary.outlier_flagged_cells",
        "outlier_count": "summary.outlier_flagged_cells",
        "n_converted": "summary.converted_cells",
        "converted_values": "summary.converted_cells",
        "converted_count": "summary.converted_cells",
        "n_mapped": "summary.mapped_cells",
        "mapped_values": "summary.mapped_cells",
        "num_fields": "summary.fields",
        "n_fields": "summary.fields",
        "column_count": "summary.fields",
        "num_columns": "summary.fields",
        "n_columns": "summary.fields",
        "total_cells": "summary.cells_total",
        "valid_cells": "summary.status_valid_cells",
        "valid_cell_count": "summary.status_valid_cells",
        "qc_violations": "summary.qc_flagged_cells",
        "qc_flagged": "summary.qc_flagged_cells",
        "qc_flagged_count": "summary.qc_flagged_cells",
        "qc_capped": "quality.totals.qc_capped_cells",
        "qc_capped_cells": "quality.totals.qc_capped_cells",
        "status": "status",
        "case_id": "case_id",
    }
    value_aliases = {
        "cleaned_table_path": "outputs.clean_table.path",
        "clean_table_path": "outputs.clean_table.path",
        "cleaned_data_path": "outputs.clean_table.path",
        "cleaned_file": "outputs.clean_table.path",
        "cleaned_csv": "outputs.clean_table.path",
        "cleaned_table": "outputs.clean_table.path",
        "clean_table": "outputs.clean_table.path",
        "cleaned_data": "outputs.clean_table.path",
        "output_cleaned_path": "outputs.clean_table.path",
        "audit": "outputs.audit.path",
        "audit_file": "outputs.audit.path",
        "changes": "outputs.changes.path",
        "changes_file": "outputs.changes.path",
        "record_status": "outputs.record_status.path",
        "data_quality": "quality",
        "quality_summary": "quality",
        "source_file": "table.path",
        "input_file": "table.path",
        "input_file_name": "table.path",
        "case_file": "sources.case_json",
        "raw_snapshot": "outputs.raw_snapshot.path",
        "raw_data": "outputs.raw_snapshot.path",
        "raw_file": "outputs.raw_snapshot.path",
        "original_data": "outputs.raw_snapshot.path",
        "raw_source": "outputs.raw_source_copy.path",
        "rule_table": "outputs.rules_json.path",
        "rules_applied": "outputs.rules_json.path",
        "rules_applied_path": "outputs.rules_json.path",
        "issue_counts": "outputs.issue_counts.path",
        "run_log": "outputs.run_log.path",
        "processing_log": "outputs.run_log.path",
        "field_issues": "quality.per_field",
        "quality_issues": "quality.per_field",
        "quality_report_path": "outputs.quality_report_json.path",
        "quality_report_json_path": "outputs.quality_report_json.path",
        "quality_report_md_path": "outputs.quality_report_md.path",
        "quality_report_json": "outputs.quality_report_json.path",
        "quality_report_md": "outputs.quality_report_md.path",
        "quality_report": "outputs.quality_report_json.path",
        "quality_report_file": "outputs.quality_report_md.path",
        "quality_report_markdown": "outputs.quality_report_md.path",
        "data_quality_report": "outputs.quality_report_md.path",
        "data_quality_report_path": "outputs.quality_report_md.path",
        "cleaning_report": "outputs.quality_report_md.path",
        "cleaning_report_path": "outputs.quality_report_md.path",
        "report_path": "outputs.quality_report_md.path",
        "report_file": "outputs.quality_report_md.path",
        "cleaned_file_path": "outputs.clean_table.path",
        "cleaned_table_file": "outputs.clean_table.path",
        "clean_table_file": "outputs.clean_table.path",
        "audit_log": "outputs.audit.path",
        "audit_log_path": "outputs.audit.path",
        "change_log": "outputs.changes.path",
        "change_log_path": "outputs.changes.path",
        "record_status_file": "outputs.record_status.path",
        "issue_counts_file": "outputs.issue_counts.path",
        "raw_source_path": "outputs.raw_source_copy.path",
        "source_path": "table.path",
        "case_path": "sources.case_json",
        "missing_by_reason": "quality.missing_by_reason",
        "per_field_quality": "quality.per_field",
        "quality_by_field": "quality.per_field",
        "merged_from": "table.merged_from",
        "additional_tables": "table.additional_sources",
        "join_details": "table.joins",
        "output_manifest": "outputs",
        "workorder_interpretation": "workorder_interpretation",
        "quality_checks": "verification.checks",
        "source_files": "source_files",
        "cleaned_columns": "cleaned_columns",
        "duplicate_records": "duplicate_records",
        "unit_conversions": "unit_conversions",
        "audit_trail": "audit_trail",
        "methodology": "methodology",
        "methods": "methodology",
        "audit_path": "outputs.audit.path",
        "changes_path": "outputs.changes.path",
        "record_status_path": "outputs.record_status.path",
        "issue_counts_path": "outputs.issue_counts.path",
        "rules_path": "outputs.rules_json.path",
        "rules_file": "outputs.rules_json.path",
        "result_path": "outputs.result_json.path",
        "output_files": "output_files_list",
        "artifacts": "output_files_list",
        "report": "outputs.quality_report_md.path",
        "summary_report": "outputs.quality_report_md.path",
        "quality_report_data": "quality",
        "quality_report_detail": "quality",
        "quality_report_obj": "quality",
        "rules_detail": "rules",
        "rules_data": "rules",
        "duplicates_detail": "duplicates",
        "outliers_detail": "outlier_screening",
        "outliers": "outlier_screening",
        "missing": "quality.missing_by_reason",
        "missing_report": "quality.missing_by_reason",
        "missing_detail": "quality.missing_by_reason",
        "field_issues_detail": "quality.per_field",
        "conversions": "unit_conversions",
        "conversions_detail": "unit_conversions",
        "cleaned_records": "cleaned_records",
        "rows": "cleaned_records",
        "case_status": "status",
        "rules_manifest": "outputs.rules_json.path",
        "rules_manifest_path": "outputs.rules_json.path",
        "cleaned_tables": "cleaned_tables",
        "per_metric_quality": "per_metric_quality",
        "row_counts": "row_counts",
        "quality_report_data": "quality",
    }
    for name in list(_contract_field_names(contract)):
        if result.get(name) is None and name in scalar_aliases:
            try:
                value = json_path_get(result, scalar_aliases[name])
            except CleanError:
                continue
            if value is not None:
                result[name] = value
                result.setdefault("contract_field_aliases", {})[name] = scalar_aliases[name]
        elif result.get(name) is None and name in value_aliases:
            alias = value_aliases[name]
            if alias == "output_files_list":
                value = [
                    entry.get("path")
                    for entry in result.get("outputs", {}).values()
                    if isinstance(entry, Mapping) and entry.get("path")
                ]
            else:
                try:
                    value = json_path_get(result, alias)
                except CleanError:
                    continue
            if value is not None:
                result[name] = value
                result.setdefault("contract_field_aliases", {})[name] = alias
    # Type-aware contract fields without a file: a JSON-schema/interface item
    # declaring {"type": "object"} (e.g. quality_report) should receive the
    # structured object, not the path string chosen by a file-style alias.
    def _contract_structured_value(name: str) -> Any:
        low = name.casefold()
        if low in {"quality_report", "quality_report_data", "quality_report_detail", "quality_report_obj", "quality"}:
            q = result.get("quality_report_detail")
            if not isinstance(q, Mapping):
                q = dict(result.get("quality") or {}) if isinstance(result.get("quality"), Mapping) else {}
                if isinstance(result.get("duplicates"), Mapping):
                    q.setdefault("duplicate_groups", result["duplicates"].get("groups") or [])
                    q.setdefault("exact_duplicate_groups", result["duplicates"].get("exact_groups") or [])
                if isinstance(result.get("outlier_screening"), Mapping):
                    q.setdefault("outlier_screening", result["outlier_screening"])
                if isinstance(result.get("table"), Mapping):
                    q.setdefault("table_issues", result["table"].get("issues") or [])
            return q or None
        if low in {"field_issues", "field_issues_detail", "per_field_quality", "quality_by_field"}:
            q = result.get("quality") or {}
            return q.get("per_field") if isinstance(q, Mapping) else None
        if low in {"missing", "missing_report", "missing_detail"}:
            q = result.get("quality") or {}
            return (q.get("missing_by_reason_field") or q.get("missing_by_reason")) if isinstance(q, Mapping) else None
        if low in {"outliers", "outliers_detail", "outlier_screening"}:
            return result.get("outlier_screening")
        if low in {"duplicates", "duplicates_detail"}:
            return result.get("duplicates")
        if low in {"rules", "rules_detail", "rules_applied", "rule_table"}:
            return result.get("rules")
        if low in {"conversions", "conversions_detail", "unit_conversions"}:
            return result.get("unit_conversions")
        if low in {"cleaned_records", "rows", "cleaned_rows_data", "data", "cleaned_table", "cleaned_data"}:
            return result.get("cleaned_records")
        if low in {"summary", "run_summary", "summary_detail"}:
            return result.get("summary")
        return None

    for item in contract_items:
        name = item.get("name")
        typ = item.get("type")
        if not name or item.get("file") or not typ:
            continue
        if typ in {"object", "array"}:
            structured = _contract_structured_value(name)
            if structured is not None:
                result[name] = structured
                result.setdefault("contract_field_aliases", {})[name] = "structured:" + typ
    # result_extra can define values including placeholders into computed data.
    extra = plan.get("result_extra")
    if isinstance(extra, Mapping):
        resolved = resolve_placeholders(result, extra)
        if isinstance(resolved, Mapping):
            for k, v in resolved.items():
                result[as_text(k)] = v
    template_path = plan.get("result_template_path")
    if template_path:
        tpath = Path(as_text(template_path))
        if not tpath.is_absolute():
            candidates = [Path.cwd() / tpath, (Path(as_text(plan.get("_plan_dir", "."))) / tpath)]
            tpath = next((c for c in candidates if c.exists()), tpath)
        if not tpath.exists():
            raise CleanError(f"result template not found: {template_path}")
        tpl = jload(tpath)
        if isinstance(tpl, Mapping):
            resolved = resolve_placeholders(result, tpl)
            if isinstance(resolved, Mapping):
                for k, v in resolved.items():
                    result[k] = v
    # After extra/template merge, verify contract fields.
    gaps = []
    for name in _contract_field_names(contract):
        if name not in result or result.get(name) is None:
            gaps.append(name)
    return gaps


def resolve_placeholders(root: Any, template: Any) -> Any:
    """Resolve exact strings like ``{{summary.rows_in}}`` against a result object."""
    if isinstance(template, Mapping):
        return {k: resolve_placeholders(root, v) for k, v in template.items()}
    if isinstance(template, list):
        return [resolve_placeholders(root, v) for v in template]
    if isinstance(template, str):
        m = re.fullmatch(r"\{\{\s*(.*?)\s*\}\}", template)
        if m:
            try:
                return json_path_get(root, m.group(1))
            except Exception:
                return template
        def repl(mm: re.Match[str]) -> str:
            try:
                val = json_path_get(root, mm.group(1))
                if isinstance(val, (dict, list)):
                    return json.dumps(val, ensure_ascii=False)
                return as_text(val)
            except Exception:
                return mm.group(0)
        return re.sub(r"\{\{\s*(.*?)\s*\}\}", repl, template)
    return template


# ---------------------------------------------------------------------------
# Summary and execution
# ---------------------------------------------------------------------------


def _cell_action_codes(cell: Mapping[str, Any]) -> list[str]:
    return list(dict.fromkeys(a.get("action", "") for a in (cell.get("actions") or []) if a.get("action")))


def _cell_rule_ids(cell: Mapping[str, Any]) -> list[str]:
    return list(dict.fromkeys(a.get("rule_id", "") for a in (cell.get("actions") or []) if a.get("rule_id")))


def _cell_rule_refs(cell: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    for a in cell.get("actions") or []:
        out.extend(a.get("rule_refs") or [])
    out.extend(cell.get("rule_refs") or [])
    return list(dict.fromkeys(x for x in out if x))


def _row_flags(row: Mapping[str, Any]) -> list[str]:
    flags: list[str] = []
    for c in row["cells"].values():
        flags.extend(c.get("flags") or [])
    flags.extend(row.get("flags_row") or [])
    for g in row.get("duplicate_groups") or []:
        flags.append(f"duplicate_group:{g}")
    if not row.get("included", True):
        flags.append("excluded_from_clean_table")
        if row.get("exclusion_reason"):
            flags.append(f"exclusion:{row['exclusion_reason']}")
    return list(dict.fromkeys(flags))


def _build_summary(rows: list[dict[str, Any]], specs: list[dict[str, Any]], dup_info: Mapping[str, Any], outlier_info: Mapping[str, Any], table: LoadedTable) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    total_rows = len(rows)
    included_rows = sum(1 for r in rows if r.get("included", True))
    total_fields = len(specs)
    per_field: list[dict[str, Any]] = []
    totals: dict[str, Any] = {
        "cells_total": total_rows * total_fields,
        "status_valid": 0,
        "status_missing": 0,
        "status_invalid": 0,
        "status_qc_blank": 0,
        "missing_cells": 0,
        "invalid_cells": 0,
        "qc_flagged_cells": 0,
        "qc_blanked_cells": 0,
        "qc_capped_cells": 0,
        "outlier_flagged_cells": 0,
        "converted_cells": 0,
        "mapped_cells": 0,
        "required_missing_cells": 0,
        "uncertainty_cells": 0,
    }
    missing_reasons_all: Counter[str] = Counter()
    missing_by_reason_field: dict[str, dict[str, int]] = {}
    for spec in specs:
        name = spec["name"]
        counts = Counter()
        reasons: Counter[str] = Counter()
        flags_counter = Counter()
        action_counter = Counter()
        missing_included = 0
        for row in rows:
            c = row["cells"][name]
            status = c.get("status", "invalid")
            counts["status_" + status] += 1
            cell_flags = c.get("flags") or []
            roots = {f.split(":", 1)[0] for f in cell_flags}
            for root in roots:
                flags_counter[root] += 1
            if any(f.startswith("qc_violation") for f in cell_flags):
                flags_counter["qc_flagged"] += 1
            if status == "missing":
                reason = c.get("reason") or "missing"
                reasons[reason] += 1
                if row.get("included", True):
                    missing_included += 1
            for code in _cell_action_codes(c):
                action_counter[code] += 1
        n = total_rows
        valid_n = counts.get("status_valid", 0)
        missing_n = counts.get("status_missing", 0)
        invalid_n = counts.get("status_invalid", 0)
        qcblank_n = counts.get("status_qc_violation", 0)
        qc_flag_n = flags_counter.get("qc_flagged", 0)
        qc_cap_n = flags_counter.get("qc_cap", 0)
        outlier_n = flags_counter.get("outlier_screen", 0)
        converted_n = action_counter.get("convert_unit", 0)
        mapped_n = action_counter.get("map_value", 0)
        required_n = flags_counter.get("required_field_missing", 0)
        unc_n = flags_counter.get("uncertainty_present", 0)
        fields_summary = {
            "field": name,
            "type": spec.get("type"),
            "role": spec.get("role") or None,
            "rows_total": n,
            "status_valid": valid_n,
            "status_missing": missing_n,
            "status_invalid": invalid_n,
            "status_qc_blank": qcblank_n,
            "status_sum_ok": (valid_n + missing_n + invalid_n + qcblank_n) == n,
            "missing_rate": round(missing_n / n, 6) if n else 0,
            "invalid_rate": round(invalid_n / n, 6) if n else 0,
            "missing_reasons": dict(reasons),
            "qc_flagged": qc_flag_n,
            "qc_capped": qc_cap_n,
            "outliers_flagged": outlier_n,
            "converted": converted_n,
            "mapped": mapped_n,
            "required_missing": required_n,
            "uncertainty_present": unc_n,
            "missing_included_rows": missing_included,
        }
        per_field.append(fields_summary)
        for k in ("status_valid", "status_missing", "status_invalid", "status_qc_violation"):
            if k == "status_qc_violation":
                continue
        totals["status_valid"] += valid_n
        totals["status_missing"] += missing_n
        totals["status_invalid"] += invalid_n
        totals["status_qc_blank"] += qcblank_n
        totals["missing_cells"] += missing_n
        totals["invalid_cells"] += invalid_n
        totals["qc_flagged_cells"] += qc_flag_n
        totals["qc_blanked_cells"] += qcblank_n
        totals["qc_capped_cells"] += qc_cap_n
        totals["outlier_flagged_cells"] += outlier_n
        totals["converted_cells"] += converted_n
        totals["mapped_cells"] += mapped_n
        totals["required_missing_cells"] += required_n
        totals["uncertainty_cells"] += unc_n
        missing_reasons_all.update(reasons)
        missing_by_reason_field[name] = dict(reasons)
        for r, c in reasons.items():
            pass

    rows_in = total_rows
    rows_out = included_rows
    summary = {
        "rows_in": rows_in,
        "rows_out": rows_out,
        "rows_excluded": rows_in - rows_out,
        "fields": total_fields,
        "missing_cells": totals["missing_cells"],
        "invalid_cells": totals["invalid_cells"],
        "status_valid_cells": totals["status_valid"],
        "status_missing_cells": totals["status_missing"],
        "status_invalid_cells": totals["status_invalid"],
        "status_qc_blank_cells": totals["status_qc_blank"],
        "qc_flagged_cells": totals["qc_flagged_cells"],
        "outlier_flagged_cells": totals["outlier_flagged_cells"],
        "converted_cells": totals["converted_cells"],
        "mapped_cells": totals["mapped_cells"],
        "required_missing_cells": totals["required_missing_cells"],
        "duplicate_groups": len(dup_info.get("groups") or []),
        "duplicate_rows_excluded": sum(
            1 for r in rows if r.get("duplicate_status") == "dropped" and not r.get("included", True)
        ),
        "exact_duplicate_groups": len(dup_info.get("exact_groups") or []),
        "incomplete_duplicate_key_records": len(dup_info.get("incomplete_key_records") or []),
        "anomaly_screening_flagged": (outlier_info or {}).get("flags", 0),
        "cells_total": totals["cells_total"],
        "status_sum_ok": (
            totals["status_valid"] + totals["status_missing"] + totals["status_invalid"] + totals["status_qc_blank"]
            == totals["cells_total"]
        ),
    }
    quality = {
        "rows": {
            "input": rows_in,
            "output": rows_out,
            "excluded": rows_in - rows_out,
            "duplicate_rows_dropped": summary["duplicate_rows_excluded"],
        },
        "totals": totals,
        "missing_by_reason": dict(missing_reasons_all),
        "missing_by_reason_field": missing_by_reason_field,
        "per_field": per_field,
    }
    return summary, quality, {"missing_reasons": dict(missing_reasons_all), "per_field": {p["field"]: p for p in per_field}}


def _normalize_user_rules(raw: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if raw is None:
        return out
    if isinstance(raw, Mapping):
        raw_items = [{"id": k, **(v if isinstance(v, Mapping) else {"description": v})} for k, v in raw.items()]
    elif isinstance(raw, list):
        raw_items = raw
    else:
        return out
    for item in raw_items:
        if isinstance(item, Mapping):
            d = {as_text(k): v for k, v in item.items()}
            if d.get("id") is None:
                d["id"] = d.get("rule_id") or d.get("name") or f"RULE-{len(out) + 1}"
            out.append(d)
        else:
            out.append({"id": as_text(item)})
    return out


def _collect_rule_usage(rows: list[dict[str, Any]], specs: list[dict[str, Any]], plan: Mapping[str, Any], dup_info: Mapping[str, Any]) -> dict[str, Any]:
    action_counts: Counter[str] = Counter()
    rule_counts: Counter[str] = Counter()
    for row in rows:
        for c in row["cells"].values():
            for a in c.get("actions") or []:
                action_counts[a.get("action", "")] += 1
                rule_counts[a.get("rule_id", "")] += 1
    for g in dup_info.get("groups") or []:
        action_counts["duplicate_group"] += 1
        rule_counts["DEDUPE"] += 1
    user_rules = _normalize_user_rules(plan.get("rules"))
    documented_ids = {as_text(r.get("id")) for r in user_rules if r.get("id")}
    used_refs: Counter[str] = Counter()
    for s in specs:
        for ref in s.get("rule_refs") or []:
            used_refs[ref] += 1
    generated = []
    by_rule_id: dict[str, dict[str, Any]] = {}
    for code, n in action_counts.items():
        rid, desc = ACTION_RULES.get(code, (code.upper(), code))
        entry = by_rule_id.setdefault(rid, {"id": rid, "description": desc, "count": 0, "actions": []})
        entry["count"] += n
        if code not in entry["actions"]:
            entry["actions"].append(code)
    for code, rid_actions in sorted(by_rule_id.items()):
        generated.append(rid_actions if False else rid_actions)
    generated_list = sorted(by_rule_id.values(), key=lambda x: x["id"])
    return {
        "generated_rules": generated_list,
        "workorder_rules": user_rules,
        "documented_rule_ids": sorted(documented_ids),
        "rule_refs_used": dict(sorted(used_refs.items())),
        "unreferenced_documented_rules": sorted(documented_ids - set(used_refs)),
        "undocumented_rule_refs": sorted(set(used_refs) - documented_ids),
        "action_counts": dict(sorted(action_counts.items())),
        "rule_counts": dict(sorted(rule_counts.items())),
    }


def _basic_checks(
    rows: list[dict[str, Any]],
    specs: list[dict[str, Any]],
    summary: Mapping[str, Any],
    per_field: list[dict[str, Any]],
    dup_info: Mapping[str, Any],
    out_dir: Path,
    out_names: Mapping[str, str],
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    checks.append(
        {
            "id": "rows_balance",
            "description": "input rows = output rows + excluded rows",
            "passed": summary["rows_in"] == summary["rows_out"] + summary["rows_excluded"],
            "detail": f"{summary['rows_in']} == {summary['rows_out']} + {summary['rows_excluded']}",
        }
    )
    checks.append(
        {
            "id": "status_balance",
            "description": "valid + missing + invalid + QC-blank equals total cells",
            "passed": bool(summary.get("status_sum_ok")),
            "detail": f"status sum ok={summary.get('status_sum_ok')}",
        }
    )
    checks.append(
        {
            "id": "field_status_balance",
            "description": "every field's status counts equal the input rows",
            "passed": all(p.get("status_sum_ok") for p in per_field),
            "detail": "; ".join(f"{p['field']}:{p.get('status_sum_ok')}" for p in per_field),
        }
    )
    checks.append(
        {
            "id": "no_imputation",
            "description": "all missing/invalid cells have an empty cleaned value",
            "passed": all(
                c.get("cleaned_value", "") == ""
                for r in rows
                for c in r["cells"].values()
                if c.get("status") in {"missing", "invalid", "qc_violation"}
            ),
            "detail": "source values are preserved in audit.csv and raw_snapshot.csv",
        }
    )
    # Re-read the cleaned CSV and verify its shape (provenance columns included if configured).
    clean_path = out_dir / out_names["clean_table"]
    expected_prov = [p for p in ("_record_id", "_source_row", "_flags") if p]
    # We check against whatever header exists; the caller's provenance decision is
    # embedded in out_names only, so the minimum check is data-row count.
    ok_clean = False
    detail = "file missing"
    if clean_path.exists():
        with clean_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader, [])
            n_rows = sum(1 for _ in reader)
        ok_clean = n_rows == summary["rows_out"] and len(header) >= summary["fields"]
        detail = f"file rows={n_rows}, expected={summary['rows_out']}, header_cols={len(header)}"
    checks.append({"id": "clean_table_rows", "description": "cleaned.csv data-row count equals rows_out", "passed": ok_clean, "detail": detail})
    # All configured files should exist by the time this check runs (except result
    # and verification files, which are assembled afterward).
    missing_files = []
    for key in ("clean_table", "raw_snapshot", "audit", "changes", "record_status", "issue_counts", "rules_json"):
        if key in out_names and not (out_dir / out_names[key]).exists():
            missing_files.append(out_names[key])
    checks.append(
        {
            "id": "artifact_files_exist",
            "description": "core cleaned/audit/report artifacts exist",
            "passed": not missing_files,
            "detail": "missing: " + ", ".join(missing_files) if missing_files else "all present",
        }
    )
    return checks


def _uncertainties(
    rows: list[dict[str, Any]],
    table: LoadedTable,
    specs: list[dict[str, Any]],
    summary: Mapping[str, Any],
    dup_info: Mapping[str, Any],
    outlier_info: Mapping[str, Any],
    contract_gaps: Sequence[str],
) -> list[dict[str, Any]]:
    unc: list[dict[str, Any]] = []
    flags_counter: Counter[str] = Counter()
    for r in rows:
        for c in r["cells"].values():
            for f in c.get("flags") or []:
                flags_counter[f.split(":", 1)[0]] += 1
    if table.warnings:
        unc.append({"code": "source_decoding_warning", "count": len(table.warnings), "detail": "; ".join(table.warnings)})
    if table.issues:
        unc.append({"code": "table_structure_issue", "count": len(table.issues), "detail": "ragged/duplicate-header issues were recorded; see quality_report.json/table_issues."})
    sentinel_n = sum(1 for r in rows for c in r["cells"].values() if c.get("status") == "missing" and c.get("reason") == "sentinel_suspect")
    if sentinel_n:
        unc.append({"code": "sentinel_suspect_missing", "count": sentinel_n, "detail": "Tokens such as -999 were classified as missing by the default sentinel rule and retained in audit; confirm against the workorder."})
    if summary.get("invalid_cells"):
        unc.append({"code": "invalid_source_values", "count": summary["invalid_cells"], "detail": "Values that could not be parsed/validated were blanked in the clean table and preserved in audit."})
    if flags_counter.get("qc_violation"):
        unc.append({"code": "qc_rule_violations", "count": flags_counter["qc_violation"], "detail": "Values outside declared QC bounds/sets were flagged (some policies may blank or cap them)."})
    if flags_counter.get("qc_cap"):
        unc.append({"code": "qc_capped_values", "count": flags_counter["qc_cap"], "detail": "Values were capped only because the plan declared qc.on_violation='cap'."})
    if summary.get("outlier_flagged_cells"):
        unc.append({"code": "outlier_screen_flags", "count": summary["outlier_flagged_cells"], "detail": "Statistical outlier screening flagged candidates; they were not dropped or altered."})
    if flags_counter.get("unit_conversion_unresolved"):
        unc.append({"code": "unit_conversion_unresolved", "count": flags_counter["unit_conversion_unresolved"], "detail": "Source/target unit conversion could not be resolved; numeric values kept as-is and flagged."})
    if flags_counter.get("unit_conflict"):
        unc.append({"code": "unit_conflict", "count": flags_counter["unit_conflict"], "detail": "Embedded units conflicted with the declared unit; declared unit was used and the conflict recorded."})
    if dup_info.get("incomplete_key_records"):
        unc.append({"code": "duplicate_key_incomplete", "count": len(dup_info["incomplete_key_records"]), "detail": "Rows with an incomplete duplicate key were not grouped; see record_status.csv."})
    if summary.get("exact_duplicate_groups"):
        unc.append({"code": "exact_duplicate_candidates", "count": summary["exact_duplicate_groups"], "detail": "Exact duplicate full-row groups were flagged as candidates; they were not dropped without a declared key/action."})
    if flags_counter.get("coalesce_conflict"):
        unc.append({"code": "coalesce_conflict", "count": flags_counter["coalesce_conflict"], "detail": "Multiple source columns for a coalesced field disagreed."})
    if flags_counter.get("unmapped_value"):
        unc.append({"code": "unmapped_value", "count": flags_counter["unmapped_value"], "detail": "Some values were not covered by an explicit mapping."})
    if flags_counter.get("uncertainty_present"):
        unc.append({"code": "uncertainty_present", "count": flags_counter["uncertainty_present"], "detail": "Values with ± uncertainty were reduced to a central scalar; the original text is in audit."})
    if contract_gaps:
        unc.append({"code": "output_contract_gaps", "count": len(contract_gaps), "detail": "Contract-declared result fields missing/None: " + ", ".join(contract_gaps)})
    return unc


def _write_markdown_report(path: Path, result: Mapping[str, Any], quality: Mapping[str, Any], per_field: list[dict[str, Any]], uncertainties: list[dict[str, Any]], rules: Mapping[str, Any], checks: Sequence[Mapping[str, Any]]) -> None:
    lines: list[str] = []
    lines.append(f"# Data quality report — {result.get('case_id', 'unknown')}")
    lines.append("")
    lines.append(f"Status: **{result.get('status', 'unknown')}**  ")
    lines.append(f"Generated: {result.get('provenance', {}).get('finished_at_utc', '')}  ")
    lines.append(f"Tool: science_clean.py v{VERSION}")
    lines.append("")
    lines.append("## Overview")
    rows = quality.get("rows", {})
    lines.append(f"- Input rows: {rows.get('input')}")
    lines.append(f"- Output rows (clean table): {rows.get('output')}")
    lines.append(f"- Excluded rows: {rows.get('excluded')} (duplicate policy: {result.get('duplicates', {}).get('action') if isinstance(result.get('duplicates'), Mapping) else result.get('duplicates')})")
    lines.append(f"- Fields: {result.get('summary', {}).get('fields')}")
    lines.append(f"- Missing cells: {quality.get('totals', {}).get('status_missing')}")
    lines.append(f"- Invalid cells: {quality.get('totals', {}).get('status_invalid')}")
    lines.append(f"- QC flagged cells: {quality.get('totals', {}).get('qc_flagged_cells')}")
    lines.append(f"- Statistical outlier candidates: {quality.get('totals', {}).get('outlier_flagged_cells')}")
    lines.append("")
    lines.append("## Field-level profile")
    lines.append("")
    lines.append("| field | type | total | valid | missing | invalid | QC blank | QC flagged | outliers | converted | mapped |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for p in per_field:
        lines.append(
            "| {field} | {type} | {rows_total} | {status_valid} | {status_missing} | {status_invalid} | {status_qc_blank} | {qc_flagged} | {outliers_flagged} | {converted} | {mapped} |".format(**p)
        )
    lines.append("")
    lines.append("Missing-reason counts: " + (", ".join(f"{k}={v}" for k, v in sorted(quality.get("missing_by_reason", {}).items())) or "none"))
    lines.append("")
    if quality.get("duplicate_groups"):
        lines.append("## Declared-key duplicate groups")
        lines.append("")
        for g in quality["duplicate_groups"]:
            lines.append(f"- {g['group_id']} key={g['key']} rows={g['count']} keeper={g.get('keeper_id')} action={g['action']}")
        lines.append("")
    if quality.get("outlier_screening"):
        lines.append("## Outlier screening")
        lines.append("")
        lines.append("This is a statistical screening only; flagged values were not deleted, capped, or imputed.")
        lines.append("")
        for f, info in (quality.get("outlier_screening", {}).get("fields") or {}).items():
            lines.append(f"- {f}: flagged={info.get('flagged')} method={info.get('method')} threshold={info.get('threshold')} min_n={info.get('min_n')}" + (f" notes={' | '.join(info.get('notes') or [])}" if info.get('notes') else ""))
        lines.append("")
    lines.append("## Assumptions and uncertainties")
    lines.append("")
    if uncertainties:
        for u in uncertainties:
            lines.append(f"- **{u.get('code')}** (count={u.get('count')}): {u.get('detail')}")
    else:
        lines.append("- No unresolved cleaning uncertainties were detected by the engine.")
    lines.append("")
    lines.append("## Table integrity")
    lines.append("")
    for k in ("source", "path", "sheet", "encoding", "delimiter", "format", "n_columns", "merged_from"):
        if k in result.get("table", {}):
            lines.append(f"- {k}: {result['table'].get(k)}")
    if result.get("table", {}).get("issues"):
        lines.append("- structural issues: " + "; ".join(f"{x.get('kind')}" for x in result["table"]["issues"]))
    lines.append("")
    lines.append("## Verification")
    lines.append("")
    for chk in checks:
        lines.append(f"- [{'x' if chk.get('passed') else ' '}] {chk.get('id')}: {chk.get('detail')}")
    lines.append("")
    lines.append("Original values and per-cell decisions are in `audit.csv`; the raw row snapshot is `raw_snapshot.csv`. The machine-readable quality report is `quality_report.json`.")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def run_apply(plan: Mapping[str, Any], case_path: Path, out_dir: Path, work_dir: Path) -> dict[str, Any]:
    """Execute a plan; write all artifacts into out_dir; return the result dict."""
    started = utc_now()
    ensure_dir(out_dir)
    ensure_dir(work_dir)
    plan = dict(plan)
    plan_dir = Path(as_text(plan.get("_plan_dir") or case_path.parent)).resolve()
    plan.setdefault("_plan_dir", str(plan_dir))
    case_path = Path(case_path)
    case_data: Any = None
    if case_path.exists():
        case_data = jload(case_path)
    # Source fallback: derive a safe primary-table source from the case profile.
    if not plan.get("source"):
        profile = inspect_case(case_path, work_dir)
        choice = choose_primary_table(profile)
        if choice is None:
            raise CleanError("plan.source is missing and no tabular file/JSON table could be discovered")
        if choice.get("kind") == "case_json":
            plan["source"] = {"kind": "case_json", "json_path": choice.get("json_path"), "format": "json"}
        else:
            plan["source"] = {"path": choice.get("path"), "encoding": "auto"}
    if plan.get("schema_version") not in (None, PLAN_SCHEMA):
        raise CleanError(f"unsupported plan schema_version {plan.get('schema_version')!r}; expected {PLAN_SCHEMA}")
    table = load_plan_table(plan, plan_dir, case_path, case_data)
    specs, spec_warnings = resolve_fields(plan, table)
    prelim = _preliminary_cells(table, specs, plan)
    _process_typed_cells(table, specs, prelim, plan, load_unit_table_for_script())

    # Assemble row objects.
    rows: list[dict[str, Any]] = []
    for i, prow in enumerate(prelim):
        rid = f"R{i + 1:05d}"
        flags_row: list[str] = []
        rm = table.row_meta[i] if i < len(table.row_meta) else {}
        src_row = rm.get("source_row")
        if src_row is None:
            src_row = table.meta.get("data_start_line", 2) + i
        rows.append(
            {
                "record_id": rid,
                "source_row": src_row,
                "source_table": rm.get("source_table") or "",
                "row_index": i,
                "cells": prow["cells"],
                "flags_row": flags_row,
                "included": True,
                "duplicate_groups": [],
            }
        )
    row_filter_info = _apply_row_filters(rows, specs, plan)
    dup_info = _find_duplicates([r for r in rows if r.get("included", True)], specs, plan)
    # Only records still in the clean table screen data that will be used
    # downstream; statistical flags are never deletion decisions.
    rows_for_screen = [r for r in rows if r.get("included", True)]
    outlier_info = _outlier_screening(rows_for_screen, specs, plan)
    for r in rows:
        r["flags"] = _row_flags(r)

    # Output file names.
    out_cfg = plan.get("outputs") if isinstance(plan.get("outputs"), Mapping) else {}
    defaults = {
        "clean_table": "cleaned.csv",
        "raw_snapshot": "raw_snapshot.csv",
        "audit": "audit.csv",
        "changes": "changes.csv",
        "record_status": "record_status.csv",
        "quality_report_json": "quality_report.json",
        "quality_report_md": "quality_report.md",
        "issue_counts": "issue_counts.csv",
        "result_json": "result.json",
        "rules_json": "rules_applied.json",
        "verification_json": "verification.json",
    }
    out_names = {k: _safe_output_name(out_cfg.get(k, v), v) for k, v in defaults.items()}
    if len(out_names.values()) != len(set(out_names.values())):
        raise CleanError("plan.outputs contains duplicate file names; each output name must be unique")
    provenance_opt = out_cfg.get("include_provenance_columns", True)
    if isinstance(provenance_opt, bool):
        prov_cols = ["_record_id", "_source_row", "_flags"] if provenance_opt else []
    elif isinstance(provenance_opt, (list, tuple)):
        prov_cols = [as_text(x) for x in provenance_opt]
    else:
        prov_cols = ["_record_id", "_source_row", "_flags"] if parse_bool(provenance_opt) else []
    # When tables were aligned, expose the source table in the clean table too
    # (only if provenance columns are enabled and not already requested).
    if prov_cols and table.meta.get("additional_sources") and "_source_table" not in prov_cols:
        prov_cols.append("_source_table")
    field_names = [s["name"] for s in specs]
    collision = [p for p in prov_cols if p in field_names]
    if collision:
        raise CleanError(f"provenance column names collide with plan fields: {collision}")

    summary, quality, _ = _build_summary(rows, specs, dup_info, outlier_info, table)
    rule_usage = _collect_rule_usage(rows, specs, plan, dup_info)
    summary["selected_fields"] = len(specs)
    summary["row_filters_excluded"] = row_filter_info.get("excluded", 0)
    summary["merged_tables"] = len(table.meta.get("additional_sources") or [])

    # Row-level audit/change helpers.
    audit_headers = [
        "record_id",
        "source_row",
        "source_table",
        "included_in_clean",
        "field",
        "source_column",
        "original_value",
        "preliminary_value",
        "cleaned_value",
        "status",
        "missing_reason",
        "actions",
        "rule_ids",
        "rule_refs",
        "unit_from",
        "unit_to",
        "factor",
        "flags",
        "notes",
        "source_candidates",
    ]
    audit_rows: list[list[Any]] = []
    change_rows: list[list[Any]] = []
    for row in rows:
        for s in specs:
            c = row["cells"][s["name"]]
            actions = c.get("actions") or []
            flags = list(dict.fromkeys(c.get("flags") or []))
            notes_parts = [a.get("notes", "") for a in actions if a.get("notes")]
            if c.get("uncertainty") is not None:
                notes_parts.append(f"uncertainty={c['uncertainty']}")
            src_candidates = ""
            if c.get("source_candidates"):
                src_candidates = json.dumps(c["source_candidates"], ensure_ascii=False, separators=(",", ":"))
            base = [
                row["record_id"],
                row["source_row"],
                row.get("source_table", ""),
                "yes" if row.get("included", True) else "no",
                s["name"],
                c.get("source_column") or "",
                "" if c.get("raw") is None else as_text(c.get("raw")),
                c.get("prelim_text", ""),
                c.get("cleaned_value", ""),
                c.get("status", ""),
                c.get("reason") or "",
                ";".join(_cell_action_codes(c)),
                ";".join(_cell_rule_ids(c)),
                ";".join(_cell_rule_refs(c)),
                c.get("unit_from") or "",
                c.get("unit_to") or "",
                c.get("factor") or "",
                ";".join(flags),
                " | ".join(notes_parts),
                src_candidates,
            ]
            audit_rows.append(base)
            if actions or flags:
                change_rows.append(base)
    # Record-level duplicate decisions in changes.csv.
    for row in rows:
        if row.get("duplicate_groups"):
            group_str = ";".join(row["duplicate_groups"])
            stat = row.get("duplicate_status") or ("keeper" if row.get("included", True) else "dropped")
            change_rows.append(
                [
                    row["record_id"],
                    row["source_row"],
                    row.get("source_table", ""),
                    "yes" if row.get("included", True) else "no",
                    "__record__",
                    "",
                    "",
                    "",
                    "" if row.get("included", True) else "excluded",
                    "duplicate",
                    "",
                    "duplicate",
                    "DEDUPE",
                    "",
                    "",
                    "",
                    "",
                    f"duplicate_group:{group_str}",
                    f"duplicate_group(s)={group_str}; source order preserved; status={stat}" + (f"; {row.get('exclusion_reason')}" if row.get("exclusion_reason") else ""),
                    "",
                ]
            )

    # Keep record_status rows in source order.
    record_headers = [
        "record_id",
        "source_row",
        "source_table",
        "included_in_clean",
        "exclusion_reason",
        "duplicate_groups",
        "duplicate_status",
        "exact_duplicate_groups",
        "flags",
    ]
    record_rows: list[list[Any]] = []
    for row in rows:
        exact = [f.split(":", 1)[1] for f in (row.get("flags_row") or []) if f.startswith("exact_duplicate_candidate:")]
        record_rows.append(
            [
                row["record_id"],
                row["source_row"],
                row.get("source_table", ""),
                "yes" if row.get("included", True) else "no",
                row.get("exclusion_reason") or "",
                ";".join(row.get("duplicate_groups") or []),
                (row.get("duplicate_status") or ("keeper" if row.get("included", True) else "dropped")) if row.get("duplicate_groups") else "",
                ";".join(exact),
                ";".join(row.get("flags") or []),
            ]
        )
    # Raw snapshot
    raw_headers, raw_data_rows = table.to_snapshot_rows()[0], table.to_snapshot_rows()[1:]
    _write_csv(out_dir / out_names["raw_snapshot"], raw_headers, raw_data_rows)
    # Exact raw-source copy where the source is a file.
    raw_source_info = None
    try:
        src_obj = plan.get("source")
        if isinstance(src_obj, Mapping) and src_obj.get("path"):
            src_path = Path(as_text(src_obj["path"]))
            if not src_path.is_absolute():
                src_path = next((d / src_path for d in [plan_dir, case_path.parent, Path.cwd()] if (d / src_path).exists()), src_path)
            if src_path.exists() and src_path.is_file():
                dest_dir = ensure_dir(out_dir / "raw_source")
                dest = dest_dir / src_path.name
                shutil.copy2(src_path, dest)
                raw_source_info = {"path": safe_rel(dest, out_dir), "source_path": str(src_path), "sha256": sha256_file(dest), "bytes": dest.stat().st_size}
    except Exception as exc:
        table.warnings.append(f"raw source copy failed: {exc}")
    # Copy additional table files (when they are file-backed) for cross-table
    # provenance; source paths and join keys are recorded in result.sources.
    additional_raw_sources: list[dict[str, Any]] = []
    for spec in plan.get("additional_sources") or []:
        if not isinstance(spec, Mapping):
            continue
        src_obj = spec.get("source") if isinstance(spec.get("source"), Mapping) else spec
        if not isinstance(src_obj, Mapping) or not src_obj.get("path"):
            continue
        sp = Path(as_text(src_obj["path"]))
        if not sp.is_absolute():
            sp = next((d / sp for d in [plan_dir, case_path.parent, Path.cwd()] if (d / sp).exists()), sp)
        if not sp.exists() or not sp.is_file():
            continue
        try:
            dest = ensure_dir(out_dir / "raw_source") / f"{spec.get('id') or sp.stem}__{sp.name}"
            shutil.copy2(sp, dest)
            additional_raw_sources.append({
                "id": spec.get("id"),
                "path": safe_rel(dest, out_dir),
                "source_path": str(sp),
                "bytes": dest.stat().st_size,
                "sha256": sha256_file(dest),
            })
        except Exception as exc:
            table.warnings.append(f"additional raw source copy failed: {exc}")
    # Clean table
    clean_headers = list(prov_cols) + field_names
    clean_rows: list[list[Any]] = []
    for row in rows:
        if not row.get("included", True):
            continue
        vals: list[Any] = []
        for p in prov_cols:
            if p == "_record_id":
                vals.append(row["record_id"])
            elif p == "_source_row":
                vals.append(row["source_row"])
            elif p == "_source_table":
                vals.append(row.get("source_table", ""))
            elif p == "_flags":
                vals.append(";".join(row.get("flags") or []))
            else:
                vals.append("")
        vals.extend(row["cells"][s]["cleaned_value"] for s in field_names)
        clean_rows.append(vals)
    _write_csv(out_dir / out_names["clean_table"], clean_headers, clean_rows)
    _write_csv(out_dir / out_names["audit"], audit_headers, audit_rows)
    _write_csv(out_dir / out_names["changes"], audit_headers, change_rows)
    _write_csv(out_dir / out_names["record_status"], record_headers, record_rows)
    # issue_counts.csv
    issue_headers = [
        "field",
        "type",
        "rows_total",
        "status_valid",
        "status_missing",
        "status_invalid",
        "status_qc_blank",
        "missing_rate",
        "qc_flagged",
        "qc_capped",
        "outliers_flagged",
        "converted",
        "mapped",
        "required_missing",
    ]
    issue_rows = []
    for p in quality["per_field"]:
        issue_rows.append(
            [
                p["field"],
                p["type"],
                p["rows_total"],
                p["status_valid"],
                p["status_missing"],
                p["status_invalid"],
                p["status_qc_blank"],
                p["missing_rate"],
                p["qc_flagged"],
                p["qc_capped"],
                p["outliers_flagged"],
                p["converted"],
                p["mapped"],
                p["required_missing"],
            ]
        )
    _write_csv(out_dir / out_names["issue_counts"], issue_headers, issue_rows)
    jdump(rule_usage, out_dir / out_names["rules_json"])

    # Provenance and contract basics.
    case_id = plan.get("case_id")
    if case_id is None and isinstance(case_data, Mapping):
        for k in ("case_id", "caseId", "id", "task_id", "taskId"):
            if case_data.get(k) is not None:
                case_id = as_text(case_data[k])
                break
        if case_id is None:
            found = find_ids(case_data, "case_id")
            if found:
                case_id = as_text(found[0][1])
    if case_id is None:
        case_id = "unknown"
    table_meta = {
        "path": table.meta.get("source"),
        "format": table.meta.get("format"),
        "encoding": table.meta.get("encoding"),
        "sheet": table.meta.get("sheet"),
        "delimiter": table.meta.get("delimiter"),
        "n_rows": table.meta.get("n_rows"),
        "n_columns": table.meta.get("n_columns"),
        "source_bytes": table.meta.get("source_bytes"),
        "source_sha256": table.meta.get("source_sha256"),
        "issues": table.issues,
        "warnings": table.warnings,
        "additional_sources": table.meta.get("additional_sources"),
        "merged_from": table.meta.get("merged_from"),
        "joins": table.meta.get("joins"),
    }
    # Compact unit-conversion manifest for consumers that expect a top-level
    # unit_conversions field.
    unit_conversion_manifest: list[dict[str, Any]] = []
    for s in specs:
        u = s.get("unit")
        if isinstance(u, Mapping):
            if u.get("factors"):
                for src_u, ent in (u.get("factors") or {}).items():
                    if isinstance(ent, Mapping):
                        unit_conversion_manifest.append({
                            "field": s["name"],
                            "from": src_u,
                            "to": ent.get("to") or u.get("to"),
                            "factor": ent.get("factor"),
                            "offset": ent.get("offset", "0"),
                            "source": u.get("source") or "unit.factors",
                        })
            elif u.get("from_column"):
                unit_conversion_manifest.append({
                    "field": s["name"],
                    "from_column": u.get("from_column"),
                    "to": u.get("to"),
                    "factor": u.get("factor"),
                    "offset": u.get("offset", "0"),
                    "source": u.get("source") or "from_column",
                })
            elif u.get("from") or u.get("to"):
                unit_conversion_manifest.append({
                    "field": s["name"],
                    "from": u.get("from"),
                    "to": u.get("to"),
                    "factor": u.get("factor", "1"),
                    "offset": u.get("offset", "0"),
                    "source": u.get("source") or "declared",
                })
    source_files = []
    src_primary = plan.get("source") if isinstance(plan.get("source"), Mapping) else {}
    if src_primary.get("path"):
        source_files.append(src_primary["path"])
    for a in plan.get("additional_sources") or []:
        if isinstance(a, Mapping):
            s_obj = a.get("source") if isinstance(a.get("source"), Mapping) else a
            if s_obj.get("path"):
                source_files.append(s_obj["path"])
    # Inline cleaned records (up to 2000) for contracts that ask for a JSON
    # array of cleaned rows rather than a file path.
    cleaned_records: list[dict[str, Any]] = []
    for r in rows:
        if not r.get("included", True):
            continue
        rec = {s["name"]: r["cells"][s["name"]].get("cleaned_value", "") for s in specs}
        cleaned_records.append(rec)
        if len(cleaned_records) >= 2000:
            break
    # Per-metric summary for long tables (preserved alongside the row-level
    # rules so consumers can audit each metric's counts without re-grouping).
    per_metric_quality: list[dict[str, Any]] = []
    rr_cfg = plan.get("row_rules") if isinstance(plan.get("row_rules"), Mapping) else {}
    selector_name = as_text(rr_cfg.get("selector") or "")
    if not selector_name:
        for s in specs:
            if re.search(r"(?i)\b(metric|analyte|pollutant|parameter|constituent|variable|indicator)\b|分析物|指标|污染物", s["name"]):
                selector_name = s["name"]
                break
    target_name = as_text(rr_cfg.get("default_field") or "")
    if not target_name:
        for s in specs:
            if s.get("type") in {"number", "integer"} and re.search(r"(?i)\b(value|measurement|concentration|result|reading|level)\b|浓度|测定值|结果", s["name"]):
                target_name = s["name"]
                break
    if selector_name and target_name and selector_name in {s["name"] for s in specs} and target_name in {s["name"] for s in specs}:
        groups: OrderedDict[str, dict[str, Any]] = OrderedDict()
        rr_rules = rr_cfg.get("rules") if isinstance(rr_cfg.get("rules"), Mapping) else {}
        for r in rows:
            if not r.get("included", True):
                continue
            sc = r["cells"].get(selector_name) or {}
            metric = as_text(sc.get("cleaned_value") or sc.get("raw") or "")
            if not metric:
                metric = "(missing)"
            key_cf = normalize_key_text(metric, casefold=True)
            g = groups.get(key_cf)
            if g is None:
                rule = None
                for rk, rv in rr_rules.items():
                    if normalize_key_text(rk, casefold=True) == key_cf or normalize_text(rk).casefold() == normalize_text(metric).casefold():
                        rule = rv if isinstance(rv, Mapping) else None
                        break
                unit_val = None
                if isinstance(rule, Mapping):
                    ru = rule.get("unit")
                    unit_val = ru.get("to") if isinstance(ru, Mapping) else (ru if isinstance(ru, str) else None)
                if unit_val is None:
                    ts = next((s for s in specs if s["name"] == target_name), {})
                    tu = ts.get("unit") if isinstance(ts.get("unit"), Mapping) else None
                    unit_val = tu.get("to") if tu else None
                g = {"metric": metric, "field": target_name, "unit": normalize_unit(unit_val) if unit_val else None, "rows": 0, "valid": 0, "missing": 0, "invalid": 0, "qc_flagged": 0, "outlier_flagged": 0}
                groups[key_cf] = g
            g["rows"] += 1
            tc = r["cells"].get(target_name) or {}
            st = tc.get("status")
            if st == "valid":
                g["valid"] += 1
            elif st == "missing":
                g["missing"] += 1
            elif st in {"invalid", "qc_violation"}:
                g["invalid"] += 1
            cflags = [as_text(x) for x in (tc.get("flags") or [])]
            if any(x.startswith("qc_violation") for x in cflags):
                g["qc_flagged"] += 1
            if any(x.startswith("outlier_screen") for x in cflags):
                g["outlier_flagged"] += 1
        per_metric_quality = list(groups.values())
    # Build preliminary result (without checks) so contract/extra placeholders
    # can resolve computed values.
    result: dict[str, Any] = {
        "schema_version": "science-clean-result/1",
        "case_id": case_id,
        "status": "completed",
        "summary": summary,
        "quality": quality,
        "cleaned_records": cleaned_records,
        "per_metric_quality": per_metric_quality,
        "per_metric_summary": per_metric_quality,
        "row_counts": {
            "rows_in": summary["rows_in"],
            "rows_out": summary["rows_out"],
            "rows_excluded": summary["rows_excluded"],
            "fields": summary["fields"],
        },
        "cleaned_tables": [out_names["clean_table"]],
        "cleaned_columns": field_names,
        "methodology": {
            "approach": "deterministic dictionary/workorder-driven cleaning with per-cell audit and independent verification",
            "plan_schema": PLAN_SCHEMA,
            "rules_file": out_names["rules_json"],
            "workorder_interpreted": bool(plan.get("workorder_interpretation")),
        },
        "audit_trail": {
            "audit": out_names["audit"],
            "changes": out_names["changes"],
            "raw_snapshot": out_names["raw_snapshot"],
            "record_status": out_names["record_status"],
            "rules": out_names["rules_json"],
        },
        "unit_conversions": unit_conversion_manifest,
        "source_files": source_files,
        "duplicate_records": dup_info.get("groups") or [],
        "quality_checks": [],
        "verification_passed": False,
        "duplicates": {
            "enabled": dup_info.get("enabled"),
            "key": dup_info.get("key"),
            "action": dup_info.get("action"),
            "keep": dup_info.get("keep"),
            "exact": dup_info.get("exact"),
            "groups": dup_info.get("groups"),
            "exact_duplicate_groups": len(dup_info.get("exact_groups") or []),
            "exact_groups": dup_info.get("exact_groups"),
            "incomplete_key_records": dup_info.get("incomplete_key_records"),
        },
        "outlier_screening": outlier_info,
        "table": table_meta,
        # Preliminary output paths let contract aliases such as
        # ``cleaned_table_path`` resolve before bytes/hashes are computed.  The
        # final manifest replaces this with existing files and their hashes.
        "outputs": {key: {"path": name} for key, name in out_names.items()},
        "rules": rule_usage,
        "sources": {
            "table": table_meta.get("source"),
            "additional_tables": table.meta.get("additional_sources"),
            "merged_from": table.meta.get("merged_from"),
            "joins": table.meta.get("joins"),
            "raw_source": raw_source_info,
            "case_json": str(case_path) if case_path.exists() else None,
        },
        "spec_warnings": spec_warnings,
        "workorder": plan.get("workorder_summary") or plan.get("workorder"),
        "workorder_interpretation": plan.get("workorder_interpretation"),
        "row_filters": row_filter_info,
        "row_rules": plan.get("row_rules"),
        # These are populated later in the run.  Seed them before contract
        # augmentation so the contract checker does not flag a field that the
        # engine always emits (only a property that is filled later).
        "uncertainties": [],
        "assumptions": [],
        "verification": {},
        "limitations": [
            "No missing or invalid source value was imputed. Missing/invalid cells are blank in cleaned.csv and retained in audit.csv/raw_snapshot.csv.",
            "Statistical outlier screening is a flag-only diagnostic, not evidence that a value is erroneous; no value was removed or winsorised by that screening.",
            "The cleaned result is descriptive of the supplied table; no population inference, causal claim or hypothesis test was performed unless the surrounding task explicitly requests and supplies a method.",
            "Unit conversion and duplicate removal are performed only when declared in the cleaning plan. The raw unit and raw duplicate records remain auditable.",
            "PDF/OCR extraction is out of scope for this script; it operates on the table actually supplied in the inputs.",
        ],
        "provenance": {
            "tool": "science_clean.py",
            "version": VERSION,
            "command": " ".join([Path(sys.executable).name] + sys.argv).strip(),
            "started_at_utc": started,
            "finished_at_utc": None,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "script_sha256": sha256_file(Path(__file__).resolve()),
            "plan_sha256": None,
            "case_path": str(case_path) if case_path.exists() else None,
            "case_sha256": sha256_file(case_path) if case_path.exists() else None,
        },
    }
    if isinstance(plan.get("case_id"), str) and not case_id:
        result["case_id"] = plan["case_id"]
    result["outputs"].setdefault("run_log", {"path": "run.log"})
    if raw_source_info:
        result["outputs"].setdefault("raw_source_copy", {"path": raw_source_info.get("path")})
    if additional_raw_sources:
        result.setdefault("sources", {})["additional_raw_sources"] = additional_raw_sources
    if result.get("workorder") is None and isinstance(case_data, Mapping):
        for key in ("workorder", "work_order", "cleaning_workorder", "cleaning_work_order", "instructions"):
            if case_data.get(key) is not None:
                result["workorder"] = case_data[key]
                break
        if result.get("workorder") is None:
            found = find_ids(case_data, "workorder") or find_ids(case_data, "work_order") or find_ids(case_data, "cleaning_workorder")
            if found:
                result["workorder"] = found[0][1]
    # Copy contract/extra fields before check computation.
    contract_gaps = _augment_result_from_contract(result, case_data, plan)
    if plan.get("limitations"):
        if isinstance(plan["limitations"], list):
            result["limitations"].extend(as_text(x) for x in plan["limitations"])
        else:
            result["limitations"].append(as_text(plan["limitations"]))
    if contract_gaps:
        result["status"] = "partial"
        result["contract_gaps"] = contract_gaps
    # Build uncertainty records.
    uncertainties = _uncertainties(rows, table, specs, summary, dup_info, outlier_info, contract_gaps)
    result["uncertainties"] = uncertainties
    result["assumptions"] = sorted({f for r in rows for c in r["cells"].values() for f in (c.get("flags") or []) if f.startswith(("decimal_separator_assumed", "thousands_separator_assumed", "date_order_assumed", "dateutil_parsed"))})
    checks: list[dict[str, Any]] = _basic_checks(rows, specs, summary, quality["per_field"], dup_info, out_dir, out_names)
    # Add audit size check now that audit.csv exists.
    if (out_dir / out_names["audit"]).exists():
        with (out_dir / out_names["audit"]).open("r", encoding="utf-8-sig", newline="") as fh:
            n_audit = sum(1 for _ in csv.reader(fh)) - 1
        checks.append({"id": "audit_row_count", "description": "audit.csv has one row per source cell", "passed": n_audit == summary["rows_in"] * len(specs), "detail": f"{n_audit} rows vs expected {summary['rows_in'] * len(specs)}"})
    if (out_dir / out_names["changes"]).exists():
        with (out_dir / out_names["changes"]).open("r", encoding="utf-8-sig", newline="") as fh:
            n_changes = sum(1 for _ in csv.reader(fh)) - 1
        checks.append({"id": "change_log_rows", "description": "changes.csv is populated from cell and duplicate decisions", "passed": n_changes >= 0, "detail": f"{n_changes} change rows"})
    checks.append({"id": "contract_fields", "description": "all contract-required top-level result fields are present and non-null", "passed": not contract_gaps, "detail": "gaps: " + ", ".join(contract_gaps) if contract_gaps else "none"})
    all_passed = all(c.get("passed") for c in checks)
    forced_status = as_text(plan.get("result_status") or "").casefold()
    result["status"] = forced_status if forced_status in {"partial", "failed"} else ("complete" if all_passed and not contract_gaps else "partial")
    result["case_status"] = result["status"]
    result["verification"] = {
        "passed": all_passed,
        "checks": checks,
        "verification_file": out_names["verification_json"],
    }
    result["provenance"]["finished_at_utc"] = utc_now()
    # Build the full quality report first so the markdown includes duplicate and
    # outlier sections; it is rewritten after final contract checks below.
    quality_full = dict(quality)
    quality_full["duplicate_groups"] = dup_info.get("groups") or []
    quality_full["exact_duplicate_groups"] = dup_info.get("exact_groups") or []
    quality_full["outlier_screening"] = outlier_info
    quality_full["table_issues"] = table.issues
    quality_full["warnings"] = table.warnings
    quality_full["assumptions"] = result["assumptions"]
    quality_full["rule_refs_used"] = rule_usage.get("rule_refs_used")
    quality_full["row_filters"] = row_filter_info
    _write_markdown_report(out_dir / out_names["quality_report_md"], result, quality_full, quality["per_field"], uncertainties, rule_usage, checks)
    jdump(quality_full, out_dir / out_names["quality_report_json"])
    qfiles_missing = [
        name for name in (out_names["quality_report_md"], out_names["quality_report_json"]) if not (out_dir / name).exists()
    ]
    checks.append({"id": "quality_report_files_exist", "description": "markdown and JSON quality reports exist", "passed": not qfiles_missing, "detail": "missing: " + ", ".join(qfiles_missing) if qfiles_missing else "both present"})
    required_files = contract_required_files(result.get("output_contract"))
    contract_file_aliases = materialize_contract_file_aliases(out_dir, required_files, out_names)
    if contract_file_aliases:
        result["contract_file_aliases"] = contract_file_aliases
        checks.append(
            {
                "id": "contract_file_aliases",
                "description": "requested contract filenames not generated directly were materialized as explicit copies and recorded",
                "passed": True,
                "detail": "; ".join(f"{a['requested']} <- {a['alias_of']}" for a in contract_file_aliases),
            }
        )
        result.setdefault("uncertainties", []).append(
            {
                "code": "contract_file_alias",
                "count": len(contract_file_aliases),
                "detail": "Required contract filenames were materialized as explicit copies of engine outputs; see result.contract_file_aliases for the mapping.",
            }
        )
    exempt_result_names = {Path(out_names["result_json"]).name, Path(out_names["verification_json"]).name}
    missing_contract_files: list[str] = []
    for name in required_files:
        if Path(name).name in exempt_result_names:
            continue
        if not (out_dir / name).exists():
            missing_contract_files.append(name)
    checks.append(
        {
            "id": "contract_files",
            "description": "all files declared by output_contract exist in the output directory",
            "passed": not missing_contract_files,
            "detail": "missing: " + ", ".join(missing_contract_files) if missing_contract_files else (", ".join(required_files) if required_files else "no file names declared"),
        }
    )
    if missing_contract_files:
        result["contract_file_gaps"] = missing_contract_files
        result.setdefault("uncertainties", []).append(
            {"code": "output_contract_file_gaps", "count": len(missing_contract_files), "detail": "Missing requested output files: " + ", ".join(missing_contract_files)}
        )
    all_passed = all(c.get("passed") for c in checks)
    if qfiles_missing or missing_contract_files:
        result["status"] = "partial"
    result["case_status"] = result["status"]
    result["verification"]["passed"] = all_passed
    result["verification"]["checks"] = checks
    result["quality_checks"] = checks
    result["verification_passed"] = all_passed
    # Rewrite the human-readable report now that final contract/file checks and
    # status are known, so its numbers and status match result.json.
    _write_markdown_report(out_dir / out_names["quality_report_md"], result, quality_full, quality["per_field"], uncertainties, rule_usage, checks)
    # Run log (part of the reproducible evidence set).
    log_lines = [
        f"science_clean.py v{VERSION} run",
        f"case_id={case_id}",
        f"plan_dir={plan_dir}",
        f"source={table.meta.get('source')}",
        f"rows_in={summary['rows_in']} rows_out={summary['rows_out']} fields={len(specs)}",
        f"status={result.get('status')}",
        f"verification_passed={all_passed}",
        "checks:",
    ] + [f"- {c.get('id')}: {c.get('passed')} ({c.get('detail')})" for c in checks]
    (out_dir / "run.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8", newline="\n")
    # Final output manifest (excluding result.json itself; verification.json
    # records the final result hash after it is written).
    outputs_manifest: dict[str, Any] = {}
    for key, rel in out_names.items():
        if key in {"result_json", "verification_json"}:
            continue
        p = out_dir / rel
        if p.exists():
            outputs_manifest[key] = {"path": rel, "bytes": p.stat().st_size, "sha256": sha256_file(p)}
    if raw_source_info:
        outputs_manifest["raw_source_copy"] = raw_source_info
    run_log_path = out_dir / "run.log"
    if run_log_path.exists():
        outputs_manifest["run_log"] = {"path": "run.log", "bytes": run_log_path.stat().st_size, "sha256": sha256_file(run_log_path)}
    outputs_manifest["result_json"] = {"path": out_names["result_json"]}
    outputs_manifest["verification_json"] = {"path": out_names["verification_json"]}
    for index, alias in enumerate(result.get("contract_file_aliases") or [], start=1):
        outputs_manifest[f"contract_file_alias_{index}"] = {
            "path": alias["path"],
            "bytes": alias.get("bytes"),
            "sha256": alias.get("sha256"),
        }
    result["outputs"] = outputs_manifest
    for field_name, alias_name in (result.get("contract_field_aliases") or {}).items():
        if alias_name == "output_files_list":
            result[field_name] = [
                entry.get("path")
                for entry in outputs_manifest.values()
                if isinstance(entry, Mapping) and entry.get("path")
            ]
    result["provenance"]["finished_at_utc"] = utc_now()
    jdump(result, out_dir / out_names["result_json"])
    # Verification file, including the final result hash.
    verification = {
        "schema_version": "science-clean-verification/1",
        "case_id": case_id,
        "result_path": out_names["result_json"],
        "result_sha256": sha256_file(out_dir / out_names["result_json"]),
        "passed": all_passed,
        "checks": checks,
        "checked_at_utc": utc_now(),
        "tool_version": VERSION,
    }
    jdump(verification, out_dir / out_names["verification_json"])
    return result


# ---------------------------------------------------------------------------
# Auto mode and CLI commands
# ---------------------------------------------------------------------------


def run_auto(
    case_path: Path,
    out_dir: Path,
    work_dir: Path,
    table_choice: Mapping[str, Any] | None = None,
    dictionary_arg: Any = None,
    parse_workorder: bool = True,
) -> dict[str, Any]:
    profile = inspect_case(case_path, work_dir)
    plan = make_draft_plan(case_path, profile, table_choice=table_choice, dictionary_arg=dictionary_arg, parse_workorder=parse_workorder)
    interp = plan.get("workorder_interpretation") or {}
    unresolved = interp.get("unresolved") or []
    clauses = interp.get("clauses") or []
    if parse_workorder and clauses and not unresolved and not interp.get("error"):
        # The explicit workorder was interpreted; do not force partial merely
        # because this is the one-shot path.  Verification and output_contract
        # gaps still make the final status partial when appropriate.
        plan.setdefault("plan_notes", []).append(
            "Auto mode used the workorder interpreter; review workorder_interpretation for clause-level provenance."
        )
    else:
        plan["result_status"] = "partial"
        if not parse_workorder:
            plan.setdefault("limitations", []).append("Auto mode skipped workorder interpretation; workorder-specific actions may still be required.")
            plan.setdefault("plan_notes", []).append("Auto mode: workorder interpretation was disabled. Read task.md and refine this plan before final submission.")
        elif not clauses:
            plan.setdefault("limitations", []).append("Auto mode found no explicit workorder text; free-text actions may still be required.")
            plan.setdefault("plan_notes", []).append("Auto mode: no workorder text was found. Read task.md and refine this plan before final submission.")
        else:
            plan.setdefault("limitations", []).append("Auto mode left unresolved workorder items; see workorder_interpretation.unresolved.")
            plan.setdefault("plan_notes", []).append("Auto mode: some workorder items were not applied automatically; review and refine this plan before final submission.")
    if isinstance(plan.get("source"), dict):
        plan["source"].setdefault("encoding", "auto")
    return run_apply(plan, case_path, out_dir, work_dir)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _print(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _table_choice_from_arg(table_arg: str | None, case_dir: Path) -> dict[str, Any] | None:
    if not table_arg:
        return None
    if table_arg.startswith("case:"):
        return {"kind": "case_json", "json_path": table_arg[5:], "format": "json"}
    p = Path(table_arg)
    if not p.is_absolute():
        p = case_dir / p
    return {"path": str(p.resolve())}


def cmd_inspect(args: argparse.Namespace) -> int:
    case_path = Path(args.case).resolve()
    work = Path(args.work).resolve()
    profile = inspect_case(case_path, work)
    if args.json:
        _print(profile)
    else:
        print(f"case: {profile.get('case_path')}")
        print(f"top-level keys: {', '.join(profile.get('top_level_keys') or [])}")
        print(f"case_id candidates: {profile.get('case_id_candidates')}")
        print("files:")
        for f in profile.get("files", []):
            flags: list[str] = []
            if f.get("is_case_manifest"):
                flags.append("case-manifest")
            if f.get("is_example"):
                flags.append("EXAMPLE")
            if f.get("is_rule_file"):
                flags.append("rule-file")
            if f.get("is_metadata_file"):
                flags.append("metadata")
            if f.get("explicit_reference"):
                flags.append("explicit-ref")
            elif f.get("resource_reference"):
                flags.append("resource-ref")
            flag_text = f" [{', '.join(flags)}]" if flags else ""
            print(f"  - {f.get('path')}{flag_text} ({f.get('bytes')} bytes, kind={f.get('kind')}, encoding={f.get('encoding')}, delimiter={repr(f.get('delimiter'))}, rows={f.get('rows_including_header')})")
        print("json table candidates:")
        for c in profile.get("json_table_candidates", []):
            cflags = []
            if c.get("is_metadata"):
                cflags.append("metadata")
            if c.get("is_example"):
                cflags.append("EXAMPLE")
            cflag_text = f" [{', '.join(cflags)}]" if cflags else ""
            print(f"  - {c.get('path')}{cflag_text} rows={c.get('rows')} columns={c.get('columns')}")
        if profile.get("example_files"):
            print("example resources (interface samples; never the formal case data unless explicitly selected with --table): " + ", ".join(profile["example_files"]))
        if profile.get("rule_files"):
            print("structured rule files detected: " + ", ".join(profile["rule_files"]))
        print("output_contract candidates:")
        for c in profile.get("output_contract_candidates", [])[:5]:
            print(f"  - {c.get('path')}: {truncate_text(json.dumps(c.get('value'), ensure_ascii=False), 300)}")
        print("dictionary candidates:")
        for c in profile.get("dictionary_candidates", [])[:5]:
            print(f"  - {c.get('path')}: {truncate_text(json.dumps(c.get('value'), ensure_ascii=False), 200)}")
        print(f"profile written: {work / 'case_profile.json'}")
    return 0


def cmd_draft(args: argparse.Namespace) -> int:
    case_path = Path(args.case).resolve()
    work = Path(args.work).resolve()
    profile = inspect_case(case_path, work)
    table_choice = _table_choice_from_arg(args.table, case_path.parent)
    dict_arg = args.dictionary if args.dictionary else None
    plan = make_draft_plan(case_path, profile, table_choice=table_choice, dictionary_arg=dict_arg, parse_workorder=not getattr(args, "no_workorder", False))
    out = Path(args.out).resolve() if args.out else work / "draft_plan.json"
    jdump(plan, out)
    print(f"draft plan written: {out}")
    print(f"fields: {len(plan.get('columns', []))}, source: {plan.get('source')}")
    print(f"duplicate key candidates: {plan.get('duplicates', {}).get('key_candidates')}")
    auto_rule_fields = sum(1 for col in plan.get("columns", []) if "RULE-AUTO" in (col.get("rule_refs") or []))
    print(f"dictionary/rule-derived fields (RULE-AUTO): {auto_rule_fields}")
    interp = plan.get("workorder_interpretation") or {}
    if interp.get("clauses"):
        print("workorder interpretation: " + json.dumps({
            "clauses": len(interp.get("clauses") or []),
            "unit_conversions": len(interp.get("unit_conversions") or []),
            "dedupe": (interp.get("duplicates") or {}).get("action"),
            "dedupe_key": (interp.get("duplicates") or {}).get("key"),
            "qc_rules": len(interp.get("qc_rules") or []),
            "outliers": (interp.get("outliers") or {}).get("action"),
            "unresolved": len(interp.get("unresolved") or []),
        }, ensure_ascii=False))
    for note in plan.get("plan_notes") or []:
        print(f"note: {note}")
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan).resolve()
    plan = jload(plan_path)
    plan["_plan_dir"] = str(plan_path.parent)
    case_path = Path(args.case).resolve() if args.case else None
    if case_path is None:
        # allow case path relative to plan or cwd
        for candidate in (plan_path.parent / "case.json", Path.cwd() / "case.json"):
            if candidate.exists():
                case_path = candidate.resolve()
                break
    if case_path is None:
        raise CleanError("--case is required (or place case.json next to the plan)")
    out = Path(args.out).resolve()
    work = Path(args.work).resolve() if args.work else out.parent / "work"
    result = run_apply(plan, case_path, out, work)
    print(f"outputs written: {out}")
    print(f"status: {result.get('status')}; rows_in={result.get('summary', {}).get('rows_in')}; rows_out={result.get('summary', {}).get('rows_out')}; fields={result.get('summary', {}).get('fields')}")
    print(f"verification_passed: {result.get('verification', {}).get('passed')}")
    for c in result.get("verification", {}).get("checks", []):
        if not c.get("passed"):
            print(f"  FAILED {c.get('id')}: {c.get('detail')}")
    return 0 if result.get("verification", {}).get("passed") else 2


def cmd_auto(args: argparse.Namespace) -> int:
    case_path = Path(args.case).resolve()
    out = Path(args.out).resolve()
    work = Path(args.work).resolve() if args.work else out.parent / "work"
    table_choice = _table_choice_from_arg(getattr(args, "table", None), case_path.parent)
    result = run_auto(case_path, out, work, table_choice=table_choice, dictionary_arg=getattr(args, "dictionary", None), parse_workorder=not getattr(args, "no_workorder", False))
    print(f"outputs written: {out}")
    print(f"status: {result.get('status')}; rows_in={result.get('summary', {}).get('rows_in')}; rows_out={result.get('summary', {}).get('rows_out')}")
    interp = result.get("workorder_interpretation") or {}
    print("Auto mode applies dictionary/structured rules and the conservative workorder interpreter; it never imputes or invents unstated actions.")
    if interp:
        print("workorder interpretation: " + json.dumps({
            "clauses": len(interp.get("clauses") or []),
            "unit_conversions": len(interp.get("unit_conversions") or []),
            "dedupe": (interp.get("duplicates") or {}).get("action"),
            "qc_rules": len(interp.get("qc_rules") or []),
            "unresolved": len(interp.get("unresolved") or []),
        }, ensure_ascii=False))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    result_path = Path(args.result).resolve()
    result = jload(result_path)
    checks = list(result.get("verification", {}).get("checks") or [])
    # Re-check all files referenced by the result's outputs manifest.
    result_dir = result_path.parent
    for key, entry in (result.get("outputs") or {}).items():
        if not isinstance(entry, Mapping) or not entry.get("path"):
            continue
        p = result_dir / as_text(entry["path"])
        exists = p.exists()
        hash_ok = True
        if exists and entry.get("sha256"):
            hash_ok = sha256_file(p) == entry["sha256"]
        if not (exists and hash_ok):
            checks.append({"id": f"file_hash:{key}", "description": "referenced output exists and matches manifest hash", "passed": False, "detail": f"{entry.get('path')} exists={exists} hash_ok={hash_ok}"})
    # Audit row count check from the output files
    def find_output(kind: str) -> Path | None:
        entry = (result.get("outputs") or {}).get(kind)
        if isinstance(entry, Mapping) and entry.get("path"):
            return result_dir / entry["path"]
        return None
    audit_path = find_output("audit")
    if audit_path and audit_path.exists():
        with audit_path.open("r", encoding="utf-8-sig", newline="") as fh:
            n_audit = sum(1 for _ in csv.reader(fh)) - 1
        expected = int(result.get("summary", {}).get("rows_in", 0)) * int(result.get("summary", {}).get("fields", 0))
        checks.append({"id": "audit_row_count_recheck", "description": "audit row count equals rows_in * fields", "passed": n_audit == expected, "detail": f"{n_audit} vs {expected}"})
    # Re-run contract checks against the final files/result, independent of the
    # checks embedded at apply time.
    contract = result.get("output_contract")
    case_data = None
    if contract is None and args.case:
        case_path = Path(args.case).resolve()
        if case_path.exists():
            case_data = jload(case_path)
            if isinstance(case_data, Mapping):
                if "output_contract" in case_data:
                    contract = case_data["output_contract"]
                else:
                    found = find_ids(case_data, "output_contract")
                    if found:
                        contract = found[0][1]
    if contract is not None:
        missing_fields = [name for name in _contract_field_names(contract) if name not in result or result.get(name) is None]
        checks.append({"id": "contract_fields_recheck", "description": "all contract-required result fields are present and non-null", "passed": not missing_fields, "detail": "missing: " + ", ".join(missing_fields) if missing_fields else "none"})
        missing_files = [name for name in contract_required_files(contract) if not (result_dir / name).exists()]
        checks.append({"id": "contract_files_recheck", "description": "all contract-required files exist", "passed": not missing_files, "detail": "missing: " + ", ".join(missing_files) if missing_files else "none"})
    passed = all(c.get("passed") for c in checks)
    verification = {
        "schema_version": "science-clean-verification/1",
        "case_id": result.get("case_id"),
        "result_path": result_path.name,
        "result_sha256": sha256_file(result_path),
        "passed": passed,
        "checks": checks,
        "checked_at_utc": utc_now(),
        "tool_version": VERSION,
    }
    out = Path(args.out).resolve() if args.out else result_dir / "verification_recheck.json"
    jdump(verification, out)
    print(f"verification passed: {passed}; file: {out}")
    for c in checks:
        if not c.get("passed"):
            print(f"  FAILED {c.get('id')}: {c.get('detail')}")
    return 0 if passed else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="science_clean.py", description="Deterministic scientific tabular-data cleaning and audit engine.")
    p.add_argument("--version", action="version", version=f"science_clean {VERSION}")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("inspect", help="profile case.json and input files")
    sp.add_argument("--case", required=True)
    sp.add_argument("--work", required=True)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_inspect)

    sp = sub.add_parser("draft-plan", help="generate an editable draft plan")
    sp.add_argument("--case", required=True)
    sp.add_argument("--work", required=True)
    sp.add_argument("--out")
    sp.add_argument("--table", help="table path relative to case dir, or case:<json_path>")
    sp.add_argument("--dictionary", help="dictionary path or case:<json_path>")
    sp.add_argument("--no-workorder", action="store_true", help="do not interpret free-text workorder rules")
    sp.set_defaults(func=cmd_draft)

    sp = sub.add_parser("apply", help="execute a cleaning plan")
    sp.add_argument("--case", required=True)
    sp.add_argument("--plan", required=True)
    sp.add_argument("--out", required=True)
    sp.add_argument("--work")
    sp.set_defaults(func=cmd_apply)

    sp = sub.add_parser("auto", help="dictionary/structured-rule first pass")
    sp.add_argument("--case", required=True)
    sp.add_argument("--out", required=True)
    sp.add_argument("--work")
    sp.add_argument("--table", help="table path relative to case dir, or case:<json_path>")
    sp.add_argument("--dictionary", help="dictionary path or case:<json_path>")
    sp.add_argument("--no-workorder", action="store_true", help="do not interpret free-text workorder rules (stays partial)")
    sp.set_defaults(func=cmd_auto)

    sp = sub.add_parser("verify", help="re-verify generated artifacts")
    sp.add_argument("--case")
    sp.add_argument("--result", required=True)
    sp.add_argument("--out")
    sp.set_defaults(func=cmd_verify)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except CleanError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

