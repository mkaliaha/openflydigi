#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Setup policy from captured facts, without probing devices or the user manager."""
from contextlib import ExitStack, nullcontext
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
from flydigi.host import commands, environment, install, privilege, probes, readiness, runtime, services, templates

from tools import privileged

HELPER = Path(environment.ROOT) / "tools" / commands.PRIVILEGED


def authorize(action):
    return ["pkexec", "/usr/bin/python3", "-I", "-S", "-B", str(HELPER), action]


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
        self.assertEqual(rows["enabled"].state, readiness.SKIP)
        current = readiness.Autostart(readiness.Desktop("/login", True, True))
        self.assertEqual(checklist(autostart=current)["enabled"].state, readiness.OK)
        self.assertEqual(rows["running"].state, readiness.UNKNOWN)
        rows = checklist(helper=replace(helper, detection_error=None, running=True))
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
    def test_login_entry_launches_the_image_with_a_literal_path(self):
        from gi.repository import GLib

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "Pad's $HOME 10%.AppImage"
            image.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$LOG"\n')
            image.chmod(0o755)
            entry = GLib.KeyFile()
            with patch.object(environment, "APPIMAGE", str(image)):
                text = templates.tray_text(environment.desktop_exec(tray=True))
            entry.load_from_data(text, len(text.encode()), GLib.KeyFileFlags.NONE)
            command = entry.get_string("Desktop Entry", "Exec").replace("%%", "%")
            _, argv = GLib.shell_parse_argv(command)
            log = root / "launch"
            env = {"HOME": directory, "PATH": f"{root}:/usr/bin", "LOG": str(log)}
            subprocess.run(argv, env=env, check=True, timeout=5)
            self.assertEqual(log.read_text(), "--login-tray\n")

    def test_tray_entry_follows_the_desktop_installation(self):
        with patch.object(environment, "PACKAGED", True):
            self.assertEqual(environment.desktop_exec(tray=True), "/usr/bin/openflydigi --login-tray")
        with patch.object(environment, "container_name", return_value="games"), \
                patch.object(environment, "enter_command", return_value="toolbox run -c games"):
            text = templates.tray_text(environment.desktop_exec(tray=True))
            self.assertIn("Exec=toolbox run -c games bash -lc", text)
            self.assertIn("exec python3 -m gui --login-tray", text)
            self.assertNotIn("--login-tray", environment.desktop_exec())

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
        image = "/tmp/Game Pad.AppImage"
        with patch.object(environment, "APPIMAGE", image):
            self.assertEqual(environment.desktop_exec(), f"bash -lc \"exec '{image}'\"")
            for action in ("install-rules", "remove-rules", "attach-mask"):
                with privilege.command(action) as argv:
                    self.assertEqual(argv[:5], authorize(action)[:5])
                    self.assertEqual(argv[-1], action)
                    script = Path(argv[-2])
                    self.assertEqual(script.read_bytes(), HELPER.read_bytes())
                    work = script.parents[1]
                    files = {path.name for path in work.rglob("*") if path.is_file()}
                    expected = {commands.PRIVILEGED}
                    if action != "attach-mask":
                        expected.add(templates.RULES_NAME)
                    self.assertEqual(files, expected)
                self.assertFalse(work.exists())

    def test_container_crossing_precedes_authorization(self):
        for tool, flatpak in (("host-spawn", False), ("distrobox-host-exec", False), ("flatpak-spawn", True)):
            with patch.multiple(environment, is_container=lambda: True, is_flatpak=lambda: flatpak), \
                    patch("shutil.which", side_effect=lambda name: name == tool):
                prefix = [tool, "--host"] if flatpak else [tool]
                self.assertEqual(environment.on_host("relay", "--dump"), [*prefix, "relay", "--dump"])
                with privilege.command("install-rules") as argv:
                    self.assertEqual(argv, [*prefix, *authorize("install-rules")])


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
        stack.enter_context(patch.multiple(privileged, PACKAGED=True, LOCAL=self.local, PACKAGE=self.package,
                                           SOURCE=source, STALE=self.obsolete, INTERMEDIATE=(self.other,)))
        stack.enter_context(patch.object(privileged, "_in_container", return_value=False))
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
            backup = Path(privileged.use_packaged_rules())
            self.assertEqual(backup.parent, self.local.parent)
            self.assertEqual(backup.suffix, ".bak")
            backups.add(backup)
            self.assertFalse(self.local.exists())
            self.assertEqual(self.row().state, readiness.OK)
            self.assertEqual(probes.installed_rules_path(), str(self.package))
            with self.assertRaises(RuntimeError):
                privileged.use_packaged_rules()
        self.assertEqual(len(backups), 2)
        for backup in backups:
            self.assertEqual(backup.read_bytes(), self.data)
        self.assertEqual([call.args[0] for call in self.run.call_args_list], [("udevadm", "control", "--reload")] * 2)

    def test_known_prior_copy_and_recheck_after_authorization(self):
        previous = self.data + b'KERNEL=="uhid", TAG+="uaccess"\n'
        self.local.write_bytes(previous)
        with patch.object(probes, "_BETA_RULES_SHA256", hashlib.sha256(previous).hexdigest()), \
                patch.object(privileged, "BETA_SHA256", hashlib.sha256(previous).hexdigest()):
            self.assertEqual(self.row().fix, "use-packaged-rules")
            install.request_rules(capture=True, action="use-packaged-rules")
            self.run.assert_called_once_with(authorize("use-packaged-rules"),
                                             capture_output=True, text=True, timeout=300)
            self.local.write_bytes(previous + b"# site policy\n")
            self.assertIsNone(self.row().fix)
            with self.assertRaises(RuntimeError):
                privileged.use_packaged_rules()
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
                privileged.use_packaged_rules()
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
            with patch.multiple(environment, PACKAGED=False, APPIMAGE=image), patch.object(privileged, "PACKAGED", False):
                self.assertIsNone(probes.rules().override)
                with self.assertRaises(RuntimeError):
                    install.request_rules(capture=True, action="use-packaged-rules")
                with self.assertRaises(RuntimeError):
                    privileged.use_packaged_rules()
        self.run.assert_not_called()
        self.assertTrue(self.local.exists())

    def test_reload_failure_or_shadowing_restores_local_copy(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, "", "reload failed")
        with self.assertRaisesRegex(RuntimeError, "reload failed"):
            privileged.use_packaged_rules()
        self.assertEqual(self.local.read_bytes(), self.data)

        def shadow(*args, **kwargs):
            self.other.write_bytes(self.data)
            return subprocess.CompletedProcess([], 0, "", "")

        self.run.side_effect = shadow
        with self.assertRaisesRegex(RuntimeError, "did not take effect"):
            privileged.use_packaged_rules()
        self.assertEqual(self.local.read_bytes(), self.data)
        self.assertEqual(self.package.read_bytes(), self.data)

    def test_change_during_move_is_restored_for_manual_review(self):
        move = Path.replace

        def edit_then_move(path, backup):
            path.write_text("# edited during the switch")
            return move(path, backup)

        with patch.object(Path, "replace", edit_then_move), self.assertRaisesRegex(RuntimeError, "changed"):
            privileged.use_packaged_rules()
        self.assertEqual(self.local.read_text(), "# edited during the switch")
        self.assertIsNone(self.row().fix)

    def test_failed_switch_never_clobbers_a_new_override(self):
        def replace_during_reload(*args, **kwargs):
            self.local.write_text("# new override")
            return subprocess.CompletedProcess([], 0, "", "")

        self.run.side_effect = replace_during_reload
        with self.assertRaisesRegex(RuntimeError, "Could not restore") as error:
            privileged.use_packaged_rules()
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
        self.tray = self.root / "autostart" / templates.TRAY_NAME
        stack.enter_context(patch.multiple(
            environment, ROOT=str(self.source), PACKAGED=False, APPIMAGE=None,
            RUNTIME_DIR=self.library, CURRENT=self.current, UNIT_DIR=self.units, UNIT_PATH=self.worker,
            ACTIVATION=self.activation, HELPER_UNIT=self.helper,
            DESKTOP_DIR=str(self.desktop.parent), DESKTOP_PATH=str(self.desktop), TRAY_PATH=self.tray,
            STALE_DESKTOP=str(self.desktop.with_name("obsolete.desktop")),
            RULES_TARGET=str(self.rules), STALE_RULES=str(self.rules.with_name("obsolete.rules")),
            INTERMEDIATE_RULES=(), PACKAGE_RULES=str(self.root / "vendor.rules"), is_container=lambda: False,
            is_flatpak=lambda: False, host_python=lambda: "/usr/bin/python3", container_name=lambda: None,
        ))
        stack.enter_context(patch.multiple(privileged, PACKAGED=False, LOCAL=self.rules,
                                           STALE=Path(environment.STALE_RULES), PACKAGE=Path(environment.PACKAGE_RULES)))
        stack.enter_context(patch.object(privileged, "_in_container", return_value=False))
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
            with self.subTest(state=state), patch.object(services, "detector_active", return_value=state, side_effect=error):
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
                   install.remove_desktop, privileged.install_rules, privileged.remove_rules,
                   lambda: install.request_rules(capture=True),
                   lambda: install.request_rules(capture=True, action="remove-rules"))
        with patch.object(environment, "PACKAGED", True), patch.object(privileged, "PACKAGED", True):
            for action in actions:
                with self.subTest(action=action), self.assertRaisesRegex(RuntimeError, "package manager"):
                    action()
        self.assertFalse(self.library.exists() or self.desktop.exists() or self.rules.exists())
        self.run.assert_not_called()
        self.info.assert_not_called()
        self.ctl.assert_not_called()

    def test_authorization_keeps_terminal_prompts_visible_and_captures_gui_output(self):
        with patch.object(privilege, "command", return_value=nullcontext(["test", "install-rules"])):
            install.request_rules(capture=False)
            self.run.assert_called_once_with(["test", "install-rules"], capture_output=False, text=True, timeout=None)
            install.request_rules(capture=True)
            self.run.assert_called_with(["test", "install-rules"], capture_output=True, text=True, timeout=300)

    def test_source_and_appimage_remove_only_the_local_copy(self):
        data = Path(environment.RULES_SOURCE).read_bytes()
        package = Path(environment.PACKAGE_RULES)
        self.rules.parent.mkdir()
        self.run.return_value = subprocess.CompletedProcess([], 0, "", "")
        (self.source / "tools" / commands.PRIVILEGED).write_bytes(HELPER.read_bytes())
        for image in (None, "/tmp/test.AppImage"):
            with self.subTest(image=image), patch.object(environment, "APPIMAGE", image):
                if image:
                    package.write_bytes(data)
                self.rules.write_bytes(data)
                row = checklist(rules=probes.rules())["rules"]
                self.assertEqual((row.state, row.fix, row.removal_path), (readiness.OK, None, str(self.rules)))
                install.request_rules(capture=True, action="remove-rules")
                argv = self.run.call_args.args[0]
                self.assertEqual(argv[:5], authorize("remove-rules")[:5])
                self.assertEqual(Path(argv[-2]).name, commands.PRIVILEGED)
                self.assertEqual(argv[-1], "remove-rules")
                self.assertEqual(Path(argv[-2]).exists(), not image)
                self.run.reset_mock()
                self.assertEqual(privileged.remove_rules(), str(self.rules))
                self.run.assert_called_once_with(("udevadm", "control", "--reload"),
                                                 capture_output=True, text=True, timeout=60, env=privileged.SYSTEM_ENV,
                                                 stdin=subprocess.DEVNULL)
                self.assertEqual(list(self.rules.parent.iterdir()), [])
                current = probes.rules()
                self.assertFalse(current.removable)
                self.assertEqual(current.current, bool(image))
                if image:
                    self.assertEqual(current.path, str(package))
                    self.assertEqual(package.read_bytes(), data)
                with self.assertRaises(RuntimeError):
                    privileged.remove_rules()

    def test_older_local_copy_offers_refresh_and_optional_removal(self):
        previous = b"old rules\n"
        self.rules.parent.mkdir()
        self.rules.write_bytes(previous)
        with patch.object(probes, "_BETA_RULES_SHA256", hashlib.sha256(previous).hexdigest()), \
                patch.object(privileged, "BETA_SHA256", hashlib.sha256(previous).hexdigest()):
            row = checklist(rules=probes.rules())["rules"]
            self.assertEqual((row.state, row.fix, row.removal_path),
                             (readiness.FAIL, "install-rules", str(self.rules)))
            self.run.return_value = subprocess.CompletedProcess([], 1, "", "reload failed")
            with self.assertRaisesRegex(RuntimeError, "reload failed"):
                privileged.remove_rules()
            self.assertEqual(self.rules.read_bytes(), previous)
            self.assertEqual(list(self.rules.parent.iterdir()), [self.rules])

    def test_removal_preserves_missing_custom_and_linked_rules(self):
        def refused():
            self.assertIsNone(checklist(rules=probes.rules())["rules"].removal_path)
            with self.assertRaises(RuntimeError):
                install.request_rules(capture=True, action="remove-rules")
            with self.assertRaises(RuntimeError):
                privileged.remove_rules()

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

    def test_changed_rules_source_cannot_supply_installation_or_removal_data(self):
        self.rules.parent.mkdir()
        data = Path(environment.RULES_SOURCE).read_bytes() + b"# site policy\n"
        self.rules.write_bytes(data)
        source = self.root / "other.rules"
        source.write_bytes(data)
        with patch.object(privileged, "SOURCE", source):
            for operation in (privileged.install_rules, privileged.remove_rules):
                with self.assertRaisesRegex(RuntimeError, "bundled"):
                    operation()
            source.unlink()
            source.symlink_to(environment.RULES_SOURCE)
            with self.assertRaises(OSError):
                privileged.install_rules()
        self.assertEqual(self.rules.read_bytes(), data)
        self.run.assert_not_called()

    def test_desktop_autostart_is_independent_of_the_service_and_menu(self):
        self.assertTrue(install.set_login(True))
        self.assertIn(str(self.source), self.tray.read_text())
        self.assertIn("python3 -m gui --login-tray", self.tray.read_text())
        self.assertFalse(self.desktop.exists())
        original = self.tray.read_text()
        for disabled in ("Hidden=true", "X-GNOME-Autostart-enabled=false"):
            self.tray.write_text(original + disabled + "\n")
            self.assertEqual(checklist(autostart=probes.autostart())["enabled"].state, readiness.SKIP)
            install.migrate_login()
            self.assertEqual(self.tray.read_text(), original + disabled + "\n")
        self.assertTrue(install.set_login(True))
        self.assertFalse(install.set_login(False))
        self.assertFalse(self.tray.exists())
        install.migrate_login()
        self.assertFalse(self.tray.exists())
        self.ctl.assert_not_called()

    def legacy_login(self):
        self.worker.write_text(templates.unit_text("python3", "flydigid") + "\n[Install]\nWantedBy=default.target\n")
        link = environment.legacy_login_link()
        link.parent.mkdir()
        link.symlink_to("../" + templates.SERVICE)
        return link

    def test_login_migration_installs_the_gui_before_retiring_only_the_legacy_link(self):
        link = self.legacy_login()
        custom = self.units / "custom.target.wants" / templates.SERVICE
        custom.parent.mkdir()
        custom.symlink_to(self.worker)
        with patch.object(install, "_write", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                install.migrate_login()
        self.assertTrue(link.is_symlink())
        self.ctl.assert_not_called()
        install.migrate_login()
        self.assertTrue(probes.autostart().current)
        self.assertFalse(link.is_symlink())
        self.assertTrue(custom.is_symlink())
        self.ctl.assert_called_once_with("daemon-reload")
        self.tray.unlink()
        install.migrate_login()
        self.assertFalse(self.tray.exists())

    def test_migration_ignores_unowned_units_and_foreign_targets(self):
        link = self.legacy_login()
        self.worker.write_text("[Unit]\nDescription=Custom service\n")
        install.migrate_login()
        self.assertTrue(link.is_symlink())
        link.unlink()
        other = self.root / templates.SERVICE
        other.write_text(templates.unit_text("python3", "other"))
        link.symlink_to(other)
        install.migrate_login()
        self.assertTrue(link.is_symlink())
        self.assertFalse(self.tray.exists())
        self.ctl.assert_not_called()

    def test_packaged_legacy_link_respects_a_desktop_opt_out(self):
        link = self.legacy_login()
        link.unlink()
        link.symlink_to(templates.PACKAGE_UNIT)
        self.tray.parent.mkdir()
        self.tray.write_text("[Desktop Entry]\nHidden=true\n")
        with patch.object(environment, "host_path", return_value=str(self.worker)):
            install.migrate_login()
        self.assertFalse(link.is_symlink())
        self.assertEqual(self.tray.read_text(), "[Desktop Entry]\nHidden=true\n")
        row = checklist(autostart=probes.autostart())["enabled"]
        self.assertEqual((row.state, row.fix), (readiness.SKIP, None))

    def test_failed_legacy_removal_preserves_the_previous_desktop_setting(self):
        link = self.legacy_login()
        with patch.object(services, "remove_legacy_login", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                install.migrate_login()
            self.assertFalse(self.tray.exists())
            self.tray.write_text(templates.tray_text(environment.desktop_exec(tray=True)) + "Hidden=true\n")
            before = self.tray.read_bytes()
            for enabled in (True, False):
                with self.assertRaises(PermissionError):
                    install.set_login(enabled)
                self.assertEqual(self.tray.read_bytes(), before)
        install.migrate_login()
        self.assertFalse(link.is_symlink())
        self.assertFalse(probes.autostart().current)

    def test_offline_manager_cannot_resurrect_an_explicit_opt_out(self):
        install.set_login(True)
        link = self.legacy_login()
        self.ctl.side_effect = RuntimeError("offline")
        self.assertFalse(install.set_login(False))
        install.apply_launch_preference(False)
        self.assertFalse(link.is_symlink())
        self.assertFalse(self.tray.exists())

    def test_gui_preflight_fails_before_either_launcher_or_legacy_registration_changes(self):
        link = self.legacy_login()
        with patch.object(probes, "desktop_target_runs_the_app", return_value=False):
            for action in (install.install_desktop, install.migrate_login, lambda: install.set_login(True)):
                with self.assertRaisesRegex(RuntimeError, "PySide6"):
                    action()
        self.assertTrue(link.is_symlink())
        self.assertFalse(self.tray.exists() or self.desktop.exists())
        self.ctl.assert_not_called()

    def test_launch_reports_both_errors_and_runs_both_actions_independently(self):
        with patch.object(host_client, "set_detection", return_value=False) as detect, \
                patch.object(install, "migrate_login", side_effect=PermissionError("read-only")) as migrate:
            with self.assertRaisesRegex(RuntimeError, "did not start.*read-only"):
                install.apply_launch_preference(True)
            detect.assert_called_once_with(True)
            migrate.assert_called_once_with()
            with self.assertRaisesRegex(RuntimeError, "read-only"):
                install.apply_launch_preference(False)
            detect.assert_called_once_with(True)
            self.assertEqual(migrate.call_count, 2)

    def test_stale_login_targets_are_distinct_from_desktop_opt_out(self):
        image = self.root / "Old.AppImage"
        image.touch(mode=0o755)
        with patch.object(environment, "APPIMAGE", str(image)):
            self.assertTrue(install.set_login(True))
            image.unlink()
            self.assertFalse(probes.autostart().current)
            with self.assertRaisesRegex(RuntimeError, "AppImage"):
                install.set_login(True)
        row = checklist(autostart=probes.autostart())["enabled"]
        self.assertEqual((row.state, row.fix), (readiness.FAIL, "enable"))
        self.assertTrue(install.set_login(True))
        for line in ("/bin/true", environment.desktop_exec(), "other " + environment.desktop_exec(tray=True)):
            self.tray.write_text(templates.tray_text(line))
            self.assertFalse(probes.autostart().current)
        self.tray.write_text("[Desktop Entry]\nType=Application\nExec=/bin/true\n")
        row = checklist(autostart=probes.autostart())["enabled"]
        self.assertEqual((row.state, row.fix), (readiness.FAIL, None))

    def test_tray_and_menu_share_container_validation(self):
        with patch.object(environment, "container_name", return_value="games"):
            install.install_desktop()
            self.assertTrue(install.set_login(True))
        with patch.object(probes, "_container_exists", return_value=False):
            self.assertEqual(probes.desktop().stale_box, "games")
            self.assertEqual(probes.autostart().launcher.stale_box, "games")
            self.assertIn("games", checklist(autostart=probes.autostart())["enabled"].detail)

    def test_autostart_preserves_unmanaged_files(self):
        self.tray.parent.mkdir()
        self.tray.write_text("[Desktop Entry]\nHidden=true\n")
        for enabled in (True, False):
            with self.assertRaises(RuntimeError):
                install.set_login(enabled)
            self.assertEqual(self.tray.read_text(), "[Desktop Entry]\nHidden=true\n")
        self.tray.unlink()
        self.tray.symlink_to(self.desktop)
        with self.assertRaises(RuntimeError):
            install.set_login(True)
        self.assertTrue(self.tray.is_symlink())

    def test_launcher_and_rule_changes_stay_in_requested_locations(self):
        self.run.return_value = subprocess.CompletedProcess([], 0, "", "")
        self.assertEqual(install.install_desktop(), str(self.desktop))
        self.assertTrue(probes.desktop_installed())
        install.remove_desktop()
        self.assertFalse(self.desktop.exists())
        self.assertEqual(privileged.install_rules(), str(self.rules))
        self.assertEqual(self.rules.read_bytes(), Path(environment.RULES_SOURCE).read_bytes())
        self.assertEqual([call.args[0] for call in self.run.call_args_list[-2:]],
                         [("udevadm", "control", "--reload"), ("udevadm", "trigger")])
        self.run.return_value = subprocess.CompletedProcess([], 1, "", "reload failed")
        with self.assertRaisesRegex(RuntimeError, "reload failed"):
            privileged.install_rules()


if __name__ == "__main__":
    unittest.main()
