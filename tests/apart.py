"""Keeps a test away from this copy's own answers, files and lists. Not a test itself."""
import json
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import auto_swarm_antigravity as antigravity  # noqa: E402
import auto_swarm_copilot as copilot  # noqa: E402
import auto_swarm_apps as apps  # noqa: E402
import auto_swarm_files as files  # noqa: E402
import auto_swarm_local as local  # noqa: E402
import auto_swarm_setup as setup  # noqa: E402


def apart(case, root, yes=True):
    """yes: the owner allowed everything that older versions used without asking."""
    (root / "setup.json").write_text(json.dumps({"version": 1, "done": yes, "answers": dict.fromkeys(setup.USED_BEFORE, "yes") if yes else {}}))
    for target, name, value in ((setup, "FILE", root / "setup.json"), (apps, "FILE", root / "apps" / "apps.json"), (apps, "VAULT_DIR", root / "apps" / "vault"), (local, "FILE", root / "local.json"), (files, "FILES_DIR", root / "files"), (antigravity, "STATE_FILE", root / "antigravity.json"), (antigravity, "WORK_DIR", root / "antigravity-cli"), (copilot, "STATE_FILE", root / "copilot.json"), (copilot, "WORK_DIR", root / "copilot-cli")):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        case.addCleanup(patcher.stop)
