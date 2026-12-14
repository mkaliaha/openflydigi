# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Run the Apex command against one controlled connection before error presentation."""
from types import SimpleNamespace
from unittest.mock import patch

from flydigi import registry
from flydigi.cli import apex6
from flydigi.cli.common import Context


def invoke(pad, *args, **context):
    with patch.object(registry, "open_apex6", return_value=(pad, SimpleNamespace(uid=pad.uid))):
        return apex6.command(list(args), Context(**context))
