# Rebuild or modify the AppImage

Download the AppImage, its matching `-source.tar.xz` and `-dependencies.tar`
and their `.sha256` file from the same release. Verify them together with
`sha256sum -c OpenFlydigi-*.sha256` in a directory containing one release.

The project archive contains the Python and QML application, Go modules,
Silero model and packaging recipes. The dependencies archive contains
Debian source packages for the shipped files, the loader sources and linkable
objects, and the matching ONNX Runtime and Eigen sources and patches.

~~~sh
tar xf OpenFlydigi-*-dependencies.tar
tar xf OpenFlydigi-*-source.tar.xz
~~~

## Qt, KDE and other Debian libraries

Look up the source name and version for a binary in
`dependencies/debian/debian-sources.tsv`. Each `.dsc` is next to all of
its upstream archives, Debian packaging and patches. For example, on Debian
13, `dpkg-source -x dependencies/debian/qt6-base_*.dsc qtbase` extracts
the matching Qt base sources. Install that package’s build dependencies and
run `dpkg-buildpackage -b -uc -us` in the extracted directory.

The image loads shared libraries from its AppDir. To run a compatible
modified library, extract the image, replace the relevant library, plugin
or QML file under `squashfs-root/usr/lib`, and run `./squashfs-root/AppRun`.
The original RPATH edits and directory layout are in
`source/packaging/appimage/bundle.py`. Use the repacking command below to
distribute the modified AppDir as a single file.

## Static loader

`dependencies/loader/` contains the exact runtime, libfuse and squashfuse
sources, the upstream FUSE patch, the build and link scripts, the runtime
object, static libraries, C startup objects, and linker script. The matching
Debian sources for glibc, GCC, zlib and zstd are in `dependencies/debian/`.
This build links Debian's glibc. The musl notice in the upstream runtime
license describes the upstream prebuilt executable.

On Debian 13 x86_64 with GCC and binutils, `dependencies/loader/relink runtime`
relinks from the supplied inputs. To use your own FUSE build, replace
`dependencies/loader/objects/libfuse3.a` before relinking. To regenerate all
loader objects from source, run `./build` inside the loader directory using
the dependencies listed in `source/packaging/appimage/Containerfile`. The
build script applies the upstream FUSE patch before compilation.

Use squashfs-tools to combine the replacement runtime and AppDir:

~~~sh
chmod +x OpenFlydigi-*.AppImage
./OpenFlydigi-*.AppImage --appimage-extract
dependencies/loader/relink runtime
dependencies/repack ./runtime squashfs-root ./OpenFlydigi-modified.AppImage
./OpenFlydigi-modified.AppImage --version
~~~

See `dependencies/onnxruntime/SOURCES.md` for the private ONNX library.
