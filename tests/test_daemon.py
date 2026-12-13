#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""What the daemon does when there is more than one pad.

The split the whole feature turns on: **tier 1 goes to every pad that takes it,
every other tier goes to one.** The vibration bind is command 82 and nothing
else -- a pad-side setting driven by the pad's own rumble, with no host process
in the loop once written -- so two pads in a local co-op game both get adaptive
triggers and neither has to be chosen. A driver rewriting trigger effects at
20 Hz, or a relay presenting one DualSense, has to pick.

The Apex 5 adaptive-trigger engine runs against the mock bus.

    python3 tests/test_daemon.py
"""
import io
import json
import os
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flydigi import auto_apex5 as engine
from flydigi import games, identity, mock, prefs, registry   # noqa: E402
from tests import game_data

PASSED = []
FAILED = []

SPEC = {
    "hide_real": True,
    "devices": [
        {"kind": "pad", "code": "k5", "nickname": "Desk",
         "mac": "02:00:00:01"},
        {"kind": "pad", "code": "k5", "nickname": "Couch",
         "mac": "00:00:00:00"},
        # On the same desk and not driven by this project. It must be
        # enumerated, named, and left alone.
        {"kind": "pad", "code": "f5", "nickname": "Vader",
         "mac": "02:00:00:03"},
        {"kind": "dock", "type": 0},
    ],
}


def check(name, condition, detail=""):
    (PASSED if condition else FAILED).append(name)
    if not condition:
        print(f"  FAIL {name} {detail}")


def vibration_game(real_data):
    for game in game_data.game_list(real_data):
        if game.get("isVibration"):
            return game
    raise SystemExit("no vibration game in the gamelist -- run tools/fetch-configs")


def main():
    game = vibration_game(game_data.use_real_data())
    handle, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(handle, "w") as fh:
        json.dump(SPEC, fh)
    os.environ[mock.ENV] = path
    mock.reset()
    try:
        with patch.object(engine, "log"):
            run(game)
    finally:
        os.environ.pop(mock.ENV, None)
        mock.reset()
        os.unlink(path)
    print(f"{len(PASSED)}/{len(PASSED) + len(FAILED)} passed")
    return 1 if FAILED else 0


def check_game_detection():
    game = {"processGameName": "SHProto-Win64-Shipping"}
    other = {"processGameName": "OtherGame"}
    scanner = engine.Scanner(games.process_index([game, other]))
    exe = "SHProto-Win64-Shipping.exe"
    processes = {"10": {"comm": "sh", "cmdline": b"sh\0/game/" + exe.encode(), "maps": ""}}

    def proc_file(path, mode="r"):
        _, _, pid, field = path.split("/")
        if pid not in processes:
            raise FileNotFoundError(path)
        value = processes[pid][field]
        return io.BytesIO(value) if mode == "rb" else io.StringIO(value)

    with patch.object(os, "listdir", side_effect=lambda _: list(processes)), \
            patch("builtins.open", side_effect=proc_file):
        scanner.refresh()
        check("a shell carrying the game path cannot start Auto",
              scanner.candidate() == (None, None))
        processes["11"] = dict(comm="wine", cmdline=exe.encode() + b"\0/game/OtherGame.exe", maps="")
        scanner.refresh()
        check("Wine waits for game-process evidence", scanner.candidate() == (None, None))
        processes["11"]["comm"] = exe[:15]
        scanner.refresh()
        check("a truncated game process name starts a preset while the monitor waits",
              scanner.candidate() == (game, None) and scanner.is_running(game))
        processes["11"]["maps"] = f"1000-2000 r-xp 00000000 00:01 1 /game/{exe}\n"
        # Examine the argument for the other title first, regardless of Python's hash seed.
        names = engine.candidate_names
        with patch.object(engine, "candidate_names", side_effect=lambda pid: sorted(names(pid))):
            scanner.refresh()
        check("the mapped executable supplies the game PID", scanner.candidate() == (game, 11))
        del processes["11"]
        scanner.refresh()
        check("a surviving launcher cannot keep or restart the preset",
              not scanner.is_running(game) and scanner.candidate() == (None, None))


def run(game):
    check_game_detection()

    check("the pad is present when any pad is", engine.pad_present())

    # -- tier 1 fans out ---------------------------------------------------
    check("the bind is applied", engine.apply_for(game, "vibration"))
    pads = {registry.label(e): mock.instance(e["path"])
            for e in registry.list_pads(deep=True)}
    check("the first pad got it", pads["Desk"].live_binds != {},
          str(pads["Desk"].live_binds))
    check("and so did the second", pads["Couch"].live_binds != {},
          str(pads["Couch"].live_binds))
    check("both triggers on each",
          sorted(pads["Desk"].live_binds) == [1, 2], str(pads["Desk"].live_binds))
    check("the Vader was left alone", pads["Vader"].live_binds == {},
          str(pads["Vader"].live_binds))

    # -- and clearing has to reach every pad it wrote to --------------------
    #
    # What is asserted is the fan-out, not what the pad makes of it. `clear_all`
    # sends command **81** mode Normal, and a vibration bind is command **82**:
    # whether 81 undoes an 82 bind on hardware is unmeasured, and predates this.
    # A test that asserted it here would be inventing the answer, so it asserts
    # what is actually in question -- that the second pad is not forgotten.
    for pad in pads.values():
        pad.live_effects.clear()
    engine.clear_triggers()
    check("the first pad was told to clear",
          [mode for mode, _params in pads["Desk"].live_effects.values()] == [0, 0],
          str(pads["Desk"].live_effects))
    check("and so was the second",
          [mode for mode, _params in pads["Couch"].live_effects.values()] == [0, 0],
          str(pads["Couch"].live_effects))
    check("and the Vader was left alone here too",
          pads["Vader"].live_effects == {}, str(pads["Vader"].live_effects))

    # -- a pad that is away is not a failure -------------------------------
    spec = mock.spec()
    spec["devices"][1]["present"] = False
    check("applying still succeeds with one pad asleep",
          engine.apply_for(game, "vibration"))
    spec["devices"][1]["present"] = True

    spec["devices"][0]["present"] = False
    spec["devices"][1]["present"] = False
    check("and fails when no pad it drives is there",
          not engine.apply_for(game, "vibration"))
    check("even though a Vader is attached", engine.pad_present())
    spec["devices"][0]["present"] = True
    spec["devices"][1]["present"] = True

    # -- reconnects are per pad, even if another stays attached ------------
    # Native Vader discovery is healthy even though Auto cannot bind it.
    # The next stable-node poll must not repeat the legacy fallback probe.
    spec["devices"].append({"code": "f5", "dialect": "gpa6"})
    native = mock.instance(registry.nodes()[-1])
    bound = {}
    check("initial refresh records acknowledged pad identities",
          engine.refresh_bindings(game, bound), str(bound))
    check("a shallow native Vader probe caches an ineligible node without opening its editor",
          bound.get(engine._node_key(native.path), False) is None
          and list(native.history) == [(1, b"")], str(bound))
    desk_id = "mac:02:00:00:01"
    couch_id = "uid:" + pads["Couch"].uid
    check("the zero-MAC pad is recorded by UID alongside the MAC of the other pad",
          set(filter(None, bound.values())) == {desk_id, couch_id},
          str(bound))

    spec["devices"][1]["present"] = False
    engine.refresh_bindings(game, bound)
    check("only the disconnected pad is forgotten", set(filter(None, bound.values())) == {desk_id},
          str(bound))
    pads["Couch"].live_binds.clear()

    calls = []
    real_apply_game = engine.effects.apply_game

    def recording_apply(ctrl, selected_game):
        calls.append(ctrl.path)
        return real_apply_game(ctrl, selected_game)

    engine.effects.apply_game = recording_apply
    try:
        spec["devices"][1]["present"] = True
        engine.refresh_bindings(game, bound)
        engine.refresh_bindings(game, bound)
    finally:
        engine.effects.apply_game = real_apply_game
    check("the reconnected pad is rebound", pads["Couch"].live_binds != {},
          str(pads["Couch"].live_binds))
    check("only the reconnected pad is bound and the next poll does not rebind it",
          calls == [pads["Couch"].path], str(calls))

    with patch.object(registry, "probe", wraps=registry.probe) as probe:
        engine.refresh_bindings(game, bound)
        check("stable nodes need no controller queries", not probe.called)
    real_node_key = engine._node_key
    with patch.object(engine, "_node_key", side_effect=lambda path:
                      (path, 2) if path == pads["Desk"].path else real_node_key(path)), \
            patch.object(registry, "probe", wraps=registry.probe) as probe:
        engine.refresh_bindings(game, bound)
        check("reused node name triggers a fresh probe of just that pad",
              [call.args[0] for call in probe.call_args_list] == [pads["Desk"].path])

    calls.clear()
    engine.effects.apply_game = recording_apply
    try:
        engine.refresh_bindings(game, bound, reassert=True)
    finally:
        engine.effects.apply_game = real_apply_game
    check("reassert still rewrites every attached compatible pad",
          set(calls) == {pads["Desk"].path, pads["Couch"].path}, str(calls))
    check("only explicit reassertion repeats the native Vader probe",
          list(native.history) == [(1, b"")] * 2, str(native.history))

    # -- a partial or missing ACK stays eligible for the next poll ----------
    bound = {}
    attempts = 0

    def one_no_ack(ctrl, selected_game):
        nonlocal attempts
        if ctrl.path == pads["Couch"].path:
            attempts += 1
            if attempts == 1:
                return [("left", True), ("right", False)]
        return real_apply_game(ctrl, selected_game)

    engine.effects.apply_game = one_no_ack
    try:
        engine.refresh_bindings(game, bound)
        check("a partially acknowledged pad is not marked bound",
              couch_id not in bound.values(), str(bound))
        check("another pad can remain bound", desk_id in bound.values(), str(bound))
        engine.refresh_bindings(game, bound)
    finally:
        engine.effects.apply_game = real_apply_game
    check("the no-ACK pad is retried on the next poll", attempts == 2,
          f"attempts={attempts}")
    check("the retry records it after complete ACKs", couch_id in bound.values(),
          str(bound))

    check("a skipped side is allowed when another side ACKs",
          engine._binding_succeeded([("left", True), ("right", None)]))
    check("at least one side must be attempted",
          not engine._binding_succeeded([("left", None), ("right", None)]))

    engine.effects.apply_game = lambda _ctrl, _game: [
        ("left", False), ("right", None)]
    try:
        check("apply_for remains boolean and false without a complete ACK",
              engine.apply_for(game, "vibration") is False)
    finally:
        engine.effects.apply_game = real_apply_game

    # -- every other tier acts on one pad ----------------------------------
    argv = engine.driver_argv(game, "telemetry", "uid:abc123")
    check("a driver is told which pad", "--device" in argv, str(argv))
    check("and which one", argv[argv.index("--device") + 1] == "uid:abc123",
          str(argv))
    check("a driver with no choice made is not told one",
          "--device" not in engine.driver_argv(game, "telemetry", None),
          str(engine.driver_argv(game, "telemetry", None)))
    check("the vibration route starts no driver",
          engine.driver_argv(game, "vibration", "uid:abc123") is None)

    # -- supporting a pad is not the same as it having the hardware --------
    #
    # The trap this guards: `drivable_pads` filtered on identity.SUPPORTED
    # alone, and this fan-out writes command 82, which binds the pad's own
    # rumble to its *force triggers*. No Vader has ever had those -- the family
    # is XInput pads with extra buttons, a gyro and adjustable sticks -- so the
    # day f5 joins SUPPORTED, every game launch would start sending 82 to one.
    # It would acknowledge it, as pads do for the shape of a command they
    # cannot act on, and nothing anywhere would say so.
    #
    # Asserted by actually putting f5 in SUPPORTED, because the useful question
    # is what happens *after* that line changes, not before.
    real_supported = identity.SUPPORTED
    try:
        identity.SUPPORTED = ("k5", "f5")
        for pad in pads.values():
            pad.live_binds.clear()
        check("with f5 supported, it is drivable",
              any(e["code"] == "f5" for e in registry.drivable_pads()))
        check("but not for a bind its triggers cannot take",
              not any(e["code"] == "f5" for e in
                      registry.drivable_pads(capability="adaptive_triggers")))
        engine.apply_for(game, "vibration")
        check("so the bind still reaches the Apex 5",
              pads["Desk"].live_binds != {}, str(pads["Desk"].live_binds))
        check("and still does not reach the Vader",
              pads["Vader"].live_binds == {}, str(pads["Vader"].live_binds))
    finally:
        identity.SUPPORTED = real_supported

    # -- a driver that dies is restarted, but not for ever -----------------
    #
    # The loop used to log "not restarting it" and then restart it on the next
    # poll, every poll, because nothing recorded the death. Both halves are
    # asserted here: that it does try again, and that it stops.
    deaths = {}
    spent, again = engine.spend_restart(deaths, "g", game, ran_for=0.0)
    check("a driver that dies at once is started again", again and spent == 1)
    check("and is not refused yet", not engine.refused(deaths, "g"))

    for _ in range(engine.DRIVER_RESTARTS - 1):
        _spent, again = engine.spend_restart(deaths, "g", game, ran_for=0.0)
    check("the whole budget is spendable", again)
    spent, again = engine.spend_restart(deaths, "g", game, ran_for=0.0)
    check("the one past it is not", not again, f"spent={spent}")
    check("and the game is refused thereafter", engine.refused(deaths, "g"))

    # The pad sleeping mid-game looks exactly like a driver dying, and it comes
    # back by itself -- so a driver that had been running is not spending the
    # same budget as a config that cannot work.
    spent, again = engine.spend_restart(
        deaths, "g", game, ran_for=engine.DRIVER_SETTLED_SECONDS)
    check("a driver that settled first is forgiven", again and spent == 1,
          f"spent={spent}")
    check("and is startable again", not engine.refused(deaths, "g"))

    check("a game nobody has lost a driver for is never refused",
          not engine.refused({}, "unheard-of"))

    # -- and the choice comes from the file the app writes ------------------
    settings = prefs.Prefs(os.path.join(tempfile.mkdtemp(), "games.json"))
    check("nothing is chosen to begin with", settings.primary_pad() is None)
    settings.set_primary_pad("uid:deadbeef")
    settings.save()
    check("a choice survives a reload",
          prefs.Prefs(settings.path).primary_pad() == "uid:deadbeef")
    settings.set_primary_pad(None)
    settings.save()
    check("and clearing it goes back to whichever comes first",
          prefs.Prefs(settings.path).primary_pad() is None)


if __name__ == "__main__":
    sys.exit(main())
