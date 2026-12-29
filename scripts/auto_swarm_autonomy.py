"""What SWARM may do on its own, what it asks about first, and what it leaves alone.

The owner sets a mode per feature. A mission can carry its own, and that wins for
that mission. Rows marked as locked are fixed rules: no setting changes them.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from auto_swarm_base import STATE_DIR, atomic_write_json, call_context, read_json

SETTINGS_FILE = STATE_DIR / "autonomy.json"

# id: (group, label, what automatic means, allowed modes, default)
FEATURES: dict[str, tuple[str, str, str, tuple[str, ...], str]] = {
    "account_switching": ("Accounts and models", "Switch account", "Go on with an account at another provider when one reaches its limit, is signed out or cannot be reached. A second account at the same provider never takes over for a limit.", ("auto", "off"), "auto"),
    "provider_selection": ("Accounts and models", "Choose the provider", "Move work to another provider. Off keeps a mission with the provider that answered first.", ("auto", "off"), "auto"),
    "model_selection": ("Accounts and models", "Choose the model", "Pick the best free model for each task. Off uses only models you preferred or fixed for a role.", ("auto", "off"), "auto"),
    "small_answers": ("Accounts and models", "Quick answers from this PC", "Let the AI on this PC answer greetings and simple questions while it runs. It hands everything else to the strongest AI available.", ("auto", "off"), "auto"),
    "claude_lead": ("Accounts and models", "Lead with Claude", "Answer you, and lead builds, with Claude Opus or Sonnet through your own Claude Code. This uses your Claude plan.", ("auto", "off"), "auto"),
    "local_start": ("Accounts and models", "Start a local model", "Off: you start and stop local models yourself, and missions use one only while it runs. Otherwise a mission may start one when no cloud model can take the work and enough memory is free.", ("auto", "ask", "off"), "off"),
    "build_start": ("Missions", "Start a build", "Start a build as soon as you ask for one. Ask shows you the idea first and waits for your OK.", ("auto", "ask"), "ask"),
    "file_editing": ("Missions", "Edit project files", "Write files in the mission's own project. Originals are kept, so Undo works.", ("auto", "ask"), "auto"),
    "testing": ("Missions", "Run tests", "Run the project's tests when you ask for them or a build needs them, and check that new files work.", ("auto", "ask"), "auto"),
    "task_reassignment": ("Missions", "Hand failed work to another specialist", "Give work that failed its checks to the Debugging Specialist. Off stops the mission so you can look.", ("auto", "ask", "off"), "auto"),
    "recovery": ("Missions", "Continue after a pause", "Continue a mission by itself when a resting model or account is available again.", ("auto", "off"), "auto"),
    "git_checkpoint": ("Git", "Save checkpoints", "In projects that use Git, keep a snapshot before and after each mission. Your branch and staged files stay as they are.", ("auto", "ask", "off"), "auto"),
}
LOCKED = (
    ("Git", "Push, merge or discard changes", "ask", "These reach other people or cannot be undone, so SWARM asks every time."),
    ("Git", "Force push or push to a protected branch", "ask", "SWARM asks every time and you type the branch name."),
    ("Computer", "Actions on this PC", "ask", "Set per action under Approvals. Some always need you."),
    ("Safety", "Paid model requests", "off", "SWARM uses an account that bills for each use only when you allow it for that account or choose it for a message, and stops at your number of requests a day. Everything else must be free or on your own plan."),
    ("Safety", "Change SWARM's protected core", "off", "Only you can, with the owner tool in your own terminal."),
)


def _clean(values: Any) -> dict[str, str]:
    return {k: v for k, v in values.items() if k in FEATURES and v in FEATURES[k][3]} if isinstance(values, dict) else {}


def load(path: Path | None = None) -> dict[str, str]:
    return {**{k: f[4] for k, f in FEATURES.items()}, **_clean(read_json(path or SETTINGS_FILE, {}))}


def save(updates: dict[str, Any], path: Path | None = None) -> dict[str, str]:
    bad = [k for k, v in updates.items() if k not in FEATURES or v not in FEATURES[k][3]]
    if bad:
        raise ValueError(f"Not a setting SWARM has: {', '.join(map(str, bad))[:200]}")
    atomic_write_json(path or SETTINGS_FILE, {**load(path), **updates})
    return load(path)


def mission_modes(values: Any) -> dict[str, str]:
    """A mission may be stricter or freer than the general setting, within the same allowed modes."""
    return _clean(values)


def mode(feature: str) -> str:
    """The mode that applies here and now: the running mission's own, else the general one."""
    return (call_context().get("autonomy") or {}).get(feature) or load()[feature]


def payload(mission: dict[str, str] | None = None) -> dict[str, Any]:
    now, own = load(), mission or {}
    rows = [{"id": k, "group": g, "label": label, "detail": detail, "modes": list(modes), "default": default, "mode": own.get(k) or now[k],
             "from_mission": k in own, "locked": False, "why_locked": None} for k, (g, label, detail, modes, default) in FEATURES.items()]
    rows += [{"id": f"locked-{i}", "group": g, "label": label, "detail": why, "modes": [m], "default": m, "mode": m, "from_mission": False, "locked": True, "why_locked": why}
             for i, (g, label, m, why) in enumerate(LOCKED, 1)]
    return {"features": rows}
