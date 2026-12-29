# Testing

These checks are for people who change SWARM. They need a copy of the repository from
GitHub: the ZIP that people download has no `tests` folder. Run everything from the
repository folder, with Python 3.11 or newer.

```powershell
py -m unittest discover -s tests
```

The tests use made-up provider answers. They need no keys and contact no cloud
service. Four tests are skipped when the private benchmark files are absent.

| Check | Command |
| --- | --- |
| One area | `py -m unittest tests.test_mission` |
| Secrets, personal paths and broken links | `py scripts/audit_release.py` |
| Python syntax | `py -m compileall -q scripts tests` |
| Interface syntax | `node --check` on each file in `scripts/ide_assets/*.js` |
| Older dashboard | `node --test tests/dashboard_ui.test.js` |

| Tests | Cover |
| --- | --- |
| `test_mission.py` | Planning, repair, review, resume, undo, model changes |
| `test_ide_server.py` | Unlocking, private data, previews, terminal |
| `test_auto_swarm.py` | Model ranking, limits, file safety |
| `test_work_record.py` | Handoffs and outside changes |

Continuous integration runs the tests on Windows with Python 3.11 and 3.14, and the
other checks on Linux.

## What the tests cannot show

They do not prove that a real provider answers. After changing model calls, run one
small mission with a connected account. Report what you ran and what you did not.

The older workflow has its own setup in `config/swarm-providers.example.json`, which has every route turned off.
