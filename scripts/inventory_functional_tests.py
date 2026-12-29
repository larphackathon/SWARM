"""Inventory unittest definitions without importing or executing test modules."""
import ast
import json
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[1]


def inventory():
    selection = runpy.run_path(str(ROOT / "scripts/run_night_regression.py"))
    modules = set(selection["MODULES"])
    selected = {f"{prefix}.{name}" for prefix, names in selection["SELECTED"].items() for name in names}
    selected.update(selection["ISOLATED"])
    rows = []
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for cls in (node for node in tree.body if isinstance(node, ast.ClassDef)):
            for method in (node for node in cls.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                           and node.name.startswith("test_")):
                name = f"{path.stem}.{cls.name}.{method.name}"
                rows.append({"case": name, "selected": path.stem in modules or name in selected,
                             "decorators": len(method.decorator_list)})
    return rows


if __name__ == "__main__":
    print(json.dumps(inventory(), indent=2))
