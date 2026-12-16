#!/bin/bash
set -euo pipefail

root="$PWD"
target="$1"
work="$target/resolver-build"
mkdir -p "$work"/{build,source,tool} "$target"/{helper,unmodified/{aarch64-windows,i386-windows}}
source config/versions.env
curl -fLsS --retry 2 "https://dl.winehq.org/wine/source/11.x/wine-$WINE_VERSION.tar.xz" -o "$work/source.tar.xz"
printf '%s  %s\n' "$WINE_SOURCE_SHA256" "$work/source.tar.xz" | shasum -a 256 -c
asset=llvm-mingw-20260616-ucrt-macos-universal.tar.xz
curl -fLsS --retry 2 "https://github.com/mstorsjo/llvm-mingw/releases/download/20260616/$asset" -o "$work/tool.tar.xz"
printf '%s  %s\n' 2cab02a2e964bd4aae981150a45985d07c657cfa8d244959eb9e2dcc5eedd7b1 "$work/tool.tar.xz" | shasum -a 256 -c
tar -xf "$work/tool.tar.xz" -C "$work/tool" --strip-components=1
tar -xf "$work/source.tar.xz" -C "$work/source" --strip-components=1
export PATH="$work/tool/bin:/opt/homebrew/opt/bison/bin:$PATH"
freetype=/opt/homebrew/opt/freetype/include/freetype2
python3 -B scripts/wine_patches.py fex apply "$work/source"
git -C "$work/source" apply "$root/scripts/ci/0036-native-local-resolver.patch"
x86_64-w64-mingw32-clang -Os -Wall -Wextra -Werror -static scripts/ci/gai.c -o "$target/probe.exe" -lws2_32 -ldnsapi

cd "$work/build"
export MACOSX_DEPLOYMENT_TARGET=27.0
FREETYPE_CFLAGS="-I$freetype" \
FREETYPE_LIBS=" " ac_cv_lib_soname_freetype=libfreetype.6.dylib \
CC="/usr/bin/clang -arch arm64" CXX="/usr/bin/clang++ -arch arm64" \
CFLAGS="-O2" LDFLAGS="-Wl,-headerpad_max_install_names" \
"$work/source/configure" \
    --enable-archs=arm64ec,aarch64,i386 --with-mingw=llvm-mingw \
    --disable-tests --disable-winedbg --disable-winebth_sys --disable-win16 \
    --with-freetype --with-coreaudio --with-pthread --with-vulkan \
    --without-alsa --without-capi --without-cups --without-dbus \
    --without-ffmpeg --without-fontconfig --without-gettext --without-gettextpo \
    --without-gphoto --without-gnutls --without-gssapi --without-gstreamer \
    --without-inotify --without-krb5 --without-netapi --without-opencl \
    --without-oss --without-pcap --without-pcsclite --without-pulse \
    --without-sane --without-sdl --without-udev --without-usb \
    --without-v4l2 --without-wayland --without-x \
    ac_cv_lib_soname_vulkan=libvulkan.1.dylib

make -j3 dlls/ws2_32/ws2_32.so dlls/dnsapi/dnsapi.so >"$work/build.log" 2>&1 || { tail -30 "$work/build.log"; exit 1; }
cp dlls/ws2_32/ws2_32.so dlls/dnsapi/dnsapi.so "$target/helper/"
/usr/bin/clang -arch arm64 -O2 -Wall -Wextra -Werror -x c -DMACSW_RESOLVER_MAIN "$work/source/include/wine/macsw_local.h" -o "$target/helper/macsw-resolver"
for module in "$target"/helper/*; do
    codesign --force --sign - "$module"
    codesign --verify --strict "$module"
done
for patch in "$root"/patches/wine-crossover/003[45]-*.patch; do
    git -C "$work/source" apply -R "$patch"
done
make -j3 programs/wineboot/aarch64-windows/wineboot.exe \
    dlls/dnsapi/{aarch64-windows,i386-windows}/dnsapi.dll >"$work/control-build.log" 2>&1 || { tail -30 "$work/control-build.log"; exit 1; }
cp programs/wineboot/aarch64-windows/wineboot.exe "$target/unmodified/aarch64-windows/"
for arch in aarch64-windows i386-windows; do
    cp "dlls/dnsapi/$arch/dnsapi.dll" "$target/unmodified/$arch/"
done
