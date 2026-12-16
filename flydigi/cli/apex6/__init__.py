# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Experimental Apex 6 / 6 Pro settings, profiles, snapshots and grip output."""
from ...drivers.apex_profiles import Apex6
from ..gpa6 import Commands


cli = Commands(Apex6)
build_parser = cli.build_parser
command = cli.command
main = cli.main
