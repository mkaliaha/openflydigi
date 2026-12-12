# Source for the private ONNX Runtime library

The matching Leap source RPM contains the ONNX Runtime and Eigen archives.
Extract the source RPM with `rpm2cpio FILE.src.rpm | cpio -id` in an empty
directory. For the AppImage the same two archives are under `onnxruntime/`
in the accompanying dependencies archive. Both packages carry Microsoft's
license and third-party notices.

The binary's `GIT_COMMIT_ID` is `fab30a46491a40f5e4c968b80e8a59acbbb91b53`.
Its `cmake/deps.txt` pins Eigen at `bc3b39870ecb690a623a3f49149a358b95c5781d`.
The ONNX archive includes the release's own derived headers and both patches
applied by `cmake/external/eigen.cmake`. To inspect the patched Eigen source,
run the following in the directory containing the two archives.

~~~sh
tar xf onnxruntime-fab30a46491a40f5e4c968b80e8a59acbbb91b53.tar.gz
unzip -q eigen-bc3b39870ecb690a623a3f49149a358b95c5781d.zip
cd eigen-bc3b39870ecb690a623a3f49149a358b95c5781d
patches=../onnxruntime-fab30a46491a40f5e4c968b80e8a59acbbb91b53/cmake/patches/eigen
patch --binary --ignore-whitespace -p1 < "$patches/s390x-build-werror.patch"
patch --binary --ignore-whitespace -p1 < "$patches/sse2-pcmp-lt-int64-sign.patch"
~~~

The MPL-covered source is available under MPL-2.0. Upstream copies are
available at the same revisions. [ONNX Runtime](https://github.com/microsoft/onnxruntime/tree/fab30a46491a40f5e4c968b80e8a59acbbb91b53) · [Eigen](https://github.com/eigen-mirror/eigen/tree/bc3b39870ecb690a623a3f49149a358b95c5781d)
