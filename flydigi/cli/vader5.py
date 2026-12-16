# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Experimental configuration for Vader 5 Pro GPA6 (130, 7.2.2.8)."""
from ..drivers.vader5 import Gpa6Vader5
from .gpa6 import Commands


cli = Commands(Gpa6Vader5)
build_parser = cli.build_parser
command = cli.command
main = cli.main
