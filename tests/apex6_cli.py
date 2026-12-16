# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Run the Apex command against one controlled connection before error presentation."""
from types import SimpleNamespace
from unittest.mock import patch

from flydigi import registry
from flydigi.application.settings import SettingChange, set_setting
from flydigi.drivers.apex_profiles import Apex6
from flydigi.drivers.settings import ProfileSettings
from flydigi.cli import apex6
from flydigi.cli.common import Context


def invoke(pad, *args, **context):
    with patch.object(registry, "open_apex6", return_value=(pad, SimpleNamespace(uid=pad.uid))):
        return apex6.command(list(args), Context(**context))


def settings_port(pad, *, cancelled=None, publish_recovery=None):
    """Use the same checked driver as the CLI. Keep test backups in memory by default."""
    if publish_recovery is None:
        publish_recovery = [].append
    return ProfileSettings(Apex6(pad, pad.uid), publish_recovery=publish_recovery, cancelled=cancelled)


def set_field(pad, name, value):
    return set_setting(SettingChange(pad.uid, name, value), settings_port(pad)).observed
