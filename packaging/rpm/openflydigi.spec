# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

# Go -trimpath records module paths instead of local build paths.
%undefine _debugsource_packages

%if 0%{?suse_version} == 1610
%global leap_ort 1.32.0
# Keep the application's private library out of system-wide SONAME resolution.
%global __provides_exclude_from ^%{_libexecdir}/openflydigi/bin/libonnxruntime[.]so.*
%endif

Name:           openflydigi
Version:        0
%if 0%{?suse_version}
ExclusiveArch:  x86_64
%if 0%{?suse_version} == 1610
Release:        1.lp161
%else
Release:        1.tw
%endif
%else
Release:        1%{?dist}
%endif
Summary:        Configure Flydigi controllers and haptics on Linux
%if 0%{?leap_ort:1}
License:        GPL-3.0-or-later AND MIT AND BSD-3-Clause AND CC0-1.0 AND Apache-2.0 AND MPL-2.0 AND BSD-2-Clause
%else
License:        GPL-3.0-or-later AND MIT AND BSD-3-Clause AND CC0-1.0
%endif
URL:            https://github.com/mkaliaha/openflydigi
Source0:        %{name}-%{version}.tar.gz

%if 0%{?suse_version}
BuildRequires:  go >= 1.24
BuildRequires:  glibc-devel
%if 0%{?leap_ort:1}
Source1:        https://github.com/microsoft/onnxruntime/releases/download/v%{leap_ort}/onnxruntime-linux-x64-%{leap_ort}.tgz
Source2:        onnxruntime-fab30a46491a40f5e4c968b80e8a59acbbb91b53.tar.gz
Source3:        eigen-bc3b39870ecb690a623a3f49149a358b95c5781d.zip
Provides:       bundled(onnxruntime) = %{leap_ort}
%else
BuildRequires:  libonnxruntime1 >= 1.22
Recommends:     libonnxruntime1 >= 1.22
%endif
Requires:       kf6-kirigami-imports
Requires:       kirigami-addons6
Requires:       qt6-declarative-imports
Requires:       python3-gobject
Suggests:       python3-Pillow
Requires:       typelib-1_0-Gio-2_0
Requires:       udev
Recommends:     pipewire-tools
%else
BuildRequires:  golang >= 1.24
Requires:       kf6-kirigami
Requires:       kf6-kirigami-addons
Requires:       python3-gobject-base
Suggests:       python3-pillow
Requires:       systemd-udev
Recommends:     pipewire-utils
Recommends:     onnxruntime%{?_isa} >= 1.22
%endif
BuildRequires:  gcc
BuildRequires:  python3
BuildRequires:  desktop-file-utils
BuildRequires:  systemd-rpm-macros
Recommends:     /usr/bin/curl
Requires:       python3-pyside6
Requires:       kf6-qqc2-desktop-style
Requires:       systemd
Requires:       polkit
Suggests:       pulseaudio-utils

%description
Desktop application, command-line tools and game detection for Flydigi
controllers on Linux, including the xHaptics renderer with speech filtering.

%prep
%autosetup
%if 0%{?leap_ort:1}
echo 'bb169b7e374731730d2ae406fb39de7be4b315f413a9132efe896261c31bb503  %{SOURCE1}' | sha256sum -c -
tar -xzf %{SOURCE1}
test "onnxruntime-$(cat onnxruntime-linux-x64-%{leap_ort}/GIT_COMMIT_ID).tar.gz" = "$(basename %{SOURCE2})"
checks="$PWD/packaging/onnxruntime/SHA256SUMS"
(cd "%{_sourcedir}" && sha256sum -c "$checks")
%endif

%build
cd xhaptics
export GOPROXY=off GOTOOLCHAIN=local
mkdir -p ../bin
go build -mod=vendor -trimpath -buildvcs=false -tags silero \
    -ldflags="-X github.com/mkaliaha/openflydigi/xhaptics/models.systemLibrary=%{_libdir}/libonnxruntime.so.1" -o ../bin/xhaptics-render ./cmd/xhaptics-render

%install
python3 packaging/stage.py %{buildroot}
cp -p xhaptics/vendor/gonum.org/v1/gonum/LICENSE LICENSE.gonum
%if 0%{?leap_ort:1}
ort=onnxruntime-linux-x64-%{leap_ort}
install -m 0755 "$ort/lib/libonnxruntime.so.%{leap_ort}" %{buildroot}%{_libexecdir}/openflydigi/bin/libonnxruntime.so.1
cp "$ort/LICENSE" LICENSE.onnxruntime
cp "$ort/ThirdPartyNotices.txt" ThirdPartyNotices.onnxruntime.txt
%endif

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/openflydigi.desktop
%{buildroot}%{_libexecdir}/openflydigi/bin/xhaptics-render -h
python3 %{buildroot}%{_libexecdir}/openflydigi/tools/flydigi-apex6 --help
cd xhaptics
export GOPROXY=off GOTOOLCHAIN=local
%if 0%{?suse_version}
%if 0%{?leap_ort:1}
export ONNXRUNTIME_LIB=%{buildroot}%{_libexecdir}/openflydigi/bin/libonnxruntime.so.1
%endif
go test -mod=vendor -tags silero ./...
%else
go test -mod=vendor ./...
%endif

%if 0%{?suse_version}
%pre
%systemd_user_pre openflydigi-host.service flydigid.service
%endif

%post
%systemd_user_post openflydigi-host.service flydigid.service

%preun
%systemd_user_preun openflydigi-host.service flydigid.service

%postun
%systemd_user_postun_with_restart openflydigi-host.service flydigid.service

%files
%license LICENSE LICENSES NOTICE LICENSE.gonum
%if 0%{?leap_ort:1}
%license LICENSE.onnxruntime ThirdPartyNotices.onnxruntime.txt
%doc packaging/onnxruntime/SOURCES.md
%endif
%doc README.md
%{_bindir}/openflydigi
%{_bindir}/apex5-setup
%{_bindir}/flydigi-*
%{_bindir}/flydigid
%{_bindir}/openflydigi-fetch-configs
%{_bindir}/xhaptics-profiles
%{_bindir}/xhaptics-render
%{_libexecdir}/openflydigi/
%{_userunitdir}/openflydigi-host.service
%{_userunitdir}/flydigid.service
%{_datadir}/dbus-1/services/org.openflydigi.HostHelper.service
%{_datadir}/applications/openflydigi.desktop
%{_udevrulesdir}/72-flydigi-apex5.rules
