"""Scan the intended source release without printing matching secret values."""
import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROOT_FILES = (".gitignore", "AGENTS.md", "README.md", "LICENSE", "CHANGELOG.md", "SECURITY.md", "CONTRIBUTING.md", "opencode.jsonc", "vercel.json", ".github/workflows/ci.yml",
              ".env.example", "Start SWARM.cmd")
IN_REPOSITORY = (ROOT / "tests").is_dir()  # the ZIP that people download has no tests, no website and no workflows
SOURCE_DIRS = ("scripts", "docs", "profiles", "tests", "website", ".opencode/agents", ".claude/agents")
PATTERNS = {
    "credential token": re.compile(r"(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|AIza[A-Za-z0-9_-]{35}|gsk_[A-Za-z0-9]{20,}|freellmapi-[A-Za-z0-9]{16,})"),
    "private key": re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----"),
    "credential value": re.compile(r"(?i)(?:password|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret)\s*[=:]\s*[\"'](?![\"'{<\[])[^\"'\s]{8,}[\"']"),
    "machine path": re.compile(r"(?i)(?:[A-Z]:[\\/](?:Users|Documents and Settings)[\\/][^\\/\s]+|/(?:home|Users)/[^/\s]+)"),
    "email address": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "private task identifier": re.compile(r"\b[0-9a-f]{32}\b"),
}


def candidates():
    files = [ROOT / name for name in ROOT_FILES if IN_REPOSITORY or (ROOT / name).is_file()]
    files += [ROOT / "config/swarm-providers.example.json"]
    for name in SOURCE_DIRS:
        files.extend(p for p in (ROOT / name).rglob("*") if p.is_file()
                     and p != ROOT / "docs/VERIFICATION.md" and "__pycache__" not in p.parts
                     and p.suffix.lower() in (".py", ".ps1", ".md", ".html", ".js", ".css", ".json", ".yml"))
    return sorted(set(files))


def scan(files):
    findings = []
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            for category, pattern in PATTERNS.items():
                if pattern.search(line):
                    findings.append((path.relative_to(ROOT).as_posix(), number, category))
    return findings


def broken_links(files):
    """Relative links in guides that lead to a file that is not there."""
    out = []
    for path in files:
        if path.suffix.lower() != ".md":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            for target in re.findall(r"\]\(([^)\s]+)\)", line):
                target = target.split("#")[0]
                if target and not re.match(r"[a-z]+:", target) and not (path.parent / target).exists():
                    out.append((path.relative_to(ROOT).as_posix(), number, "broken link"))
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    files = candidates()
    if args.list:
        print("\n".join(p.relative_to(ROOT).as_posix() for p in files))
    else:
        if not IN_REPOSITORY:
            print("This is a downloaded copy, so only the files in it are checked. The whole check needs the repository.")
        findings = scan(files) + broken_links(files)
        for path, line, category in findings:
            print(f"{path}:{line}: {category}")
        print(f"Scanned {len(files)} source files, {len(findings)} findings")
        raise SystemExit(bool(findings))
