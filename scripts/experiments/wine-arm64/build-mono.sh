#!/bin/bash
# Build only the native engine. Guest engines come from the same pinned
# Mono revision via the verified shared release. Keep the bundled BTLS library.
set -euo pipefail
root="$(cd "$(dirname "$0")/../../.." && pwd -P)"
source "$root/config/versions.env"
archive="$1/mono-${MONO_SOURCE_COMMIT}.tar.gz"
target="$2"
work="$3/mono-native"
test "$(shasum -a 256 "$archive" | awk '{print $1}')" = "$MONO_SOURCE_SHA256"
brew_prefix="${HOMEBREW_PREFIX:-/opt/homebrew}"
export PATH="$brew_prefix/opt/gnu-sed/libexec/gnubin:$brew_prefix/opt/coreutils/libexec/gnubin:$brew_prefix/opt/libtool/libexec/gnubin:$brew_prefix/opt/autoconf/bin:$PATH"
export LC_ALL=C
mkdir -p "$work/source" "$work/build"
tar -xf "$archive" -C "$work/source" --strip-components=1
cd "$work/source"
# The source archive omits managed-library submodules. Only generate the
# native build system, without running autogen's Git submodule updater.
cp mono/mini/Makefile.am.in mono/mini/Makefile.am
glibtoolize --copy --force
aclocal -Wnone -I m4 -I .
autoheader
automake --add-missing --copy
autoconf
cd "$work/build"
triple=aarch64-w64-mingw32
CFLAGS="-O2 -ffile-prefix-map=$work=." CXXFLAGS="-O2 -ffile-prefix-map=$work=." \
    ../source/configure --build="$(../source/config.guess)" --target="$triple" --host="$triple" \
    --with-tls=none --disable-mcs-build --enable-win32-dllmain=yes --with-libgc-threads=win32 \
    PKG_CONFIG=false mono_cv_clang=no --disable-boehm mono_feature_disable_cleanup=yes
# llvm-mingw supplies compiler-rt in place of GCC's runtime.
sed -i 's/-lgcc_s//g' libtool
export WINEPREFIX=/dev/null
for subdir in culture zlib metadata sgen utils eglib; do
    make -j"${MAKE_JOBS:-3}" -C "mono/$subdir"
done
make -j"${MAKE_JOBS:-3}" -C mono/mini built_sources
make -j"${MAKE_JOBS:-3}" -C mono/mini libmonosgen-2.0.la
aarch64-w64-mingw32-strip --strip-debug -o "$target" mono/mini/.libs/libmonosgen-2.0.dll
