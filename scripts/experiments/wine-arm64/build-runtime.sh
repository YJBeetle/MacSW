#!/bin/bash
set -euo pipefail

root="$(cd "$(dirname "$0")/../../.." && pwd -P)"
source "$root/config/versions.env"
archive="$1"
wine="$2"

hash=$(/usr/bin/shasum -a 256 "$archive")
if [[ "$WINE_VERSION" != 11.23 || "${hash%% *}" != "$WINE_SOURCE_SHA256" ]]; then
    echo "The ARM64 lab requires the verified Wine 11.23 source archive." >&2
    exit 1
fi

sdk_version="$(/usr/bin/xcrun --sdk macosx --show-sdk-version)"
if [[ "$(uname -m)" != arm64 || "${sdk_version%%.*}" -lt 27 ]]; then
    echo "ARM64 Wine requires an Apple Silicon build host and macOS SDK 27 or later." >&2
    exit 1
fi

for triplet in aarch64 arm64ec i686; do
    if ! command -v "$triplet-w64-mingw32-clang" >/dev/null; then
        echo "Put the macOS llvm-mingw UCRT toolchain on PATH." >&2
        exit 1
    fi
done

brew_prefix="${HOMEBREW_PREFIX:-/opt/homebrew}"
export PATH="$brew_prefix/opt/bison/bin:$PATH"
if [[ ! -x "$brew_prefix/opt/bison/bin/bison" ]]; then
    echo "Homebrew Bison is required." >&2
    exit 1
fi
freetype="$brew_prefix/opt/freetype/include/freetype2"
if [[ ! -r "$freetype/ft2build.h" ]]; then
    echo "FreeType headers are required. Install Homebrew freetype." >&2
    exit 1
fi

# Keep intermediate sources and objects inside the disposable staging directory.
work="$(mktemp -d "$3/.wine-build.XXXXXX")"
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/source" "$work/build"
tar -xf "$archive" -C "$work/source" --strip-components=1
LC_ALL=C
export LC_ALL
python3 "$root/scripts/wine_patches.py" fex apply "$work/source"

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

# Keep the SW UI, XML save path and WMI adapter handling in sync with master.
pe_modules=(msxml3 user32 comctl32_v6 wbemprox wined3d dnsapi combase shell32 comdlg32)
wineboot=programs/wineboot/aarch64-windows/wineboot.exe
native_modules=(dlls/ntdll/ntdll.so dlls/winemac.drv/winemac.so dlls/win32u/win32u.so
                dlls/ws2_32/ws2_32.so dlls/dnsapi/dnsapi.so)
loader=loader/wine.app/Contents/MacOS/wine
targets=("${native_modules[@]}" "$wineboot" "$loader")
for arch in aarch64-windows i386-windows; do
    targets+=("programs/explorer/$arch/explorer.exe")
    for module in "${pe_modules[@]}"; do
        targets+=("dlls/$module/$arch/$module.dll")
    done
done
make -j"${MAKE_JOBS:-3}" CODESIGN_IDENTITY=- "${targets[@]}"

/usr/bin/file "$wineboot" | grep -q 'PE32+ executable.*Aarch64'
imports="$(llvm-readobj --coff-imports "$wineboot")"
if [[ "$imports" != *"Symbol: gethostname "* || "$imports" != *"Symbol: getaddrinfo "* ]]; then
    echo "Unexpected ARM64 wineboot hostname imports" >&2
    exit 1
fi
cp "$wineboot" "$wine/lib/wine/aarch64-windows/wineboot.exe"
test -x "$loader"
cp "$loader" "$wine/lib/wine/aarch64-unix/wine.app/Contents/MacOS/wine"

for source in "${native_modules[@]}"; do
    name="${source##*/}"
    target="$wine/lib/wine/aarch64-unix/$name"
    /usr/bin/file "$source" | grep -q 'dynamically linked shared library arm64'
    cp "$source" "$target"
    /usr/bin/install_name_tool -id "@rpath/$name" "$target"
    if ! /usr/bin/otool -l "$target" | grep -F 'path @loader_path ' >/dev/null; then
        /usr/bin/install_name_tool -add_rpath '@loader_path' "$target"
    fi
    /usr/bin/codesign --force --sign - "$target"
    /usr/bin/codesign --verify --strict "$target"
done

resolver="$wine/lib/wine/aarch64-unix/macsw-resolver"
/usr/bin/clang -arch arm64 -O2 -Wall -Wextra -Werror -DMACSW_RESOLVER_MAIN -x c \
    "$work/source/include/wine/macsw_local.h" -o "$resolver"
/usr/bin/codesign --force --sign - "$resolver"
/usr/bin/codesign --verify --strict "$resolver"

for arch in aarch64-windows i386-windows; do
    for module in "${pe_modules[@]}" explorer; do
        source="dlls/$module/$arch/$module.dll"
        if [[ "$module" == explorer ]]; then
            source="programs/explorer/$arch/explorer.exe"
        fi
        if [[ "$arch" == aarch64-windows ]]; then
            /usr/bin/file "$source" | grep -q 'PE32+ executable.*Aarch64'
        else
            /usr/bin/file "$source" | grep -q 'PE32 executable.*Intel 80386'
        fi
        cp "$source" "$wine/lib/wine/$arch/${source##*/}"
    done
done

mv "$wine/lib/wine/aarch64-unix/wine.app" "$wine/lib/wine/aarch64-unix/MacSW.app"
python3 "$root/scripts/wine_patches.py" fex verify "$wine/lib/wine" "$work/build"
