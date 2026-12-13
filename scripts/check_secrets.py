"""Scan tracked files and recent git history for accidentally committed secrets (stdlib only)."""

import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

KEY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenAI/Stripe-style key (sk-)", re.compile(r"\bsk-[A-Za-z0-9_-]{12,}")),
    ("Google API key (AIza)", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}")),
    ("GitHub token (ghp_)", re.compile(r"\bghp_[A-Za-z0-9]{20,}")),
    ("Slack token (xox)", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("AWS access key (AKIA)", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "Secret assignment (>=8 chars)",
        re.compile(
            r"(?i)\b(?:api_key|secret|token|password)\s*=\s*['\"]?([^\s'\"#;]{8,})['\"]?"
        ),
    ),
    ("Private key header", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]

IGNORED_PATHS = {".env.example", "scripts/check_secrets.py"}
IGNORED_PLACEHOLDER_SUBSTRINGS = (
    "your_",
    "example",
    "placeholder",
    "changeme",
    "dummy",
    "xxxx",
)


def _run_git(args: list[str]) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def _is_placeholder(val: str) -> bool:
    low = val.lower()
    if low.startswith(("${", "<", "[")):
        return True
    return any(p in low for p in IGNORED_PLACEHOLDER_SUBSTRINGS)


def _scan_lines(
    source_label: str,
    lines: list[str],
    findings: list[str],
) -> None:
    for lineno, line in enumerate(lines, start=1):
        for label, pattern in KEY_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            if match.lastindex and _is_placeholder(match.group(1)):
                continue
            findings.append(f"{source_label}:{lineno}: [{label}] {line.strip()[:120]}")


def scan_tracked_files(findings: list[str]) -> None:
    tracked = [
        p.strip()
        for p in _run_git(["ls-files"]).splitlines()
        if p.strip()
    ]
    for rel_path in tracked:
        norm = rel_path.replace("\\", "/")
        if Path(norm).name == ".env":
            findings.append(f"{norm}:1: [Committed .env file]")
            continue
        if norm in IGNORED_PATHS or norm.endswith(
            (".woff2", ".png", ".jpg", ".svg", ".pptx")
        ):
            continue
        full_path = REPO_ROOT / norm
        if not full_path.is_file():
            continue
        try:
            content = full_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        _scan_lines(norm, content.splitlines(), findings)


def scan_git_history(findings: list[str]) -> None:
    patch = _run_git(["log", "-n", "200", "-p", "--no-color", "--no-textconv"])
    current_file = "<git-log>"
    commit_id = ""
    for line in patch.splitlines():
        if line.startswith("commit "):
            commit_id = line.split()[1][:8]
            continue
        if line.startswith("+++ b/"):
            current_file = line[6:]
            if Path(current_file).name == ".env":
                findings.append(
                    f"git:{commit_id}:{current_file}: [Committed .env in history]"
                )
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        if current_file in IGNORED_PATHS:
            continue
        added_line = line[1:]
        for label, pattern in KEY_PATTERNS:
            match = pattern.search(added_line)
            if not match:
                continue
            if match.lastindex and _is_placeholder(match.group(1)):
                continue
            findings.append(
                f"git:{commit_id}:{current_file}: [{label}] {added_line.strip()[:120]}"
            )


def main() -> int:
    findings: list[str] = []
    scan_tracked_files(findings)
    scan_git_history(findings)

    if findings:
        print("Potential secrets detected:")
        for item in findings:
            print(f"  {item}")
        return 1

    print("No secrets found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
