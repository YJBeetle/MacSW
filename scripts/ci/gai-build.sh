#!/bin/bash
set -euo pipefail

root="$PWD"
target="$1"
work="$target/resolver-build"
mkdir -p "$work/tool" "$target/payload/lib/wine/"{aarch64-unix,aarch64-windows,i386-windows}
source config/versions.env
curl -fLsS --retry 2 "https://dl.winehq.org/wine/source/11.x/wine-$WINE_VERSION.tar.xz" -o "$work/source.tar.xz"
printf '%s  %s\n' "$WINE_SOURCE_SHA256" "$work/source.tar.xz" | shasum -a 256 -c
asset=llvm-mingw-20260616-ucrt-macos-universal.tar.xz
curl -fLsS --retry 2 "https://github.com/mstorsjo/llvm-mingw/releases/download/20260616/$asset" -o "$work/tool.tar.xz"
printf '%s  %s\n' 2cab02a2e964bd4aae981150a45985d07c657cfa8d244959eb9e2dcc5eedd7b1 "$work/tool.tar.xz" | shasum -a 256 -c
tar -xf "$work/tool.tar.xz" -C "$work/tool" --strip-components=1

export PATH="$work/tool/bin:$PATH"
bash scripts/experiments/wine-arm64/build-runtime.sh "$work/source.tar.xz" "$target/payload" "$work" > "$work/build.log" 2>&1 || {
    tail -40 "$work/build.log"
    exit 1
}
x86_64-w64-mingw32-clang -Os -Wall -Wextra -Werror -static scripts/ci/gai.c -o "$target/probe.exe" -lws2_32 -ldnsapi
