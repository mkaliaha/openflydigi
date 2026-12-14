#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Check source dependencies, including deferred imports in functions."""
import ast
from graphlib import TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULES = {".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__"): path
           for package in ("flydigi", "gui") for path in (ROOT / package).rglob("*.py")}
# Remove an edge when its last caller migrates. Even within an existing cycle
# every other edge must still form an acyclic graph.
DEFERRED = {
    ("host_client", "dsmode"), ("host_client", "setup"),
    ("xhaptics_presets", "xhaptics_games"),
}


def imports(tree, package):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, None
        elif isinstance(node, ast.ImportFrom):
            parent = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                child = parent + "." + alias.name
                if child in MODULES:
                    yield child, None
                else:
                    yield parent, alias.name


class ArchitectureTests(unittest.TestCase):
    def test_pure_imports_do_not_initialize_real_or_simulated_devices(self):
        subprocess.run([sys.executable, "-c", """
import sys
import flydigi.application.settings
import flydigi.application.legacy_profiles
import flydigi.application.apex_profiles
import flydigi.domain.vader5
import flydigi.domain.devices
assert not any(mod in sys.modules for mod in (
    'flydigi.device', 'flydigi.mock', 'flydigi.registry', 'PySide6'))
assert flydigi.device.Controller
"""], cwd=ROOT, check=True)

    def test_no_private_module_helpers_across_boundaries(self):
        layers = {"application", "codecs", "domain", "drivers", "storage"}
        for module, path in MODULES.items():
            package = module if path.stem == "__init__" else module.rpartition(".")[0]
            tree = ast.parse(path.read_bytes(), str(path))
            own = module.removeprefix("flydigi.").split(".")[0]
            aliases = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    parent = resolve_name("." * node.level + (node.module or ""), package)
                    for alias in node.names:
                        aliases[alias.asname or alias.name] = parent + "." + alias.name
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.asname:
                            aliases[alias.asname] = alias.name
            for node in ast.walk(tree):
                if not isinstance(node, ast.Attribute) or not isinstance(node.value, ast.Name):
                    continue
                target = aliases.get(node.value.id)
                if target not in MODULES:
                    continue
                layer = target.removeprefix("flydigi.").split(".")[0]
                if layer in layers and own != layer and not node.attr.startswith("__"):
                    self.assertFalse(node.attr.startswith("_"), (module, node.lineno, target, node.attr))

    def test_dependencies(self):
        graph, deferred = TopologicalSorter(), set()
        for module, path in MODULES.items():
            package = module if path.stem == "__init__" else module.rpartition(".")[0]
            source = module.removeprefix("flydigi.")
            layer = source.split(".")[0]
            for target, name in imports(ast.parse(path.read_bytes(), str(path)), package):
                root = target.split(".")[0]
                dependency = target.removeprefix("flydigi.")
                other = dependency.split(".")[0]
                edge = source, dependency
                if module.startswith("gui."):
                    self.assertFalse(target.startswith("flydigi.cli"), edge)
                    if module.startswith("gui.jobs."):
                        self.assertFalse(target.startswith("gui.models"), edge)
                    if module in {"gui.jobs.requests", "gui.navigation_policy", "gui.models.mapping_editor"}:
                        self.assertNotIn(root, {"PySide6", "PyQt6"}, edge)
                if module.startswith("flydigi"):
                    if source in {"device", "blobs", "charger"}:
                        self.assertNotIn(other, {"mock", "drivers", "registry"}, edge)
                    self.assertNotIn(root, {"gui", "PySide6", "PyQt6", "tools"}, edge)
                    if root == "flydigi" and layer != "cli":
                        self.assertNotEqual(other, "cli", edge)
                    if root == "flydigi" and layer in {"domain", "codecs"}:
                        self.assertIn(other, {"codecs", "domain"}, edge)
                    if root == "flydigi" and layer == "drivers":
                        self.assertNotEqual(other, "storage", edge)
                    if root == "flydigi" and layer == "application":
                        self.assertIn(other, {"application", "domain", "codecs"}, edge)
                    if layer in {"domain", "codecs"}:
                        self.assertNotIn(root, {"argparse", "os", "pathlib", "subprocess", "fcntl"}, edge)
                    if root == "flydigi" and layer == "storage":
                        self.assertIn(other, {"storage", "domain", "codecs"}, edge)
                if other in {"application", "domain", "codecs", "storage", "drivers"} and layer != other:
                    self.assertFalse((name or "").startswith("_"), (edge, name))
                if root == "flydigi" and module != target:
                    if edge in DEFERRED:
                        deferred.add(edge)
                    else:
                        graph.add(source, dependency)
        self.assertEqual(DEFERRED, deferred, "retire unused cycle exceptions")
        graph.prepare()


if __name__ == "__main__":
    unittest.main()
