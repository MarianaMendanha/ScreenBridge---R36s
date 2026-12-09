#!/bin/sh
# Builds the WebRTC library used by the "com WebRTC" console package:
#   server/screenbridge/vendor/linux-aarch64/libdatachannel.so.0.24
# libdatachannel (MPL-2.0, https://github.com/paullouisageneau/libdatachannel),
# data channels only (no media, no WebSocket), OpenSSL and the C++ runtime
# linked in, built on Debian 10 (glibc 2.28) so it loads on ArkOS and Arch-R.
# Needs Docker on an arm64 machine (or with arm64 emulation).
set -e
VER=v0.24.9
OUT="$(cd "$(dirname "$0")/.." && pwd)/server/screenbridge/vendor/linux-aarch64"
docker run --rm --platform linux/arm64 -v "$OUT:/out" debian:buster-slim sh -ec "
  printf 'deb http://archive.debian.org/debian buster main\ndeb http://archive.debian.org/debian-security buster/updates main\n' > /etc/apt/sources.list
  apt-get -o Acquire::Check-Valid-Until=false update -qq
  apt-get install -y -qq --no-install-recommends git ca-certificates cmake g++ make libssl-dev >/dev/null
  git clone -q --depth 1 --branch $VER --recurse-submodules --shallow-submodules \
    https://github.com/paullouisageneau/libdatachannel.git /src
  cmake -S /src -B /b -DCMAKE_BUILD_TYPE=Release -DNO_MEDIA=ON -DNO_WEBSOCKET=ON -DNO_EXAMPLES=ON -DNO_TESTS=ON \
    -DOPENSSL_USE_STATIC_LIBS=TRUE \
    -DCMAKE_SHARED_LINKER_FLAGS='-static-libstdc++ -static-libgcc -Wl,--exclude-libs,ALL' >/dev/null
  cmake --build /b --target datachannel -- -j\$(nproc) 2>&1 | tail -2
  strip --strip-unneeded /b/libdatachannel.so.0.24.*
  cp /b/libdatachannel.so.0.24.* /out/libdatachannel.so.0.24
  { echo '== libdatachannel (MPL-2.0) =='; cat /src/LICENSE
    for d in libjuice usrsctp plog json; do echo; echo \"== \$d (bundled in libdatachannel) ==\"; for f in /src/deps/\$d/LICENSE*; do [ -f \"\$f\" ] && cat \"\$f\"; done; done
    echo; echo '== OpenSSL 1.1.1 (Debian 10 libssl-dev, linked in) =='; cat /usr/share/doc/libssl-dev/copyright
  } > /out/LICENSE-libdatachannel.txt
  echo; objdump -p /out/libdatachannel.so.0.24 | grep -E 'NEEDED|GLIBC_2\.[0-9]+' | sort -u | tail -20
"
ls -l "$OUT/libdatachannel.so.0.24"
