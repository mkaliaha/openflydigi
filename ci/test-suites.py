#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Inventory custom script runners without importing Qt or device modules."""
import ast
from collections import Counter
from pathlib import Path
import sys


def unregistered(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(), filename=str(path))
    cases = [node.name for node in tree.body
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name.startswith("test_")]
    runners = [node for node in tree.body if isinstance(node, ast.FunctionDef)
               and node.name == "main"]
    references = {node.id for runner in runners for node in ast.walk(runner)
                  if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    return [case for case, count in Counter(cases).items()
            if case not in references or count != 1]


def main() -> None:
    inventory = {name: [] for name in ("backend", "models", "shell", "qml")}
    for line in Path("ci/test-suites").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            suite, script = line.split()
            inventory[suite].append(Path(script))
    expected = set(Path("tests").rglob("test_*.py"))
    assigned = Counter(path for suite in inventory.values() for path in suite)
    errors = [f"{path} assigned {assigned[path]} times"
              for path in sorted(expected | assigned.keys())
              if path not in expected or assigned[path] != 1]
    errors += [f"{path} duplicate or unregistered in main(): {case}"
               for path in sorted(expected) for case in unregistered(path)]
    if errors:
        sys.exit("\n".join(errors))
    if sys.argv[1:]:
        for script in inventory[sys.argv[1]]:
            print(script)


if __name__ == "__main__":
    main()
