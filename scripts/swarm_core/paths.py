"""Workspace path checks shared by the bridge and terminal."""
from pathlib import Path
import os
import re

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / ".agent-runtime" / "swarm-v3"
PROTECTED = {".git", ".agents", ".codex", ".claude", ".opencode", ".opencode-local", ".agent-inbox",
             ".ssh", ".aws", ".gitignore", ".npmrc", ".pypirc", "id_rsa", "id_ed25519",
             ".agent-runtime", "archive", "config", "credentials", "secrets",
             "agents.md", "opencode.json", "opencode.jsonc"}
DEVICE = re.compile(r"^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)", re.IGNORECASE)


def project_path(value: str) -> Path:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise ValueError("Use a relative path with forward slashes.")
    parts = value.split("/")
    if any(p in ("", ".", "..") or p.endswith((" ", ".")) for p in parts):
        raise ValueError("Empty or relative path components are forbidden.")
    if any(DEVICE.match(p) or re.search(r'[\x00-\x1f<>|"*?]', p) for p in parts):
        raise PermissionError("Device names and special path characters are forbidden.")
    if any(p.lower() in PROTECTED or p.lower().startswith((".env", ".swarm", ".swarm-migration",
                                                          "credentials.", "secrets.", "id_rsa."))
           or p.lower().endswith((".pem", ".key", ".pfx", ".p12", ".kdbx")) for p in parts):
        raise PermissionError("Protected paths require separate owner action.")
    if value.lower().startswith("scripts/swarm") or value.lower().startswith("scripts/start-qwen"):
        raise PermissionError("SWARM control files require separate owner action.")
    path = ROOT.joinpath(*parts)
    reserved = getattr(os.path, "isreserved", lambda _: False)(path)
    if reserved or path.resolve() != path:
        raise PermissionError("Links and paths outside the workspace are forbidden.")
    if path.exists() and (not (path.is_file() or path.is_dir()) or
                          (path.is_file() and path.stat().st_nlink > 1)):
        raise PermissionError("Special files and hard links are forbidden.")
    return path
