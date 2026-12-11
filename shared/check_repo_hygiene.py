"""Repository hygiene checks for CI and local pre-push audits."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent

_HOME_PREFIX = "/Us" + "ers/"
_SECRET_RE = re.compile(
    r"(?:sk-[A-Za-z0-9]{20,}|ntn_[A-Za-z0-9]{20,}|secret_[A-Za-z0-9]{20,}|"
    r"open\.feishu\.cn/open-apis/bot/v2/hook/(?=[^/\s]*\d)[a-f0-9-]{20,})"
)
_LLM_SDK_MODS = ("anthropic", "openai", "google.genai", "google.generativeai", "litellm")
_FENCED_CODE_RE = re.compile(r"(?ms)^```.*?^```")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")


def _git_files(*patterns: str) -> list[str]:
    cmd = ["git", "ls-files", *patterns]
    out = subprocess.check_output(cmd, cwd=str(ROOT), text=True)
    return [line for line in out.splitlines() if line.strip()]


def _check_markdown_links() -> list[str]:
    errors: list[str] = []
    for rel in _git_files("*.md"):
        p = ROOT / rel
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8")
        cleaned = _INLINE_CODE_RE.sub("", _FENCED_CODE_RE.sub("", text))
        for m in _MD_LINK_RE.finditer(cleaned):
            raw = m.group(1).strip().split()[0].strip("<>")
            if raw.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target_rel = unquote(raw.split("#", 1)[0].split("?", 1)[0])
            if not target_rel:
                continue
            if not (p.parent / target_rel).resolve().exists():
                errors.append(f"Broken relative link in {rel}: {raw}")
    return errors


def _check_secrets_and_personal_paths() -> list[str]:
    errors: list[str] = []
    for rel in _git_files():
        p = ROOT / rel
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if _HOME_PREFIX in line:
                errors.append(f"Personal home path in tracked file {rel}:{lineno}")
            if _SECRET_RE.search(line):
                errors.append(f"Potential secret token in tracked file {rel}:{lineno}")
    return errors


def _is_deterministic_python(rel: str) -> bool:
    norm = rel.replace("\\", "/")
    if norm.startswith("shared/tests/") or not norm.endswith(".py"):
        return False
    if norm == "run.py" or norm.startswith("shared/"):
        return True
    name = Path(norm).name
    return (
        name.endswith("_report.py")
        or name == "sources.py"
        or name.startswith(("cn_", "us_", "market_"))
    )


def _check_python_rules() -> list[str]:
    errors: list[str] = []
    for rel in _git_files("*.py"):
        p = ROOT / rel
        if not p.is_file():
            continue
        src = p.read_text(encoding="utf-8")
        try:
            tree = ast.parse(src, filename=rel)
        except SyntaxError as exc:
            errors.append(f"Syntax error in {rel}:{exc.lineno}: {exc.msg}")
            continue
        if _is_deterministic_python(rel):
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if any(alias.name == s or alias.name.startswith(f"{s}.") for s in _LLM_SDK_MODS):
                            errors.append(f"Forbidden LLM SDK import in {rel}:{node.lineno}: {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    if any(node.module == s or node.module.startswith(f"{s}.") for s in _LLM_SDK_MODS):
                        errors.append(f"Forbidden LLM SDK import in {rel}:{node.lineno}: {node.module}")
    return errors


def main() -> int:
    errors = [
        *_check_markdown_links(),
        *_check_secrets_and_personal_paths(),
        *_check_python_rules(),
    ]
    if errors:
        for err in errors:
            print(f"[FAIL] {err}", file=sys.stderr)
        return 1
    print("[OK] Repo hygiene checks passed (links, paths/secrets, deterministic imports).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
