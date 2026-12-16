#!/usr/bin/env bash
set -euo pipefail

WORKSPACE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "${WORKSPACE_ROOT}/scripts/lib/config.sh"
SOURCE_ARCHIVE="${WORKSPACE_ROOT}/dist/${WINE_SOURCE_ASSET}"
PATCH_TOOL="${WORKSPACE_ROOT}/scripts/wine_patches.py"
OUTPUT_DIR="${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}"
WINEMAC_OUTPUT="${OUTPUT_DIR}/winemac.so"
WIN32U_OUTPUT="${OUTPUT_DIR}/win32u.so"
NTDLL_OUTPUT="${OUTPUT_DIR}/ntdll.so"
WINE_LOADER_OUTPUT="${OUTPUT_DIR}/MacSW"
COMBASE_OUTPUT="${OUTPUT_DIR}/combase.dll"
COMCTL32_V6_OUTPUT="${OUTPUT_DIR}/comctl32_v6.dll"
USER32_OUTPUT="${OUTPUT_DIR}/user32.dll"
MSXML3_OUTPUT="${OUTPUT_DIR}/msxml3.dll"
WBEMPROX_OUTPUT="${OUTPUT_DIR}/wbemprox.dll"
STAMP_FILE="${OUTPUT_DIR}/build-key"

if [ -x /opt/homebrew/opt/bison/bin/bison ]; then
    BISON_BIN=/opt/homebrew/opt/bison/bin/bison
elif [ -x /usr/local/opt/bison/bin/bison ]; then
    BISON_BIN=/usr/local/opt/bison/bin/bison
else
    echo "GNU Bison is required. Install it with: brew install bison" >&2
    exit 1
fi

if [ -f /opt/homebrew/opt/freetype/include/freetype2/ft2build.h ]; then
    FREETYPE_INCLUDE=/opt/homebrew/opt/freetype/include/freetype2
elif [ -f /usr/local/opt/freetype/include/freetype2/ft2build.h ]; then
    FREETYPE_INCLUDE=/usr/local/opt/freetype/include/freetype2
else
    echo "FreeType headers are required to build win32u.so. Install them with: brew install freetype" >&2
    exit 1
fi

mkdir -p "${WORKSPACE_ROOT}/dist" "${WORKSPACE_ROOT}/build"

if [ ! -f "${SOURCE_ARCHIVE}" ]; then
    echo "Missing Wine source archive. Run: make fetch-wine-source" >&2
    exit 1
fi

ACTUAL_SOURCE_SHA256="$(shasum -a 256 "${SOURCE_ARCHIVE}" | awk '{print $1}')"
if [ "${ACTUAL_SOURCE_SHA256}" != "${WINE_SOURCE_SHA256}" ]; then
    echo "Wine source archive SHA-256 mismatch; refusing to build." >&2
    exit 1
fi

PATCH_DIGEST="$(python3 "$PATCH_TOOL" rosetta digest)"
SCRIPT_SHA256="$(shasum -a 256 "${BASH_SOURCE[0]}" "$PATCH_TOOL" | shasum -a 256 | awk '{print $1}')"
BUILD_KEY="${WINE_VERSION}:${WINE_SOURCE_SHA256}:${WINE_DRIVER_DEPLOYMENT_TARGET}:${PATCH_DIGEST}:${SCRIPT_SHA256}"
ARCH_MODULES_READY=true
for ARCH in x86_64-windows i386-windows; do
    for MODULE in shell32.dll explorer.exe comdlg32.dll wined3d.dll; do
        [ -f "${OUTPUT_DIR}/${ARCH}/${MODULE}" ] || ARCH_MODULES_READY=false
    done
done
if [ -f "${WINEMAC_OUTPUT}" ] && [ -f "${WIN32U_OUTPUT}" ] && [ -f "${NTDLL_OUTPUT}" ] && [ -f "${WINE_LOADER_OUTPUT}" ] && [ -f "${COMBASE_OUTPUT}" ] && [ -f "${COMCTL32_V6_OUTPUT}" ] && [ -f "${USER32_OUTPUT}" ] && [ -f "${MSXML3_OUTPUT}" ] && [ -f "${WBEMPROX_OUTPUT}" ] && [ -f "${STAMP_FILE}" ] &&
   [ "${ARCH_MODULES_READY}" = true ] && [ "$(<"${STAMP_FILE}")" = "${BUILD_KEY}" ]; then
    python3 "$PATCH_TOOL" rosetta verify "$OUTPUT_DIR"
    echo "==> Patched Wine modules are up to date."
    exit 0
fi

STAGING_ROOT="$(mktemp -d "${WORKSPACE_ROOT}/build/.winemac.XXXXXX")"
trap 'rm -rf -- "${STAGING_ROOT}"' EXIT
SOURCE_DIR="${STAGING_ROOT}/source"
BUILD_DIR="${STAGING_ROOT}/build"
mkdir -p "${SOURCE_DIR}" "${BUILD_DIR}"
tar -xf "${SOURCE_ARCHIVE}" -C "${SOURCE_DIR}" --strip-components=1

python3 "$PATCH_TOOL" rosetta apply "$SOURCE_DIR"

export MACOSX_DEPLOYMENT_TARGET="${WINE_DRIVER_DEPLOYMENT_TARGET}"
pushd "${BUILD_DIR}" >/dev/null
FREETYPE_CFLAGS="-I${FREETYPE_INCLUDE}" \
FREETYPE_LIBS=" " \
ac_cv_lib_soname_freetype=libfreetype.6.dylib \
"${SOURCE_DIR}/configure" \
    --build=x86_64-apple-darwin \
    --enable-archs=i386,x86_64 \
    --disable-tests \
    --disable-winebth_sys \
    --without-alsa \
    --without-capi \
    --with-coreaudio \
    --without-cups \
    --without-dbus \
    --without-ffmpeg \
    --without-fontconfig \
    --with-freetype \
    --without-gettext \
    --without-gettextpo \
    --without-gphoto \
    --without-gnutls \
    --without-gssapi \
    --without-gstreamer \
    --without-inotify \
    --without-krb5 \
    --without-netapi \
    --without-opencl \
    --without-opengl \
    --without-oss \
    --without-pcap \
    --without-pcsclite \
    --with-pthread \
    --without-pulse \
    --without-sane \
    --without-sdl \
    --without-udev \
    --without-usb \
    --without-v4l2 \
    --with-vulkan \
    --without-wayland \
    --without-x \
    CC="/usr/bin/clang -arch x86_64 -mmacosx-version-min=${WINE_DRIVER_DEPLOYMENT_TARGET}" \
    CXX="/usr/bin/clang++ -arch x86_64 -mmacosx-version-min=${WINE_DRIVER_DEPLOYMENT_TARGET}" \
    CFLAGS="-O2" \
    LDFLAGS="-arch x86_64 -mmacosx-version-min=${WINE_DRIVER_DEPLOYMENT_TARGET} -Wl,-rpath,@loader_path" \
    BISON="${BISON_BIN}" \
    ac_cv_lib_soname_vulkan=libvulkan.1.dylib
popd >/dev/null

MAKE_JOBS="${MAKE_JOBS:-$(sysctl -n hw.logicalcpu 2>/dev/null || printf '4')}"
make -C "${BUILD_DIR}" -j"${MAKE_JOBS}" \
    dlls/winemac.drv/winemac.so \
    dlls/win32u/win32u.so \
    dlls/ntdll/ntdll.so \
    dlls/combase/x86_64-windows/combase.dll \
    dlls/comctl32_v6/x86_64-windows/comctl32_v6.dll \
    dlls/user32/x86_64-windows/user32.dll \
    dlls/msxml3/x86_64-windows/msxml3.dll \
    dlls/wbemprox/x86_64-windows/wbemprox.dll \
    dlls/shell32/x86_64-windows/shell32.dll \
    dlls/shell32/i386-windows/shell32.dll \
    dlls/wined3d/x86_64-windows/wined3d.dll \
    dlls/wined3d/i386-windows/wined3d.dll \
    dlls/comdlg32/x86_64-windows/comdlg32.dll \
    dlls/comdlg32/i386-windows/comdlg32.dll \
    programs/explorer/x86_64-windows/explorer.exe \
    programs/explorer/i386-windows/explorer.exe \
    loader/wine

mkdir -p "${OUTPUT_DIR}"
cp "${BUILD_DIR}/dlls/winemac.drv/winemac.so" "${WINEMAC_OUTPUT}.new"
cp "${BUILD_DIR}/dlls/win32u/win32u.so" "${WIN32U_OUTPUT}.new"
cp "${BUILD_DIR}/dlls/ntdll/ntdll.so" "${NTDLL_OUTPUT}.new"
cp "${BUILD_DIR}/loader/wine" "${WINE_LOADER_OUTPUT}.new"
cp "${BUILD_DIR}/dlls/combase/x86_64-windows/combase.dll" "${COMBASE_OUTPUT}.new"
cp "${BUILD_DIR}/dlls/comctl32_v6/x86_64-windows/comctl32_v6.dll" "${COMCTL32_V6_OUTPUT}.new"
cp "${BUILD_DIR}/dlls/user32/x86_64-windows/user32.dll" "${USER32_OUTPUT}.new"
cp "${BUILD_DIR}/dlls/msxml3/x86_64-windows/msxml3.dll" "${MSXML3_OUTPUT}.new"
cp "${BUILD_DIR}/dlls/wbemprox/x86_64-windows/wbemprox.dll" "${WBEMPROX_OUTPUT}.new"
# This is a Wine PE module, not Mach-O: verify architecture, do not codesign it.
file "${COMBASE_OUTPUT}.new" | grep -q 'PE32+ executable.*x86-64'
file "${COMCTL32_V6_OUTPUT}.new" | grep -q 'PE32+ executable.*x86-64'
file "${USER32_OUTPUT}.new" | grep -q 'PE32+ executable.*x86-64'
file "${MSXML3_OUTPUT}.new" | grep -q 'PE32+ executable.*x86-64'
file "${WBEMPROX_OUTPUT}.new" | grep -q 'PE32+ executable.*x86-64'
install_name_tool -id winemac.so "${WINEMAC_OUTPUT}.new"
install_name_tool -id win32u.so "${WIN32U_OUTPUT}.new"
install_name_tool -id ntdll.so "${NTDLL_OUTPUT}.new"
install_name_tool -add_rpath '@loader_path/../../' "${WIN32U_OUTPUT}.new"
for MODULE in "${WINEMAC_OUTPUT}.new" "${WIN32U_OUTPUT}.new" "${NTDLL_OUTPUT}.new" "${WINE_LOADER_OUTPUT}.new"; do
    codesign --force --sign - "${MODULE}"
    file "${MODULE}" | grep -q 'x86_64'
    codesign --verify --verbose=2 "${MODULE}"
done
unset MODULE
mv "${WINEMAC_OUTPUT}.new" "${WINEMAC_OUTPUT}"
mv "${WIN32U_OUTPUT}.new" "${WIN32U_OUTPUT}"
mv "${NTDLL_OUTPUT}.new" "${NTDLL_OUTPUT}"
mv "${WINE_LOADER_OUTPUT}.new" "${WINE_LOADER_OUTPUT}"
mv "${COMBASE_OUTPUT}.new" "${COMBASE_OUTPUT}"
mv "${COMCTL32_V6_OUTPUT}.new" "${COMCTL32_V6_OUTPUT}"
mv "${USER32_OUTPUT}.new" "${USER32_OUTPUT}"
mv "${MSXML3_OUTPUT}.new" "${MSXML3_OUTPUT}"
mv "${WBEMPROX_OUTPUT}.new" "${WBEMPROX_OUTPUT}"
for ARCH in x86_64-windows i386-windows; do
    mkdir -p "${OUTPUT_DIR}/${ARCH}"
    for MODULE in shell32.dll explorer.exe comdlg32.dll wined3d.dll; do
        case "${MODULE}" in
            shell32.dll) SOURCE_MODULE=dlls/shell32 ;;
            comdlg32.dll) SOURCE_MODULE=dlls/comdlg32 ;;
            wined3d.dll) SOURCE_MODULE=dlls/wined3d ;;
            explorer.exe) SOURCE_MODULE=programs/explorer ;;
        esac
        cp "${BUILD_DIR}/${SOURCE_MODULE}/${ARCH}/${MODULE}" "${OUTPUT_DIR}/${ARCH}/${MODULE}.new"
        file "${OUTPUT_DIR}/${ARCH}/${MODULE}.new" | grep -q 'PE32.*executable'
        mv "${OUTPUT_DIR}/${ARCH}/${MODULE}.new" "${OUTPUT_DIR}/${ARCH}/${MODULE}"
    done
done
python3 "$PATCH_TOOL" rosetta verify "$OUTPUT_DIR" "$BUILD_DIR"
printf '%s' "${BUILD_KEY}" > "${STAMP_FILE}"

echo "==> Patched Wine components built: ${WINEMAC_OUTPUT}, ${WIN32U_OUTPUT}, ${NTDLL_OUTPUT}, ${WINE_LOADER_OUTPUT}, ${COMBASE_OUTPUT}, ${COMCTL32_V6_OUTPUT}, ${USER32_OUTPUT}, ${MSXML3_OUTPUT}, ${WBEMPROX_OUTPUT}"
