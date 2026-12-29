"""Make the ZIP that people download, from the last commit, and write its size and SHA-256 where they are shown.

    python tools/release.py

Before: set the version in config/version.json, describe it first in website/releases.json, and commit.
After: test that exact ZIP on Windows, then commit website/ and publish. The ZIP holds only what `git archive` packs,
so nothing that Git ignores can be in it. A version that was published is never made again.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "website"
sys.path.insert(0, str(ROOT / "scripts"))
import audit_release  # noqa: E402
import build_site_docs  # noqa: E402

PARTS = ("Start SWARM.cmd", "scripts", "config", "profiles", "docs", "README.md", "LICENSE", "CHANGELOG.md", "SECURITY.md", "CONTRIBUTING.md", "AGENTS.md", "opencode.jsonc", ".env.example")


def main() -> int:
    if subprocess.run(["git", "status", "--porcelain", "--", *PARTS], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip():
        raise SystemExit("Commit the app's files first. The ZIP is made from the last commit.")
    data = subprocess.run(["git", "archive", "--format=zip", "--prefix=SWARM/", "HEAD", "--", *PARTS], cwd=ROOT, capture_output=True, check=True).stdout
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        about = json.loads(z.read("SWARM/config/version.json"))
        for name in z.namelist():
            text = z.read(name).decode("utf-8", "ignore")
            for kind in ("credential token", "private key"):
                if audit_release.PATTERNS[kind].search(text):
                    raise SystemExit(f"{name} holds what looks like a {kind}. Nothing was written.")
    path = WEB / "releases.json"
    known = json.loads(path.read_text(encoding="utf-8"))
    new, version = known["releases"][0], about["version"]
    if new["version"] != version:
        raise SystemExit(f"Describe version {version} first in website/releases.json.")
    file, sha = WEB / "download" / f"SWARM-{version}.zip", hashlib.sha256(data).hexdigest()
    new.update(date=about["date"], zip=re.sub(r"[^/]+$", file.name, new["zip"]), sha256=sha, size=len(data))
    known["latest"] = version
    file.parent.mkdir(exist_ok=True)
    file.write_bytes(data)
    path.write_text(json.dumps(known, indent=2) + "\n", encoding="utf-8", newline="\n")
    index = WEB / "index.html"
    text = re.sub(r'(<code id="sha">)[^<]*', rf"\g<1>{sha}", index.read_text(encoding="utf-8"))
    text = re.sub(r"download/SWARM-[\d.]+\.zip", f"download/{file.name}", text)
    index.write_text(re.sub(r"Download SWARM [\d.]+<", f"Download SWARM {version}<", text), encoding="utf-8", newline="\n")
    routes = ROOT / "vercel.json"
    routes.write_text(re.sub(r"/download/SWARM-[\d.]+\.zip", f"/download/{file.name}", routes.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    build_site_docs.main([])
    print(f"{file.relative_to(ROOT).as_posix()}, {len(data)} bytes, SHA-256 {sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
