#!/usr/bin/python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT
"""Assemble a relocatable AppDir from one Debian Qt/Python ABI."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stage
import debian_sources

app = Path(sys.argv[1])
version = sys.argv[2]
dependencies = Path(sys.argv[3]).resolve()
distro_inputs = set()
recipe = Path(__file__).resolve().parent
triplet = "x86_64-linux-gnu"
lib = app / "usr/lib"
runtime = app / "usr/libexec/openflydigi"
python = f"python{sys.version_info.major}.{sys.version_info.minor}"
ort = Path("/opt/onnxruntime-linux-x64-1.32.0")


def copy_file(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dest)


def distro_copy(source, dest):
    distro_inputs.add(Path(source).resolve(strict=True))
    copy_file(Path(source), Path(dest))


def distro_tree(source, dest, **kwargs):
    shutil.copytree(source, dest, copy_function=distro_copy, **kwargs)


# Reuse the native package's list of commands and first-party files. Its
# system-wide launchers and service registrations belong to native packages.
with tempfile.TemporaryDirectory() as directory:
    native = Path(directory)
    stage.stage(native)
    shutil.copytree(native / "usr/libexec/openflydigi", runtime)
    shutil.copytree(native / "usr/lib/udev/rules.d", runtime / "udev", dirs_exist_ok=True)
    entry = stage.setup.desktop_text("OpenFlydigi")
    (app / "openflydigi.desktop").write_text(entry.replace("Icon=input-gaming", "Icon=openflydigi"))

for name in ("desktop.py", "host-action.py"):
    copy_file(recipe / name, runtime / name)
copy_file(recipe / "AppRun", app / "AppRun")
(runtime / "version").write_text(version + "\n")
commands = [n for n in stage.COMMANDS if n != "fetch-configs"]
(runtime / "commands").write_text("\n".join([*commands, "openflydigi-fetch-configs", "xhaptics-render"]) + "\n")
copy_file(ort / "lib/libonnxruntime.so.1.32.0", runtime / "bin/libonnxruntime.so.1")

# Debian's Python locates its standard library relative to the executable.
distro_copy(sys.executable, app / "usr/bin/python3")
skip = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyi", "sitecustomize.py",
                              "config-3.*", "typesystems", "glue")
distro_tree(Path("/usr/lib") / python, lib / python, ignore=skip)
for module in ("PySide6", "shiboken6", "PIL"):
    distro_tree(Path("/usr/lib/python3/dist-packages") / module,
                    lib / "python3/dist-packages" / module, ignore=skip)
qt = Path("/usr/lib") / triplet / "qt6"
for subdir in ("plugins", "qml"):
    distro_tree(qt / subdir, lib / "qt6" / subdir)
(app / "usr/bin/qt.conf").write_text(
    "[Paths]\nPrefix=..\nPlugins=lib/qt6/plugins\nQmlImports=lib/qt6/qml\n")

# Resolve every DT_NEEDED edge, including those of dynamically loaded QML
# plugins and Python extensions. Give each ELF its own relative search path
# so host tools (systemctl, pkexec and PipeWire) keep the host's libraries.
host = re.compile(r"(ld-linux.*|lib(c|m|pthread|rt|dl|resolv|util|gcc_s|stdc\+\+|"
                  r"wayland-(client|server|egl|cursor)|GL|GLX|GLdispatch|EGL|OpenGL|GLESv2|drm|gbm))\.so(\..*)?$")
libraries = {}
for line in subprocess.check_output(["ldconfig", "-p"], text=True).splitlines():
    if " => " in line:
        name, path = line.split(" => ")
        libraries.setdefault(name.split()[0], Path(path))

def elf_files():
    for path in app.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                if stream.read(4) == b"\x7fELF":
                    yield path

queue = list(elf_files())
while queue:
    path = queue.pop()
    dynamic = subprocess.check_output(["objdump", "-p", path], text=True)
    for name in re.findall(r"^\s*NEEDED\s+(\S+)", dynamic, re.M):
        dest = lib / name
        if host.fullmatch(name) or dest.exists():
            continue
        source = libraries.get(name)
        if source is None:
            # Debian keeps some private SONAMEs in a package subdirectory.
            source, = (Path("/usr/lib") / triplet).glob(f"*/{name}")
        distro_copy(source, dest)
        queue.append(dest)
    # The renderer and upstream CPU DSO are also copied out by the optional
    # host helper. They use only the system ABI and remain intact.
    if path.parent != runtime / "bin":
        relative = os.path.relpath(lib, path.parent)
        subprocess.run(["patchelf", "--set-rpath", f"$ORIGIN/{relative}", path], check=True)

# Prefer the desktop's Fontconfig when installed. Qt finds this SONAME in
# memory once desktop.py has loaded the appropriate library.
fontconfig = lib / "fontconfig/libfontconfig.so.1"
fontconfig.parent.mkdir()
(lib / fontconfig.name).rename(fontconfig)
subprocess.run(["patchelf", "--set-rpath", "$ORIGIN/..", fontconfig], check=True)

share = app / "usr/share"
share.mkdir(parents=True, exist_ok=True)
distro_copy("/etc/fonts/fonts.conf", app / "etc/fonts/fonts.conf")
distro_tree("/etc/fonts/conf.d", app / "etc/fonts/conf.d")
source_theme = Path("/usr/share/icons/breeze")
theme = share / "icons/breeze"
distro_tree(source_theme, theme, symlinks=True)
for path in theme.rglob("*"):
    if not path.is_symlink():
        continue
    original = source_theme / path.relative_to(theme)
    # Debian has scale aliases for two empty sizes that have no artwork.
    if (original.parent.name in ("animations", "emotes")
            and original.name in ("24@2x", "24@3x") and not original.exists()):
        path.unlink()
    elif not original.resolve(strict=True).is_relative_to(source_theme):
        # Debian shares identical artwork between its light and dark themes.
        path.unlink()
        distro_copy(original, path)
for path in theme.rglob("*"):
    if path.is_symlink() and not path.resolve(strict=True).is_relative_to(theme):
        raise ValueError(f"Icon link leaves the AppDir: {path}")
icon = Path("/usr/share/icons/breeze/devices/64/input-gaming.svg")
distro_copy(icon, app / "openflydigi.svg")
subprocess.run(["rsvg-convert", "-w", "128", "-h", "128", "-o", app / ".DirIcon", icon], check=True)
subprocess.run(["desktop-file-validate", app / "openflydigi.desktop"], check=True)

# Preserve notices for the distro components, including shared licence texts.
docs = share / "doc"
distro_tree("/usr/share/common-licenses", share / "common-licenses")
project = docs / "openflydigi"
for name in ("LICENSE", "NOTICE"):
    copy_file(stage.SOURCE / name, project / name)
shutil.copytree(stage.SOURCE / "LICENSES", project / "LICENSES")
copy_file(stage.SOURCE / "xhaptics/vendor/gonum.org/v1/gonum/LICENSE", project / "LICENSE.gonum")
copy_file(stage.SOURCE / "xhaptics/vendor/github.com/yalue/onnxruntime_go/LICENSE", project / "LICENSE.onnxruntime_go")
shutil.copytree("/opt/loader/licenses", project / "loader")
copy_file(recipe / "SOURCES.md", project / "SOURCES.md")
copy_file(stage.SOURCE / "packaging/onnxruntime/SOURCES.md", project / "onnxruntime/SOURCES.md")
for name in ("LICENSE", "ThirdPartyNotices.txt"):
    copy_file(ort / name, project / "onnxruntime" / name)
# Include Debian's static loader inputs and the Go standard library embedded
# in the renderer along with the sources of the shared libraries and resources.
distro_inputs.update(Path(path) for path in Path("/opt/loader/debian-inputs").read_text().splitlines())
goroot = subprocess.check_output(["go", "env", "GOROOT"], text=True).strip()
distro_inputs.add((Path(goroot) / "src/runtime/runtime2.go").resolve(strict=True))
debian_sources.collect(distro_inputs, dependencies / "debian", docs)
