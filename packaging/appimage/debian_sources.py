# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT
"""Collect the exact Debian source packages for the files copied into the image."""
import hashlib
from pathlib import Path
import shutil
import subprocess

from debian.deb822 import Dsc


def collect(inputs, destination, docs):
    missing = {str(path) for path in inputs}
    fmt = r"${db:Status-Abbrev}\t${binary:Package}\t${source:Package}\t${source:Version}\n"
    packages = subprocess.check_output(["dpkg-query", "-W", "-f", fmt], text=True)
    records = []
    for line in packages.splitlines():
        status, binary, source, version = line.split("\t")
        if not status.startswith("ii"):
            continue
        paths = (Path("/var/lib/dpkg/info") / (binary + ".list")).read_text().splitlines()
        # The merged-/usr layout also accepts the old /lib spelling.
        owned = {"/usr" + p if p.startswith("/lib/") else p for p in paths}
        if missing.isdisjoint(owned):
            continue
        missing.difference_update(owned)
        records.append((binary, source, version))
        name = binary.split(":")[0]
        notice = Path("/usr/share/doc") / name / "copyright"
        target = docs / name / "copyright"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(notice, target)
    if missing:
        raise ValueError(f"No Debian package owns shipped inputs: {sorted(missing)}")

    destination.mkdir(parents=True)
    manifest = docs / "openflydigi/debian-sources.tsv"
    manifest.write_text("".join("\t".join(row) + "\n" for row in sorted(records)))
    shutil.copyfile(manifest, destination / manifest.name)
    versions = {(source, version) for _, source, version in records}
    subprocess.run(["apt-get", "--download-only", "--only-source", "source",
                    *(f"{name}={v}" for name, v in sorted(versions))], cwd=destination, check=True)

    obtained = set()
    for control in destination.glob("*.dsc"):
        with control.open("rb") as stream:
            dsc = Dsc(stream)
        obtained.add((dsc["Source"], dsc["Version"]))
        for file in dsc["Checksums-Sha256"]:
            with (destination / file["name"]).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != file["sha256"]:
                    raise ValueError(f"Bad source archive for {control.name}: {file['name']}")
    if obtained != versions:
        raise ValueError(f"Debian source versions differ: {obtained ^ versions}")
