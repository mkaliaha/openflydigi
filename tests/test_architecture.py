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


def annotation_imports(tree):
    """GUI reports and jobs annotate their receiving ports under TYPE_CHECKING."""
    return {item for guard in ast.walk(tree) if isinstance(guard, ast.If)
            and isinstance(guard.test, ast.Name) and guard.test.id == "TYPE_CHECKING"
            for branch in guard.body for item in ast.walk(branch)
            if isinstance(item, (ast.Import, ast.ImportFrom))}


def imports(tree, package):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node, alias.name, None
        elif isinstance(node, ast.ImportFrom):
            parent = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                child = parent + "." + alias.name
                if child in MODULES:
                    yield node, child, None
                else:
                    yield node, parent, alias.name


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

    def test_dualsense_clients_and_proxy_load_independently(self):
        proxy = ("usbip", "ds5_usbip", "host.privilege", "pad_mask", "runtime.usbip_relay")
        clients = ("runtime.relay_client", "runtime.controller_relay", "runtime.legacy_feedback", "ds5_apex6")
        for modules, excluded in ((clients, proxy), (proxy, clients)):
            with self.subTest(modules=modules):
                subprocess.run([sys.executable, "-c", f"""
from importlib import import_module
import sys
for name in {modules!r}:
    import_module("flydigi." + name)
loaded = [name for name in {excluded!r} if "flydigi." + name in sys.modules]
assert not loaded, loaded
"""], cwd=ROOT, check=True)

    def test_no_private_module_helpers_across_boundaries(self):
        layers = {"application", "codecs", "domain", "drivers", "storage", "runtime", "host"}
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

    def test_gui_delegates_controller_access_and_firmware_policy(self):
        # The worker may hold a handle and report errors. Only the backend
        # can claim the device, inspect its framing or decide firmware gates.
        private = {"dialect", "dirty_domains", "THIRD_PARTY_MIN_FIRMWARE"}
        operations = {"claim", "read_ram", "write_ram", "read_uid", "verify_handle",
                      "global_field", "version_at_least"}
        for module, path in MODULES.items():
            if not module.startswith("gui."):
                continue
            tree = ast.parse(path.read_bytes(), str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute):
                    self.assertNotIn(node.attr, private | operations, (module, node.lineno, node.attr))
                elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("flydigi"):
                    for alias in node.names:
                        self.assertNotIn(alias.name, private | operations, (module, node.lineno, alias.name))
                elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                      and node.func.id in {"getattr", "hasattr"} and len(node.args) > 1
                      and isinstance(node.args[1], ast.Constant)):
                    self.assertNotIn(node.args[1].value, private, (module, node.lineno))

    def test_dependencies(self):
        graph = TopologicalSorter()
        for module, path in MODULES.items():
            package = module if path.stem == "__init__" else module.rpartition(".")[0]
            source = module.removeprefix("flydigi.")
            layer = source.split(".")[0]
            tree = ast.parse(path.read_bytes(), str(path))
            annotations = annotation_imports(tree) if module.startswith("gui.") else set()
            for node, target, name in imports(tree, package):
                root = target.split(".")[0]
                dependency = target.removeprefix("flydigi.")
                other = dependency.split(".")[0]
                edge = source, dependency
                if other == "mock" and root == "flydigi" and layer != "mock":
                    self.assertEqual(source, "drivers.bus", edge)
                if module.startswith("gui."):
                    self.assertFalse(target.startswith("flydigi.cli"), edge)
                    if module.startswith("gui.jobs."):
                        self.assertFalse(target.startswith("gui.models"), edge)
                    if module in {"gui.jobs.requests", "gui.navigation_policy", "gui.models.mapping_editor"}:
                        self.assertNotIn(root, {"PySide6", "PyQt6"}, edge)
                if module.startswith("flydigi"):
                    if source in {"device", "blobs", "charger", "gpa6", "usbip"}:
                        self.assertNotIn(other, {"drivers", "registry"}, edge)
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
                if other in {"application", "domain", "codecs", "storage", "drivers", "runtime", "host"} and layer != other:
                    self.assertFalse((name or "").startswith("_"), (edge, name))
                if target in MODULES and module != target and node not in annotations:
                    graph.add(module, target)
        graph.prepare()


if __name__ == "__main__":
    unittest.main()
