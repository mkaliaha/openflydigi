# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""OpenFlydigi session-bus service. Run as the logged-in user on the host."""
import sys
from concurrent.futures import ThreadPoolExecutor

from gi.repository import Gio, GLib
from flydigi import ds5_session, dsmode, host_client as api
from . import environment, services, templates

# Longer than the tray's five-second refresh. D-Bus starts us on demand.
IDLE_MS = 10_000

XML = f"""
<node>
  <interface name="{api.NAME}">
    <method name="GetInfo">
      <arg name="api_version" type="u" direction="out"/>
      <arg name="update_instructions" type="s" direction="out"/>
    </method>
  </interface>
  <interface name="{api.INTERFACE}">
    <method name="GetGameDetection">
      <arg name="running" type="b" direction="out"/>
      <arg name="start_at_login" type="b" direction="out"/>
    </method>
    <method name="SetGameDetection">
      <arg name="running" type="b" direction="in"/>
      <arg name="running_now" type="b" direction="out"/>
    </method>
    <method name="SetStartAtLogin">
      <arg name="enabled" type="b" direction="in"/>
      <arg name="enabled_now" type="b" direction="out"/>
    </method>
    <method name="ListRelays">
      <arg name="relays" type="a{{sa{{sv}}}}" direction="out"/>
    </method>
    <method name="StopRelay">
      <arg name="controller_uuid" type="s" direction="in"/>
      <arg name="stopped" type="b" direction="out"/>
    </method>
  </interface>
</node>
"""


def reply(method, args):
    if method == "GetInfo":
        return GLib.Variant("(us)", (api.VERSION, environment.HELPER_UPDATE))
    if method == "GetGameDetection":
        return GLib.Variant("(bb)", (services.detector_state("is-active"),
                                     services.detector_state("is-enabled")))
    if method in ("SetGameDetection", "SetStartAtLogin"):
        wanted, = args
        if method == "SetGameDetection":
            services.systemctl("start" if wanted else "stop", templates.SERVICE)
            state = services.detector_state("is-active")
        else:
            # API v1 clients can still clear an old detector login link.
            # Only the desktop knows the GUI launcher for this installation.
            if wanted:
                raise ValueError("Update OpenFlydigi to configure desktop autostart.")
            services.systemctl("disable", templates.SERVICE)
            state = services.detector_state("is-enabled")
        return GLib.Variant("(b)", (state,))
    if method == "StopRelay":
        uid, = args
        if not ds5_session.full_selector(uid):
            raise ValueError(f"{method} requires a full controller UUID")
        stopped = dsmode.stop_pad(uid)
        return GLib.Variant("(b)", (stopped,))
    if method == "ListRelays":
        relays = {}
        for uid, record in ds5_session.active_sessions().items():
            status = ds5_session.public_status(record)
            fields = {key: GLib.Variant("b", status[key]) for key in ds5_session.PUBLIC_FLAGS}
            fields["pid"] = GLib.Variant("u", status["pid"])
            if "adjustable_triggers" in status:
                fields["adjustable_triggers"] = GLib.Variant("b", status["adjustable_triggers"])
            if "client_pid" in status:
                fields["client_pid"] = GLib.Variant("u", status["client_pid"])
            if "controller_error" in status:
                fields["controller_error"] = GLib.Variant("s", status["controller_error"])
            fields["pad"] = GLib.Variant("a{ss}", status["pad"])
            fields["stats"] = GLib.Variant("a{st}", status["stats"])
            relays[uid] = fields
        return GLib.Variant("(a{sa{sv}})", (relays,))
    raise ValueError(f"Unknown method {method}")


def respond(invocation, method, args):
    try:
        invocation.return_value(reply(method, args))
    except (ValueError, RuntimeError, OSError) as exc:
        invocation.return_dbus_error(api.NAME + ".Error", str(exc))


def main():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    loop = GLib.MainLoop()
    with ThreadPoolExecutor(max_workers=4) as workers:
        # Only the main loop changes the timer and the number of outstanding
        # calls. A slow stop or a queued request still needs its reply.
        pending = 0

        def finished():
            nonlocal pending, timer
            pending -= 1
            if not pending:
                timer = GLib.timeout_add(IDLE_MS, loop.quit)

        def dispatch(conn, sender, path, interface, method, params, invocation):
            nonlocal pending
            if not pending:
                GLib.source_remove(timer)
            pending += 1
            # A relay may take five seconds to restore its controller. Keep
            # discovery responsive to other frontends during that wait.
            call = workers.submit(respond, invocation, method, params.unpack())
            call.add_done_callback(lambda _: GLib.idle_add(finished))

        node = Gio.DBusNodeInfo.new_for_xml(XML)
        for interface in node.interfaces:
            bus.register_object(api.PATH, interface, dispatch, None, None)
        # RequestName with DO_NOT_QUEUE. Never leave a second helper waiting.
        result = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                               "org.freedesktop.DBus", "RequestName",
                               GLib.Variant("(su)", (api.NAME, 4)), None,
                               Gio.DBusCallFlags.NONE, 3000, None)
        if result.unpack() != (1,):
            sys.exit("Another OpenFlydigi host helper already owns the session bus name.")
        timer = GLib.timeout_add(IDLE_MS, loop.quit)
        loop.run()
