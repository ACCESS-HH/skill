#!/usr/bin/env python3
"""Local preflight for a Skill submission package.

This is a conservative, documentation-oriented check for the bundle contents:
supported text file types, no hidden/dot files, no symlinks, no binary data,
UTF-8 text, file count and size limits, and the required root files.

It cannot replace the platform's own precheck, but it catches the avoidable
packaging mistakes that prevent a Skill from reaching the sandbox (for example
an accidentally included .gitignore file).

Usage:
    python3 -X utf8 scripts/check_package.py [--root PATH] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Conservative set of text resource extensions used by this Skill. The platform
# has its own authoritative precheck; this set is deliberately small and can be
# widened only after checking the target platform's accepted types.
TEXT_EXTENSIONS = {
    ".md", ".txt", ".json", ".py", ".csv", ".tsv", ".yaml", ".yml",
    ".sh", ".js", ".ts", ".html", ".css", ".svg", ".ini", ".toml", ".log",
}
MAX_FILES = 50
MAX_FILE_BYTES = 500 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}


def _is_hidden(path: Path, root: Path) -> bool:
    parts = path.relative_to(root).parts
    return any(p.startswith(".") for p in parts)


def check(root: Path) -> dict:
    root = root.resolve()
    issues: list[str] = []
    warnings: list[str] = []
    files: list[Path] = []
    if not root.is_dir():
        return {"root": str(root), "ok": False, "issues": [f"not a directory: {root}"], "files": 0}

    if not (root / "SKILL.md").is_file():
        issues.append("missing required SKILL.md at package root")
    if not (root / "SUBMISSION.md").is_file():
        issues.append("missing required SUBMISSION.md at package root")
    if not (root / "GITHUB_URL.txt").is_file():
        issues.append("missing required GITHUB_URL.txt at package root")

    skill_md = root / "SKILL.md"
    if skill_md.is_file():
        try:
            text = skill_md.read_text(encoding="utf-8")
            if not text.startswith("---"):
                issues.append("SKILL.md has no YAML frontmatter block")
            else:
                block = text.split("---", 2)[1] if text.count("---") >= 2 else ""
                if "name:" not in block:
                    issues.append("SKILL.md frontmatter has no name field")
                if "description:" not in block:
                    issues.append("SKILL.md frontmatter has no description field")
        except UnicodeDecodeError:
            issues.append("SKILL.md is not valid UTF-8")

    total = 0
    for path in sorted(root.rglob("*")):
        if path.is_dir():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        files.append(path)
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            issues.append(f"symlink not allowed: {rel}")
            continue
        if _is_hidden(path, root):
            issues.append(f"hidden/dot file not allowed in the submitted Skill: {rel}")
        if path.suffix.lower() == "" and path.name not in {"Dockerfile"}:
            issues.append(f"file has no extension (unsupported by the platform precheck): {rel}")
        elif path.suffix.lower() not in TEXT_EXTENSIONS:
            issues.append(f"unsupported file extension: {rel}")
        try:
            data = path.read_bytes()
        except Exception as exc:
            issues.append(f"cannot read {rel}: {exc}")
            continue
        total += len(data)
        if len(data) > MAX_FILE_BYTES:
            issues.append(f"file exceeds 500 KB: {rel} ({len(data)} bytes)")
        if b"\x00" in data:
            issues.append(f"binary content (NUL byte) not allowed: {rel}")
        else:
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                issues.append(f"not valid UTF-8 text: {rel}")

    if len(files) > MAX_FILES:
        issues.append(f"too many files: {len(files)} > {MAX_FILES}")
    if total > MAX_TOTAL_BYTES:
        issues.append(f"total size too large: {total} > {MAX_TOTAL_BYTES} bytes")

    # Empty directories are not counted; extra warning only if a skills root
    # looks suspiciously absent.
    if (root / "scripts").is_dir() and not list((root / "scripts").glob("*.py")):
        warnings.append("scripts/ has no Python files; the Skill may not be operational")

    return {
        "root": str(root),
        "ok": not issues,
        "files": len(files),
        "total_bytes": total,
        "max_files": MAX_FILES,
        "max_file_bytes": MAX_FILE_BYTES,
        "max_total_bytes": MAX_TOTAL_BYTES,
        "issues": issues,
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Local Skill submission package preflight")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]),
                        help="package root (default: directory containing scripts/)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()
    result = check(Path(args.root))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"package: {result['root']}")
        print(f"files: {result.get('files', 0)} / {MAX_FILES}, total bytes: {result.get('total_bytes', 0)} / {MAX_TOTAL_BYTES}")
        if result.get("issues"):
            print("issues:")
            for issue in result["issues"]:
                print(" -", issue)
        if result.get("warnings"):
            print("warnings:")
            for warning in result["warnings"]:
                print(" -", warning)
        print("result:", "PASS" if result["ok"] else "FAIL")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
