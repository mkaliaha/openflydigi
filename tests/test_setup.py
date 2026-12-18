#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Setup policy from captured facts, without probing devices or the user manager."""
from contextlib import ExitStack
from dataclasses import replace
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import host_client
from flydigi.host import commands, environment, install, probes, readiness, runtime, services, templates

BOOT = 'ATTRS{idVendor}=="ffaa", ATTRS{idProduct}=="5555", TAG+="uaccess"'
SAMPLE = readiness.Snapshot(
    packaged=False,
    rules=readiness.Rules("/etc/sample", (BOOT, "pad"), (BOOT,), False),
    pads=(), docks=(), vhci=readiness.Driver.AVAILABLE, events=(),
    helper=readiness.Helper(local=False, detector_present=False, flatpak=False, version=1),
    desktop=readiness.Desktop("/menu", exists=False, current=False),
)


def checklist(**values):
    return {row.id: row for row in readiness.checks(replace(SAMPLE, **values))}


class ChecklistTests(unittest.TestCase):
    def test_absence_and_failed_detection_have_distinct_status(self):
        rows = checklist()
        self.assertEqual(list(rows), ["hidraw", "screen", "dock", "vhci", "input", "rules", "unit",
                                      "desktop", "enabled", "running"])
        for key in ("hidraw", "screen", "dock", "input", "unit", "enabled", "running"):
            self.assertEqual(rows[key].state, readiness.SKIP)
        self.assertEqual(rows["unit"].fix, "install-unit")
        helper = replace(SAMPLE.helper, owner="Source installer", detection_error="detector unavailable")
        rows = checklist(helper=helper)
        self.assertEqual(rows["unit"].state, readiness.OK)
        self.assertEqual(rows["detection"].state, readiness.FAIL)
        self.assertEqual(rows["enabled"].state, readiness.UNKNOWN)
        self.assertEqual(rows["running"].state, readiness.UNKNOWN)
        rows = checklist(helper=replace(helper, detection_error=None, enabled=False, running=True))
        self.assertEqual((rows["enabled"].state, rows["running"].state), (readiness.SKIP, readiness.OK))

    def test_bootloader_rules_are_independent_of_full_rules(self):
        screen = readiness.Screen("Desk", supported=True, wired=True)
        pad = readiness.Device("Pad", readiness.Access("/pad"), screen)
        rows = checklist(pads=(pad,))
        self.assertEqual(rows["screen:/pad"].state, readiness.OK)
        self.assertEqual(rows["rules"].state, readiness.FAIL)
        self.assertEqual(rows["vhci"].state, readiness.OK)
        rows = checklist(pads=(pad,), rules=replace(SAMPLE.rules, installed=()))
        self.assertEqual(rows["screen:/pad"].fix, "install-rules")
        rows = checklist(pads=(replace(pad, access=readiness.Access("/pad", denied=True)),))
        self.assertNotIn("screen:/pad", rows)
        self.assertEqual(rows["hidraw:/pad"].fix, "install-rules")

    def test_package_and_flatpak_never_offer_source_registration(self):
        helper = replace(SAMPLE.helper, local=True, owner="host", current=True)
        rows = checklist(packaged=True, helper=helper, events=(("/event", False),))
        for key in ("rules", "unit", "desktop", "input"):
            self.assertEqual(rows[key].state, readiness.FAIL)
            self.assertIsNone(rows[key].fix)
        self.assertIn("seat access", rows["input"].detail)
        self.assertIn("overrides the package", rows["unit"].detail)
        self.assertIsNone(checklist(helper=replace(SAMPLE.helper, flatpak=True))["unit"].fix)

    def test_missing_and_stale_local_registrations_offer_only_owned_repairs(self):
        for helper in (replace(SAMPLE.helper, detector_present=True),
                       replace(SAMPLE.helper, local=True, owner="old")):
            unit = checklist(helper=helper)["unit"]
            self.assertEqual((unit.state, unit.fix), (readiness.FAIL, "install-unit"))
        incompatible = replace(SAMPLE.helper, error="Upgrade the host package")
        self.assertIsNone(checklist(helper=incompatible)["unit"].fix)

    def test_access_denial_does_not_trigger_a_controller_probe(self):
        with patch.object(probes.bus, "find_nodes", side_effect=[["/pad"], []]), \
                patch.object(probes.device, "hid_name", return_value="Desk"), \
                patch.object(probes.registry, "probe") as probe, \
                patch.object(probes.os, "open", side_effect=PermissionError), \
                patch.object(probes, "_events", return_value=[]), \
                patch.object(probes, "_helper", return_value=SAMPLE.helper), \
                patch.object(probes, "_vhci", return_value=SAMPLE.vhci), \
                patch.object(probes, "desktop", return_value=SAMPLE.desktop), \
                patch.object(probes, "rules", return_value=SAMPLE.rules):
            rows = probes.checks()
        self.assertEqual(rows[0].fix, "install-rules")
        self.assertNotIn("uhid", {row.id for row in rows})
        probe.assert_not_called()


class EnvironmentTests(unittest.TestCase):
    def test_container_mask_wins_over_packaged_rules_even_if_dangling(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mask = root / environment.RULES_TARGET.lstrip("/")
            package = root / "usr/lib/udev/rules.d" / templates.RULES_NAME
            for path in (mask, package):
                path.parent.mkdir(parents=True)
            package.write_bytes(Path(environment.RULES_SOURCE).read_bytes())
            with patch.object(environment, "HOST_ROOT", directory), patch.object(environment, "is_container", return_value=True):
                self.assertTrue(probes.rules_installed())
                mask.symlink_to(root / "absent")
                self.assertEqual(probes.installed_rules_path(), environment.RULES_TARGET)
                self.assertFalse(probes.rules_installed())

    def test_old_local_rule_overrides_new_package_until_refreshed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / environment.RULES_TARGET.lstrip("/")
            package = root / "usr/lib/udev/rules.d" / templates.RULES_NAME
            for path in (local, package):
                path.parent.mkdir(parents=True)
            rules = Path(environment.RULES_SOURCE).read_text()
            self.assertNotIn("uhid", rules)
            self.assertIn('SUBSYSTEM=="input", ATTRS{name}=="Wireless Controller*", TAG+="uaccess"', rules)
            package.write_text(rules)
            local.write_text(rules + 'KERNEL=="uhid", TAG+="uaccess"\n')
            with patch.object(environment, "host_path", side_effect=lambda path: str(root / path.lstrip("/"))):
                outdated = probes.rules()
                self.assertEqual(outdated.path, environment.RULES_TARGET)
                self.assertEqual(checklist(rules=outdated)["rules"].fix, "install-rules")
                self.assertEqual(checklist(rules=outdated, packaged=True)["rules"].state, readiness.FAIL)
                local.write_text(rules)
                self.assertTrue(probes.rules_installed())

    def test_packaged_desktop_does_not_use_checkout_or_container(self):
        with patch.object(environment, "PACKAGED", True), patch.object(environment, "container_name") as box:
            self.assertEqual(environment.desktop_exec(), templates.PACKAGE_LAUNCHER)
            box.assert_not_called()

    def test_service_files_follow_manifest_and_quote_host_paths(self):
        with patch.object(environment, "CURRENT", Path("/user home/$USER/10%/current")), \
                patch.object(environment, "host_python", return_value="/usr/bin/python3"):
            files = environment.registration_files()
        self.assertIn(f'$$USER/10%%/current/tools/{commands.DAEMON}"', files[environment.UNIT_PATH])
        self.assertIn(f'$$USER/10%%/current/tools/{commands.SERVICE}"', files[environment.HELPER_UNIT])
        self.assertIn("SystemdService=" + templates.HELPER_SERVICE, files[environment.ACTIVATION])
        self.assertIn(f"$USER/10%/current/tools/{commands.SERVICE}'", files[environment.ACTIVATION])

    def test_appimage_action_and_launcher_keep_their_distinct_entry_points(self):
        with patch.object(environment, "APPIMAGE", "/tmp/Game Pad.AppImage"), \
                patch.object(environment, "host_python", return_value="/host/python"):
            for action, script in commands.HOST_ACTIONS.items():
                argv = environment.escalation_for("/checkout/tools/" + script, "arg")
                self.assertEqual(argv[:2], ["/host/python", "-I"])
                self.assertEqual(argv[-2:], [action, "arg"])
            for name in ("flydigi-ds5", "flydigi-ds5-usbip"):
                argv = environment.escalation_for("/checkout/tools/" + name, "--dump")
                self.assertEqual(argv[-2:], ["relay", "--dump"])
        command = templates.shell_command("/checkout", "/tmp/Game Pad.AppImage", extract=True)
        self.assertIn("exec '/tmp/Game Pad.AppImage' --appimage-extract-and-run", command)
        self.assertNotIn("checkout", command)


class PackagedRulesTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.local = root / "etc" / templates.RULES_NAME
        self.local.parent.mkdir()
        self.package = root / "usr" / templates.RULES_NAME
        self.package.parent.mkdir()
        self.data = Path(environment.RULES_SOURCE).read_bytes()
        self.package.write_bytes(self.data)
        self.local.write_bytes(self.data)
        source = root / "source"
        source.symlink_to(self.package)
        self.other = root / "run.rules"
        self.obsolete = root / "99-flydigi-apex5.rules"
        stack.enter_context(patch.multiple(
            environment, PACKAGED=True, APPIMAGE=None, is_container=lambda: False, is_flatpak=lambda: False,
            RULES_SOURCE=str(source), RULES_TARGET=str(self.local), PACKAGE_RULES=str(self.package),
            INTERMEDIATE_RULES=(str(self.other),), STALE_RULES=str(self.obsolete)))
        self.run = stack.enter_context(patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
            [], 0, "", "")))

    def row(self):
        return checklist(packaged=True, rules=probes.rules())["rules"]

    def test_equal_copy_still_blocks_updates_and_can_be_backed_up_repeatedly(self):
        backups = set()
        for _ in range(2):
            self.local.write_bytes(self.data)
            row = self.row()
            self.assertEqual((row.state, row.fix), (readiness.FAIL, "use-packaged-rules"))
            self.assertIn("Future changes", row.detail)
            backup = Path(install.use_packaged_rules())
            self.assertEqual(backup.parent, self.local.parent)
            self.assertEqual(backup.suffix, ".bak")
            backups.add(backup)
            self.assertFalse(self.local.exists())
            self.assertEqual(self.row().state, readiness.OK)
            self.assertEqual(probes.installed_rules_path(), str(self.package))
            with self.assertRaises(RuntimeError):
                install.use_packaged_rules()
        self.assertEqual(len(backups), 2)
        for backup in backups:
            self.assertEqual(backup.read_bytes(), self.data)
        self.assertEqual([call.args[0] for call in self.run.call_args_list], [("udevadm", "control", "--reload")] * 2)

    def test_known_prior_copy_and_recheck_after_authorization(self):
        previous = self.data + b'KERNEL=="uhid", TAG+="uaccess"\n'
        self.local.write_bytes(previous)
        with patch.object(probes, "_BETA_RULES_SHA256", hashlib.sha256(previous).hexdigest()):
            self.assertEqual(self.row().fix, "use-packaged-rules")
            install.request_rules(capture=True, action="use-packaged-rules")
            self.run.assert_called_once_with(["pkexec", environment.SETUP_CLI, "use-packaged-rules"],
                                             capture_output=True, text=True, timeout=300)
            self.local.write_bytes(previous + b"# site policy\n")
            self.assertIsNone(self.row().fix)
            with self.assertRaises(RuntimeError):
                install.use_packaged_rules()
        self.assertEqual(self.run.call_count, 1)
        self.assertEqual(self.local.read_bytes(), previous + b"# site policy\n")

    def test_overrides_needing_review_never_prompt_or_move(self):
        def refused():
            row = self.row()
            self.assertEqual((row.state, row.fix), (readiness.FAIL, None))
            self.assertIn("manually", row.detail)
            with self.assertRaises(RuntimeError):
                install.request_rules(capture=True, action="use-packaged-rules")
            with self.assertRaises(RuntimeError):
                install.use_packaged_rules()
            self.run.assert_not_called()

        self.local.write_bytes(self.data + b"# local note\n")
        refused()
        self.assertEqual(self.local.read_bytes(), self.data + b"# local note\n")
        self.local.unlink()
        for target in (self.package, "/dev/null", self.other):
            self.local.symlink_to(target)
            refused()
            self.assertTrue(self.local.is_symlink())
            self.local.unlink()
        self.local.write_bytes(self.data)
        for conflict in (self.other, self.obsolete):
            conflict.write_bytes(self.data)
            refused()
            self.assertEqual(conflict.read_bytes(), self.data)
            conflict.unlink()
        self.package.unlink()
        refused()
        self.assertEqual(self.local.read_bytes(), self.data)

    def test_source_and_appimage_cannot_switch(self):
        for image in (None, "/tmp/test.AppImage"):
            with patch.multiple(environment, PACKAGED=False, APPIMAGE=image):
                self.assertIsNone(probes.rules().override)
                with self.assertRaises(RuntimeError):
                    install.request_rules(capture=True, action="use-packaged-rules")
                with self.assertRaises(RuntimeError):
                    install.use_packaged_rules()
        self.run.assert_not_called()
        self.assertTrue(self.local.exists())

    def test_reload_failure_or_shadowing_restores_local_copy(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, "", "reload failed")
        with self.assertRaisesRegex(RuntimeError, "reload failed"):
            install.use_packaged_rules()
        self.assertEqual(self.local.read_bytes(), self.data)

        def shadow(*args, **kwargs):
            self.other.write_bytes(self.data)
            return subprocess.CompletedProcess([], 0, "", "")

        self.run.side_effect = shadow
        with self.assertRaisesRegex(RuntimeError, "did not take effect"):
            install.use_packaged_rules()
        self.assertEqual(self.local.read_bytes(), self.data)
        self.assertEqual(self.package.read_bytes(), self.data)

    def test_change_during_move_is_restored_for_manual_review(self):
        move = Path.replace

        def edit_then_move(path, backup):
            path.write_text("# edited during the switch")
            return move(path, backup)

        with patch.object(Path, "replace", edit_then_move), self.assertRaisesRegex(RuntimeError, "changed"):
            install.use_packaged_rules()
        self.assertEqual(self.local.read_text(), "# edited during the switch")
        self.assertIsNone(self.row().fix)

    def test_failed_switch_never_clobbers_a_new_override(self):
        def replace_during_reload(*args, **kwargs):
            self.local.write_text("# new override")
            return subprocess.CompletedProcess([], 0, "", "")

        self.run.side_effect = replace_during_reload
        with self.assertRaisesRegex(RuntimeError, "Could not restore") as error:
            install.use_packaged_rules()
        self.assertEqual(self.local.read_text(), "# new override")
        backup, = self.local.parent.glob("*.bak")
        self.assertIn(str(backup), str(error.exception))
        self.assertEqual(backup.read_bytes(), self.data)


class InstallTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.home = self.root / "user home"
        self.units = self.home / "services"
        self.units.mkdir(parents=True)
        self.library = self.home / "runtime"
        self.current = self.library / "current"
        self.worker = self.units / templates.SERVICE
        self.helper = self.units / templates.HELPER_SERVICE
        self.activation = self.root / "dbus" / templates.ACTIVATION_NAME
        self.source = self.root / "source"
        for folder in ("tools", "flydigi", "bin"):
            (self.source / folder).mkdir(parents=True)
        for name in (*commands.HOST_SCRIPTS, "unrelated"):
            (self.source / "tools" / name).write_bytes(name.encode())
        self.rules = self.root / "rules" / templates.RULES_NAME
        self.desktop = self.root / "apps" / templates.DESKTOP_NAME
        stack.enter_context(patch.multiple(
            environment, ROOT=str(self.source), PACKAGED=False, APPIMAGE=None,
            RUNTIME_DIR=self.library, CURRENT=self.current, UNIT_PATH=self.worker,
            ACTIVATION=self.activation, HELPER_UNIT=self.helper,
            DESKTOP_DIR=str(self.desktop.parent), DESKTOP_PATH=str(self.desktop),
            STALE_DESKTOP=str(self.desktop.with_name("obsolete.desktop")),
            RULES_TARGET=str(self.rules), STALE_RULES=str(self.rules.with_name("obsolete.rules")),
            INTERMEDIATE_RULES=(), PACKAGE_RULES=str(self.root / "vendor.rules"), is_container=lambda: False,
            is_flatpak=lambda: False, host_python=lambda: "/usr/bin/python3", container_name=lambda: None,
        ))
        self.ctl = stack.enter_context(patch.object(services, "systemctl"))
        self.reload = stack.enter_context(patch.object(services, "reload_activation"))
        self.info = stack.enter_context(patch.object(host_client, "info"))
        self.run = stack.enter_context(patch.object(subprocess, "run"))

    def test_source_registration_uses_only_declared_runtime_and_optional_voice(self):
        self.info.side_effect = [host_client.MissingHelper(), "Source", "Source"]
        install.install_unit()
        previous = runtime.selected()
        self.assertEqual({p.name for p in (self.current / "tools").iterdir()}, set(commands.HOST_SCRIPTS))
        self.assertFalse((self.current / "bin").exists())
        for name in (commands.RENDERER, commands.VOICE_LIB):
            (self.source / "bin" / name).write_bytes(name.encode())
        install.install_unit()
        for name in (commands.RENDERER, commands.VOICE_LIB):
            self.assertEqual((self.current / "bin" / name).read_bytes(), name.encode())
        self.assertFalse(previous.exists())
        self.assertTrue(self.worker.exists() and self.helper.exists() and self.activation.exists())
        self.ctl.assert_called_with("try-restart", templates.SERVICE)
        install.remove_unit()
        self.assertFalse(self.current.is_symlink())
        self.assertFalse(any(path.exists() for path in (self.worker, self.helper, self.activation)))

    def test_malformed_reply_on_first_registration_restores_exact_legacy_files(self):
        before = b"# Generated by flydigi.setup -- legacy unit\r\n"
        self.worker.write_bytes(before)
        self.info.side_effect = [host_client.MissingHelper(), ValueError("invalid reply")]
        with self.assertRaisesRegex(ValueError, "invalid reply"):
            install.install_unit()
        self.assertEqual(self.worker.read_bytes(), before)
        self.assertFalse(self.activation.exists())
        self.assertFalse(self.helper.exists())
        self.assertFalse(self.current.is_symlink())
        self.assertEqual(list(self.library.glob("runtime-*")), [])
        self.ctl.assert_called_with("stop", templates.HELPER_SERVICE)

    def test_interrupted_upgrade_restores_previous_registration_and_generation(self):
        self.info.side_effect = [host_client.MissingHelper(), "Source"]
        install.install_unit()
        previous = runtime.selected()
        original = self.worker.read_bytes() + b"# previous\n"
        self.worker.write_bytes(original)
        self.reload.side_effect = [KeyboardInterrupt, None]
        with self.assertRaises(KeyboardInterrupt):
            install.install_unit()
        self.assertEqual(runtime.selected(), previous)
        self.assertEqual(list(self.library.glob("runtime-*")), [previous])
        self.assertEqual(self.worker.read_bytes(), original)
        self.ctl.assert_called_with("restart", templates.HELPER_SERVICE)

    def test_failed_detector_restart_restores_only_known_active_detector(self):
        self.info.side_effect = [host_client.MissingHelper(), "Source", "Source", "Source", "Source"]
        install.install_unit()
        previous = runtime.selected()

        def fail_upgrade(action, *args):
            if action == "try-restart":
                raise RuntimeError("detector restart failed")

        self.ctl.side_effect = fail_upgrade
        for state in (True, False, None):
            self.ctl.reset_mock()
            error = RuntimeError("unknown state") if state is None else None
            with self.subTest(state=state), patch.object(services, "detector_state", return_value=state, side_effect=error):
                with self.assertRaisesRegex(RuntimeError, "detector restart failed"):
                    install.install_unit()
                self.assertEqual(runtime.selected(), previous)
                commands = [call.args[0] for call in self.ctl.call_args_list if call.args[-1] == templates.SERVICE]
                self.assertEqual(commands, ["try-restart", "restart"] if state else ["try-restart"])

    def test_unowned_paths_and_failed_staging_do_not_change_services(self):
        self.worker.write_text("manual unit")
        for action in (install.install_unit, install.remove_unit):
            with self.assertRaisesRegex(RuntimeError, "package manager"):
                action()
        self.assertEqual(self.worker.read_text(), "manual unit")
        self.worker.unlink()
        self.current.mkdir()
        with self.assertRaisesRegex(RuntimeError, "package manager"):
            install.install_unit()
        self.assertTrue(self.current.is_dir())
        self.info.assert_not_called()
        self.current.rmdir()
        self.info.side_effect = host_client.MissingHelper()
        (self.source / "tools" / commands.DAEMON).unlink()
        with self.assertRaises(FileNotFoundError):
            install.install_unit()
        self.ctl.assert_not_called()
        self.reload.assert_not_called()
        self.assertEqual(list(self.library.glob("runtime-*")), [])

    def test_packaged_setup_refuses_source_changes_before_any_host_call(self):
        actions = (install.install_unit, install.remove_unit, install.install_desktop,
                   install.remove_desktop, install.install_rules, install.remove_rules,
                   lambda: install.request_rules(capture=True),
                   lambda: install.request_rules(capture=True, action="remove-rules"))
        with patch.object(environment, "PACKAGED", True):
            for action in actions:
                with self.subTest(action=action), self.assertRaisesRegex(RuntimeError, "package manager"):
                    action()
        self.assertFalse(self.library.exists() or self.desktop.exists() or self.rules.exists())
        self.run.assert_not_called()
        self.info.assert_not_called()
        self.ctl.assert_not_called()

    def test_authorization_keeps_terminal_prompts_visible_and_captures_gui_output(self):
        with patch.object(environment, "escalation", return_value=["test", "install-rules"]):
            install.request_rules(capture=False)
            self.run.assert_called_once_with(["test", "install-rules"], capture_output=False, text=True, timeout=None)
            install.request_rules(capture=True)
            self.run.assert_called_with(["test", "install-rules"], capture_output=True, text=True, timeout=300)

    def test_source_and_appimage_remove_only_the_local_copy(self):
        data = Path(environment.RULES_SOURCE).read_bytes()
        package = Path(environment.PACKAGE_RULES)
        self.rules.parent.mkdir()
        self.run.return_value = subprocess.CompletedProcess([], 0, "", "")
        for image in (None, "/tmp/test.AppImage"):
            with self.subTest(image=image), patch.object(environment, "APPIMAGE", image):
                if image:
                    package.write_bytes(data)
                self.rules.write_bytes(data)
                row = checklist(rules=probes.rules())["rules"]
                self.assertEqual((row.state, row.fix, row.removal_path), (readiness.OK, None, str(self.rules)))
                install.request_rules(capture=True, action="remove-rules")
                argv = self.run.call_args.args[0]
                if image:
                    self.assertEqual(argv, ["/usr/bin/python3", "-I", str(self.source / "host-action.py"),
                                            "setup", "remove-rules"])
                else:
                    self.assertEqual(argv, ["pkexec", environment.SETUP_CLI, "remove-rules"])
                self.run.reset_mock()
                self.assertEqual(install.remove_rules(), str(self.rules))
                self.run.assert_called_once_with(("udevadm", "control", "--reload"),
                                                 capture_output=True, text=True, timeout=60)
                self.assertEqual(list(self.rules.parent.iterdir()), [])
                current = probes.rules()
                self.assertFalse(current.removable)
                self.assertEqual(current.current, bool(image))
                if image:
                    self.assertEqual(current.path, str(package))
                    self.assertEqual(package.read_bytes(), data)
                with self.assertRaises(RuntimeError):
                    install.remove_rules()

    def test_older_local_copy_offers_refresh_and_optional_removal(self):
        previous = b"old rules\n"
        self.rules.parent.mkdir()
        self.rules.write_bytes(previous)
        with patch.object(probes, "_BETA_RULES_SHA256", hashlib.sha256(previous).hexdigest()):
            row = checklist(rules=probes.rules())["rules"]
            self.assertEqual((row.state, row.fix, row.removal_path),
                             (readiness.FAIL, "install-rules", str(self.rules)))
            self.run.return_value = subprocess.CompletedProcess([], 1, "", "reload failed")
            with self.assertRaisesRegex(RuntimeError, "reload failed"):
                install.remove_rules()
            self.assertEqual(self.rules.read_bytes(), previous)
            self.assertEqual(list(self.rules.parent.iterdir()), [self.rules])

    def test_removal_preserves_missing_custom_and_linked_rules(self):
        def refused():
            self.assertIsNone(checklist(rules=probes.rules())["rules"].removal_path)
            with self.assertRaises(RuntimeError):
                install.request_rules(capture=True, action="remove-rules")
            with self.assertRaises(RuntimeError):
                install.remove_rules()

        self.rules.parent.mkdir()
        refused()
        for target in (environment.RULES_SOURCE, "/dev/null", self.root / "missing"):
            self.rules.symlink_to(target)
            refused()
            self.assertTrue(self.rules.is_symlink())
            self.rules.unlink()
        data = Path(environment.RULES_SOURCE).read_bytes()
        self.rules.write_bytes(data)
        install.request_rules(capture=True, action="remove-rules")
        self.run.reset_mock()
        self.rules.write_bytes(data + b"# site policy\n")
        refused()
        self.assertEqual(self.rules.read_bytes(), data + b"# site policy\n")
        self.run.assert_not_called()

    def test_launcher_and_rule_changes_stay_in_requested_locations(self):
        self.run.return_value = subprocess.CompletedProcess([], 0, "", "")
        self.assertEqual(install.install_desktop(), str(self.desktop))
        self.assertTrue(probes.desktop_installed())
        install.remove_desktop()
        self.assertFalse(self.desktop.exists())
        self.assertEqual(install.install_rules(), str(self.rules))
        self.assertEqual(self.rules.read_bytes(), Path(environment.RULES_SOURCE).read_bytes())
        self.assertEqual([call.args[0] for call in self.run.call_args_list[-2:]],
                         [("udevadm", "control", "--reload"), ("udevadm", "trigger")])
        self.run.return_value = subprocess.CompletedProcess([], 1, "", "reload failed")
        with self.assertRaisesRegex(RuntimeError, "reload failed"):
            install.install_rules()


if __name__ == "__main__":
    unittest.main()
