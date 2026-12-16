#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Self-test for the device-settings block: command 3, 19, 20..23 and 29.

The load-bearing case is `test_the_reply_a_real_pad_gave_decodes_feature_by_feature`,
which decodes the thirteen bytes a wired Apex 5 actually answered and checks
every field against the table in docs/protocol/settings.md. The rest goes through
the fake pad, which models two things the hardware taught us: a command-19 reply
echoes the value and never the sub-id, and an unsupported setting acknowledges
without changing anything.
"""
from collections import deque
import contextlib
import io
import os
import runpy
import sys
from threading import Event
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flydigi import blobs, device, gpa6, registry, settings
from flydigi.application.settings import SettingCancelled, SettingChange, set_setting, set_settings
from flydigi.drivers.settings import LegacySettings
from tests.apex6_cli import settings_port
from flydigi.mock.apex6 import FakeApex6
from tests.fake_pad import FakePad

PASSED = []
FAILED = []

# The reply an Apex 5 gave, recorded in docs/protocol/settings.md. Everything here
# that claims to know a bit position is checked against this rather than against
# the fake, which was written from the same understanding and so cannot confirm
# it.
HARDWARE_REPLY = bytes([90, 165, 3, 1, 0, 251, 123, 1, 0, 15, 0, 2, 17])


def check(name, condition, detail=""):
    (PASSED if condition else FAILED).append(name)
    if not condition:
        print(f"  FAIL {name} {detail}")


# -- reading ---------------------------------------------------------------


def test_the_reply_a_real_pad_gave_decodes_feature_by_feature():
    state = settings.parse_status(HARDWARE_REPLY)
    # supported 251 = everything but motion debounce; enabled 123 = the same
    # set with the status bar off.
    for name in ("quick_switch", "xbox_home", "mapping_switch", "stick_debounce",
                 "auto_calibration", "stick_rebound", "status_bar_always_on"):
        check(f"{name} is supported", state[f"{name}_usable"], str(state))
    check("motion debounce is not supported", not state["motion_debounce_usable"])
    check("audio is not supported", not state["audio_usable"])
    check("the always-on display is supported", state["always_on_usable"])

    check("quick switch was on", state["quick_switch"])
    check("the status bar was off", not state["status_bar_always_on"])
    check("the panel was dark when idle", not state["always_on"])

    check("sleep time is 15 minutes", state["sleep_minutes"] == 15,
          str(state["sleep_minutes"]))
    check("report rate reads 0", state["report_rate"] == 0)
    check("precision reads 2", state["precision"] == 2)
    check("sensitivity reads 17", state["sensitivity"] == 17)


def test_precision_is_in_declaration_order_not_by_bit_depth():
    """The trap in `JoystickPrecision`: 9- and 11-bit were added after 8/10/12.

    So the pad's 2 is 10-bit. A mapping that assumed the number climbs with
    resolution would call it 12-bit, which is the wrong answer by two bits and
    reads as plausible.
    """
    check("2 is 10-bit", settings.precision_name(2) == "10-bit",
          settings.precision_name(2))
    check("3 is 12-bit", settings.precision_name(3) == "12-bit")
    check("4 is 9-bit, not 16", settings.precision_name(4) == "9-bit",
          settings.precision_name(4))
    check("7 is 16-bit", settings.precision_name(7) == "16-bit")
    check("0 is not a resolution", "unknown" in settings.precision_name(0),
          settings.precision_name(0))
    check("a value off the end does not raise", "unknown" in settings.precision_name(99))


def test_sensitivity_and_report_rate_read_as_words():
    check("17 is Middle", settings.sensitivity_name(17) == "Middle")
    check("14 is Highest", settings.sensitivity_name(14) == "Highest")
    check("20 is Lowest", settings.sensitivity_name(20) == "Lowest")
    check("1 is 1000 Hz", settings.report_rate_hz(1) == 1000)
    check("8 is 125 Hz", settings.report_rate_hz(8) == 125)
    # 0 is what this pad reports and is not in Flydigi's map. None, rather than
    # a guessed 1000: the endpoints argue for "default" but nothing measures it.
    check("0 is not a documented rate", settings.report_rate_hz(0) is None)

    described = settings.describe(settings.parse_status(HARDWARE_REPLY))
    check("the block describes itself",
          described == {"sleep": "15 min", "report_rate": "default (0)",
                        "precision": "10-bit", "sensitivity": "Middle"},
          str(described))
    never = dict(settings.parse_status(HARDWARE_REPLY), sleep_minutes=0)
    check("sleep 0 is never", settings.describe(never)["sleep"] == "never")


def test_a_short_or_foreign_reply_is_refused():
    for body, why in ((HARDWARE_REPLY[:9], "a truncated reply"),
                      (bytes([90, 165, 19, 1, 0, 1, 0, 0, 0, 0, 0, 0, 0]),
                       "some other command's reply")):
        try:
            settings.parse_status(body)
            check(f"{why} is refused", False)
        except settings.SettingsError:
            check(f"{why} is refused", True)


def test_reading_from_a_pad_that_says_nothing_raises():
    class Silent:
        def send(self, buf, wait=0.3, until=None):
            return []

    try:
        settings.read_status(Silent())
        check("silence is an error, not an empty block", False)
    except settings.SettingsError as exc:
        check("silence is an error, not an empty block", "asleep" in str(exc), str(exc))


# -- the sub-command map ---------------------------------------------------


def test_sub_ids_and_bit_positions_are_one_list_read_twice():
    """Sub-id N is bit N-1. Asserted, because the two are used far apart.

    The decoder derives the bit from the sub-id, so this is what stops a
    renumbering from silently moving every feature one place along.
    """
    check("quick switch is sub 1", settings.SUB_IDS["quick_switch"] == 1)
    check("the status bar is sub 8", settings.SUB_IDS["status_bar_always_on"] == 8)
    check("the always-on display is sub 9", settings.SUB_IDS["always_on"] == 9)
    check("audio is sub 10", settings.SUB_IDS["audio"] == 10)
    check("ten features, no more", len(settings.FEATURES) == 10)

    # Every feature's own bit, one at a time: a reply with just that bit set
    # must decode to that feature and nothing else. The bit is worked out here
    # from the rule rather than from the module's own helper, so this checks the
    # decoder against the wire layout instead of against itself.
    for name, sub_id in settings.SUB_IDS.items():
        body = bytearray(13)
        body[0], body[1], body[2] = 90, 165, settings.CMD_STATUS
        if sub_id <= 8:
            body[6] = 1 << (sub_id - 1)          # data[6]: the first enabled byte
        else:
            body[8] = 1 << (sub_id - 9)          # data[8]: the second
        state = settings.parse_status(bytes(body))
        on = [key for key in settings.FEATURES if state[key]]
        check(f"bit for {name} decodes alone", on == [name], str(on))


def test_a_setting_write_is_the_packet_flydigi_builds():
    """Command 19 is `[4]=4, [5]=subId, [6]=value, [7]=crc`."""
    buf = blobs.build(settings.CMD_SETTING,
                      bytes([settings.SUB_QUICK_SWITCH, 1]))
    check("command byte", buf[3] == 19, str(buf[3]))
    check("length counts itself and the command", buf[4] == 4, str(buf[4]))
    check("sub-id then value", (buf[5], buf[6]) == (1, 1))
    check("checksum at 7", buf[7] == device.checksum(buf, 3, 7), buf[:9].hex())

    sleep = blobs.build(settings.CMD_SLEEP, bytes([30]))
    check("a standalone command is one byte shorter", sleep[4] == 3, str(sleep[4]))
    check("value then checksum", (sleep[5], sleep[6]) == (30, device.checksum(sleep, 3, 6)))

    restart = blobs.build(settings.CMD_RESTART)
    check("restart takes no argument", restart[4] == 2, str(restart[4]))
    check("restart's checksum lands at 5",
          restart[5] == device.checksum(restart, 3, 5))


# -- writing ---------------------------------------------------------------


def test_each_feature_writes_and_reads_back():
    pad = FakePad()
    check("quick switch starts on", settings.read_status(pad)["quick_switch"])
    state = settings.apply(pad, "quick_switch", False)
    check("turning it off takes", not state["quick_switch"], str(state))
    check("and nothing else moved", state["stick_debounce"] and state["mapping_switch"])
    state = settings.apply(pad, "quick_switch", True)
    check("and back on", state["quick_switch"])


def test_an_unsupported_setting_acks_and_does_nothing():
    """The pad's rule everywhere: an ACK means the firmware parsed the packet.

    Motion debounce is unsupported on this pad, and the write is still
    acknowledged -- so a caller trusting the ACK would report a feature this
    hardware does not have as switched on.
    """
    pad = FakePad()
    check("the pad acknowledges it",
          settings.set_feature(pad, settings.SUB_MOTION_DEBOUNCE, True))
    state = settings.read_status(pad)
    check("and it is still off", not state["motion_debounce"])
    check("and still unsupported", not state["motion_debounce_usable"])


def test_the_numeric_settings_go_through_their_own_commands():
    pad = FakePad()
    state = settings.apply(pad, "sleep_minutes", 30)
    check("sleep time is written", state["sleep_minutes"] == 30, str(state["sleep_minutes"]))
    check("the pad holds it", pad.sleep_minutes == 30)

    state = settings.apply(pad, "precision", 3)
    check("precision is written", state["precision"] == 3)
    check("and reads as 12-bit", settings.precision_name(state["precision"]) == "12-bit")

    state = settings.apply(pad, "sensitivity", 14)
    check("sensitivity is written", state["sensitivity"] == 14)
    check("and reads as Highest", settings.sensitivity_name(state["sensitivity"]) == "Highest")

    state = settings.apply(pad, "report_rate", 1)
    check("report rate is written", state["report_rate"] == 1)
    check("and reads as 1000 Hz", settings.report_rate_hz(state["report_rate"]) == 1000)


def test_sleep_time_is_clamped_to_what_the_picker_offers():
    pad = FakePad()
    settings.set_sleep_minutes(pad, 999)
    check("an hour is the ceiling", pad.sleep_minutes == settings.SLEEP_MAX_MINUTES,
          str(pad.sleep_minutes))
    settings.set_sleep_minutes(pad, -5)
    check("and never is the floor", pad.sleep_minutes == 0, str(pad.sleep_minutes))


def test_applying_an_unknown_name_raises_rather_than_writing_nothing():
    """A typo has to be loud. Otherwise it writes nothing, reads the block back
    unchanged, and hands the caller a success."""
    pad = FakePad()
    try:
        settings.apply(pad, "quick_swtich", True)
        check("an unknown setting is refused", False)
    except settings.SettingsError as exc:
        check("an unknown setting is refused", "no such setting" in str(exc), str(exc))


def test_restart_is_acknowledged():
    pad = FakePad()
    check("the pad takes command 29", settings.restart(pad))
    check("and counted it", pad.restarts == 1)


def test_restart_refuses_a_replacement_after_opening():
    tool = os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools", "flydigi-settings")
    pad = FakePad()
    original = registry.open_verified_legacy

    def replaced(*args, **kwargs):
        selected = original(*args, **kwargs)
        pad.uid = "ff" * 13
        return selected

    with patch.object(sys, "argv", [tool, "--device", pad.path, "restart"]), \
            patch.object(registry, "open_verified_legacy", side_effect=replaced), \
            patch.object(registry, "open_pad", return_value=pad), \
            contextlib.redirect_stderr(io.StringIO()):
        check("restart refuses the replacement", runpy.run_path(tool)["main"]() == 1
              and pad.restarts == 0)


def test_the_screen_bits_are_the_same_block_narrowed():
    """The screen page and this one read one reply, not two.

    `flydigi/screen.py` narrows rather than decoding again, so a bit position
    cannot drift between them -- this is what asserts the two agree.
    """
    from flydigi import screen

    pad = FakePad()
    settings.apply(pad, "always_on", True)
    settings.apply(pad, "status_bar_always_on", True)
    whole = settings.read_status(pad)
    narrow = screen.read_screen_status(pad)
    check("the display bit agrees", narrow["always_on"] == whole["always_on"] is True)
    check("the status bar bit agrees",
          narrow["status_bar_always_on"] == whole["status_bar_always_on"] is True)
    check("and so does what is supported",
          narrow["status_bar_usable"] == whole["status_bar_always_on_usable"] is True)


def test_cli_validates_values_and_reports_actual_state():
    def command(*args, model=128):
        tool = os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools", "flydigi-settings")
        pad = FakePad(device_type=model)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", [tool, "--device", pad.path, *args]), \
                patch("flydigi.registry.open_pad", return_value=pad), \
                patch.object(pad, "send", wraps=pad.send) as send, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                runpy.run_path(tool, run_name="__main__")
            except SystemExit as exc:
                status = exc.code
        return status, [call.args[0][3] for call in send.call_args_list], out.getvalue(), err.getvalue()

    for args in (("sleep", "-1"), ("sleep", "61"), ("xbox-home", "off"), ("report-rate", "500")):
        result, trace, _, _ = command(*args)
        check(f"{args} rejected before mutation", result == 2 and set(trace) <= {1, 4}, str(trace))
    result, trace, out, err = command("motion-debounce", "on")
    check("acknowledged unsupported switch is reported as unconfirmed",
          result == 1 and "unsupported" in out and "unconfirmed" in err, str(trace))
    result, trace, out, err = command("quick-switch", "off")
    check("one write reads back the observed setting",
          result == 0 and not err and trace.count(19) == 1 and trace[-1] == 3
          and "off" in out.split("quick-switch")[1].splitlines()[0], str(trace))
    for flag in ("status-bar", "always-on"):
        result, trace, _, err = command(flag, "on", model=130)
        check(f"screenless {flag} is refused before command 19",
              result == 1 and "screen" in err and set(trace) <= {1, 4}, str(trace))
        result, trace, _, err = command(flag, "on")
        check(f"screen-equipped {flag} reaches the controller",
              result == 0 and not err and trace.count(19) == 1, str(trace))


def test_screen_only_features_follow_verified_model():
    pad = FakePad(device_type=130)
    state = settings.read_status(pad)
    for name in ("always_on", "status_bar_always_on"):
        check(f"screenless fixture does not advertise {name}", not state[name + "_usable"])
        # Even a misleading support mask cannot authorize a screen write.
        with patch.object(pad, "UNSUPPORTED", ()), patch.object(pad, "send", wraps=pad.send) as send:
            try:
                set_setting(SettingChange(pad.uid, name, True), LegacySettings(pad))
            except settings.SettingsError:
                check(f"verified model gates {name}", all(c.args[0][3] in (1, 4) for c in send.call_args_list))
            else:
                check(f"refuse {name} without a screen", False)
    shared = set_setting(SettingChange(pad.uid, "quick_switch", False), LegacySettings(pad))
    check("shared settings stay available", shared.confirmed)
    receiver = FakePad(device_type=128, wired=False)
    result = set_setting(SettingChange(receiver.uid, "always_on", True), LegacySettings(receiver))
    check("screen toggle does not require the wired upload path", result.confirmed)


def test_setting_operation_checks_intent_and_identity_before_writing():
    pad = FakePad()
    port = LegacySettings(pad)
    request = SettingChange(pad.uid, "quick_switch", False)
    with patch.object(pad, "send", wraps=pad.send) as send:
        for changes in ((), (request, request), (SettingChange(pad.uid[:10], "quick_switch", False),),
                        (SettingChange(pad.uid, "quick_switch", 1),),
                        (SettingChange(pad.uid, "sleep_minutes", False),),
                        (SettingChange(pad.uid, "sleep_time", 15),)):
            try:
                set_settings(changes, port)
                check(f"refuse {changes}", False)
            except ValueError:
                check(f"refuse {changes} before opening", not send.called)
        try:
            set_setting(SettingChange("ff" * 13, "quick_switch", False), port)
            check("refuse a stale selection", False)
        except device.DeviceNotFound:
            check("refuse a stale selection", all(c.args[0][3] in (1, 4) for c in send.call_args_list))


def test_a_failed_readback_never_redispatches_the_setting():
    pad = FakePad()
    with patch.object(settings, "read_status", side_effect=OSError("readback lost")), \
            patch.object(settings, "set_feature", wraps=settings.set_feature) as setter:
        try:
            set_setting(SettingChange(pad.uid, "quick_switch", False), LegacySettings(pad))
            check("surface a failed readback", False)
        except OSError as exc:
            check("surface a failed readback", str(exc) == "readback lost")
    check("one request dispatches once even on read failure",
          setter.call_count == 1 and settings.read_status(pad)["quick_switch"] is False)


def test_gpa6_setting_requires_a_restorable_original_field():
    # Decoding 2 for display yields False. Neither a false no-op nor a
    # rollback that writes 0 would correctly represent this unknown value.
    for wanted in (False, True):
        pad = FakeApex6()
        pad.global_data[6] = 2
        try:
            set_setting(SettingChange(pad.uid, "quick_switch", wanted), settings_port(pad))
            check(f"refuse unrecognized source byte before setting {wanted}", False)
        except gpa6.ProtocolError:
            check(f"refuse unrecognized source byte before setting {wanted}",
                  pad.global_data[6] == 2 and not any(cmd == 0xa0 for cmd, _ in pad.history))


def test_retired_selection_cancels_dispatch_after_verification():
    retired = Event()
    legacy = FakePad()
    send = legacy.send

    def retire_on_uid(packet, **kwargs):
        response = send(packet, **kwargs)
        if packet[3] == 4:
            retired.set()
        return response

    with patch.object(legacy, "send", side_effect=retire_on_uid) as writes:
        try:
            set_setting(SettingChange(legacy.uid, "quick_switch", False),
                        LegacySettings(legacy, cancelled=retired))
            check("legacy dispatch cancelled after UID verification", False)
        except SettingCancelled:
            check("legacy dispatch cancelled after UID verification", retired.is_set()
                  and all(c.args[0][3] in (1, 4) for c in writes.call_args_list))

    retired.clear()
    apex = FakeApex6()
    read_ram = gpa6.Protocol.read_ram

    def retire_after_baseline(protocol, ram_id, **kwargs):
        block = read_ram(protocol, ram_id, **kwargs)
        retired.set()
        return block

    with patch.object(gpa6.Protocol, "read_ram", retire_after_baseline):
        try:
            set_setting(SettingChange(apex.uid, "quick_switch", False),
                        settings_port(apex, cancelled=retired))
            check("Apex dispatch cancelled after global read", False)
        except gpa6.ProtocolError as exc:
            check("Apex dispatch cancelled after global read", retired.is_set() and "cancelled" in str(exc)
                  and not any(cmd == 0xa0 for cmd, _ in apex.history))


def test_retiring_after_a_lost_reply_never_cancels_rollback():
    retired = Event()
    pad = FakeApex6()
    before = bytes(pad.global_data)
    pad.faults[0xa0] = deque(["drop"])
    write = gpa6.Protocol.set_global

    def retire_on_write(protocol, field, data, **kwargs):
        try:
            return write(protocol, field, data, **kwargs)
        finally:
            retired.set()

    with patch.object(gpa6.Protocol, "set_global", retire_on_write):
        try:
            set_setting(SettingChange(pad.uid, "quick_switch", False),
                        settings_port(pad, cancelled=retired))
            check("lost ACK surfaced after retirement", False)
        except gpa6.ReplyTimeout:
            check("lost ACK surfaced after retirement", retired.is_set())
    check("retirement allows exact rollback without repeating the edit",
          bytes(pad.global_data) == before and sum(cmd == 0xa0 for cmd, _ in pad.history) == 2)


def main():
    for test in (test_cli_validates_values_and_reports_actual_state,
                 test_screen_only_features_follow_verified_model,
                 test_setting_operation_checks_intent_and_identity_before_writing,
                 test_a_failed_readback_never_redispatches_the_setting,
                 test_gpa6_setting_requires_a_restorable_original_field,
                 test_retired_selection_cancels_dispatch_after_verification,
                 test_retiring_after_a_lost_reply_never_cancels_rollback,
                 test_the_reply_a_real_pad_gave_decodes_feature_by_feature,
                 test_precision_is_in_declaration_order_not_by_bit_depth,
                 test_sensitivity_and_report_rate_read_as_words,
                 test_a_short_or_foreign_reply_is_refused,
                 test_reading_from_a_pad_that_says_nothing_raises,
                 test_sub_ids_and_bit_positions_are_one_list_read_twice,
                 test_a_setting_write_is_the_packet_flydigi_builds,
                 test_each_feature_writes_and_reads_back,
                 test_an_unsupported_setting_acks_and_does_nothing,
                 test_the_numeric_settings_go_through_their_own_commands,
                 test_sleep_time_is_clamped_to_what_the_picker_offers,
                 test_applying_an_unknown_name_raises_rather_than_writing_nothing,
                 test_restart_is_acknowledged,
                 test_restart_refuses_a_replacement_after_opening,
                 test_the_screen_bits_are_the_same_block_narrowed):
        test()
    total = len(PASSED) + len(FAILED)
    print(f"\n{len(PASSED)}/{total} passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
