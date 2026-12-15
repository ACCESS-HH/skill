#!/usr/bin/env python3
"""One-command preparation: probe the case, extract paper evidence, inspect template/deck.

Usage:
    python3 prepare_case.py --input /input --work /app/work

This is a thin convenience wrapper around the three deterministic preparation
tools.  It preserves each tool's real output and never fabricates missing inputs.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def _run(script: Path, args: list[str], timeout: int = 600) -> dict:
    cmd = [sys.executable, "-X", "utf8", str(script)] + args
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        rc = proc.returncode
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
    except subprocess.TimeoutExpired:
        rc = 124
        stdout, stderr = "", "command timed out"
    except Exception as exc:
        rc = 2
        stdout, stderr = "", f"{type(exc).__name__}: {exc}"
    if stdout:
        print(stdout.rstrip())
    if stderr:
        print(stderr.rstrip(), file=sys.stderr)
    return {"script": script.name, "returncode": rc, "ok": rc == 0}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Probe case, extract evidence, inspect template/starting deck in one call.")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--skip-extract", action="store_true")
    ap.add_argument("--skip-inspect", action="store_true")
    args = ap.parse_args(argv)
    here = Path(__file__).resolve().parent
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []

    r = _run(here / "case_probe.py", ["--input", args.input, "--work", str(work)])
    results.append(r)
    if not r["ok"]:
        print("Preparation stopped: case_probe failed (no case.json / input unreadable).", file=sys.stderr)
        print(json.dumps({"prepared": False, "results": results}, ensure_ascii=False, indent=2))
        return 2

    ctx_path = work / "case_context.json"
    ctx = {}
    try:
        ctx = json.loads(ctx_path.read_text(encoding="utf-8"))
    except Exception:
        ctx = {}
    if not args.skip_extract:
        results.append(_run(here / "extract_paper.py",
                            ["--case-context", str(ctx_path), "--work", str(work)]))
    if not args.skip_inspect and (ctx.get("template_file") or ctx.get("starting_deck")):
        results.append(_run(here / "inspect_template.py",
                            ["--case-context", str(ctx_path), "--out", str(work / "template_profile.json")]))
    elif not args.skip_inspect:
        print("No template or starting deck discovered; inspect_template skipped.", file=sys.stderr)

    ok = all(r["ok"] for r in results)
    print(json.dumps({
        "prepared": ok,
        "case_context": str(ctx_path),
        "paper_evidence": str(work / "paper_evidence.json") if not args.skip_extract else None,
        "template_profile": str(work / "template_profile.json") if (not args.skip_inspect and (work / "template_profile.json").is_file()) else None,
        "results": results,
    }, ensure_ascii=False, indent=2))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
