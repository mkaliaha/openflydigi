# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Select small test inputs or the locally downloaded Flydigi catalog and rules."""
import argparse
from pathlib import Path

from flydigi import games

FIXTURES = Path(__file__).with_name("fixtures")


def use_real_data():
    parser = argparse.ArgumentParser()
    parser.add_argument("--real-data", action="store_true",
                        help="read Flydigi downloads from tools/fetch-configs")
    return parser.parse_args().real_data


def game_list(real_data):
    return games.load(None if real_data else FIXTURES / "synthetic-games.json")
