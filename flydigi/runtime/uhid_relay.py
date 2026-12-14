# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""A legacy controller as a virtual UHID DualSense."""
import select

from .. import ds5_session, ds5_usb, dsmode, pad_mask, uhid
from ..ds5_usbip import feature_reports
from ..relay import best_effort
from .legacy_feedback import Inbox
from .legacy_relay import connected_input, running_feedback
from .relay_workers import Wakeup


def serve(args, log):
    log = best_effort(log)
    with pad_mask.mask_session(args.hide_physical, log) as mask:
        if mask:
            dsmode.drop_privileges()
        selector = ds5_session.target(args.device)
        with ds5_session.claim(selector, usb=False, hide_physical=args.hide_physical) as publish:
            try:
                if mask:
                    mask.changed = publish
                serve_pad(args, selector, publish, mask, log)
            finally:
                if mask:
                    mask.restore()


def _virtual(selector):
    # UHID feature replies include the report ID. The captured descriptor
    # stores only the report bodies, as required by the USB/IP transport.
    return uhid.Device(
        "Wireless Controller", ds5_usb.VENDOR_ID, ds5_usb.PRODUCT_ID,
        ds5_usb.REPORT_DESC, bus=uhid.BUS_USB, version=0x8111,
        feature_reports={rid: bytes([rid]) + body for rid, body in feature_reports(selector).items()})


def serve_pad(args, selector, publish, mask, log):
    inbox = Inbox()
    with connected_input(args, selector, publish, mask, log) as source, _virtual(selector) as virtual:
        log("virtual DualSense created")
        with Wakeup() as wake, running_feedback(source.pad, inbox, wake, None if args.quiet else log,
                                                 period=0.004, idle_timeout=None) as feedback:
            try:
                virtual.send_input(source.state.pack())
                while True:
                    feedback.worker.check()
                    if source.poll(inbox):
                        virtual.send_input(source.state.pack())
                    watch = source.pad.fds() + [virtual.fd, wake.fd]
                    ready, _, _ = select.select(watch, [], [], 1.0)
                    feedback.worker.check()
                    source.read(ready, emit=virtual.send_input, battery_log=log)
                    if virtual.fd in ready:
                        for _, data in virtual.poll(0.0, max_events=64):
                            feedback.worker.check()
                            inbox.on_output(data)
            except KeyboardInterrupt:
                log(f"stopping after {source.frames} input frames, {source.motion_frames} motion "
                    f"frames, {source.pad.drops} pad disconnections ridden out")
