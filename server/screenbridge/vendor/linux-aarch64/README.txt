Bundled libturbojpeg.so.0 (libjpeg-turbo 2.0.2, aarch64) taken unmodified from Debian 10 package
libturbojpeg0 2.0.2-1~deb10u1. Needs only glibc >= 2.17, so it loads on ArkOS (Ubuntu 19.10),
dArkOS, Arch-R and ROCKNIX without installing anything. License: see LICENSE-libjpeg-turbo.txt
(IJG + BSD-3-Clause + zlib). Used only if no system libturbojpeg is found.

libdatachannel.so.0.24 (libdatachannel 0.24.9, aarch64): only in the "-console-webrtc" package
(tools/build_release.py leaves it out of the standard one). Built by tools/build_libdatachannel.sh
on Debian 10 with data channels only; OpenSSL 1.1.1 and the C++ runtime are linked in, so it needs
only glibc >= 2.25. Used by streaming/rtc.py for frames over WebRTC. Licenses (MPL-2.0 and the
bundled libjuice, usrsctp, plog, nlohmann/json, OpenSSL): LICENSE-libdatachannel.txt
