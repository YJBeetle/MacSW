#!/usr/bin/env bash
set -euo pipefail

WORKSPACE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "${WORKSPACE_ROOT}/scripts/lib/config.sh"
SOURCE_ARCHIVE="${WORKSPACE_ROOT}/dist/${WINE_SOURCE_ASSET}"
BRANDING_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0001-winemac-macsw-branding.patch"
DRIVER_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0002-winemac-metal-layer-clipping.patch"
INPUT_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0003-win32u-no-capture-resend.patch"
OPENGL_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0004-winemac-preserve-front-buffer-flush.patch"
TOPMOST_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0005-win32u-ignore-child-topmost.patch"
SPACE_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0006-winemac-preserve-solidworks-view-space.patch"
COM_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0007-combase-wait-solidworks-registration.patch"
BITMAP_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0008-winemac-bitmap-framebuffer.patch"
SOFTWARE_RENDERER_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0009-winemac-software-renderer-fallback.patch"
TREEVIEW_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0010-comctl32-treeview-image-spacing.patch"
FONTLINK_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0012-win32u-preserve-custom-font-links.patch"
SCREEN_READBACK_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0013-winemac-screen-readback.patch"
MSXML_SCHEMA_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0014-msxml-schema-cache-namespace.patch"
WBEMPROX_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0031-wbemprox-sw-empty-mac-address.patch"
WBEMPROX_IP_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0032-wbemprox-report-ip-enabled.patch"
MSXML_SERIALIZATION_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0020-msxml-preserve-empty-element-namespace.patch"
PE_MAPPING_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0015-ntdll-probe-executable-file-mappings.patch"
FILE_MANAGER_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0016-shell-native-file-manager.patch"
FILE_PANEL_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0017-comdlg32-native-file-panels.patch"
MENU_BUILDER_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0018-shell32-disable-host-menu-builder.patch"
WRITE_BUFFERS_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0019-ntdll-serialize-process-write-buffer-flush.patch"
DISPLAY_TOPOLOGY_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0021-winemac-refresh-display-topology.patch"
COCOA_STARTUP_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0022-winemac-own-cocoa-startup-state.patch"
OPENGL_TEARDOWN_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0023-winemac-serialize-cocoa-opengl-teardown.patch"
OPENGL_VIEW_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0024-winemac-preserve-software-context-view.patch"
OPENGL_RETIRE_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0025-winemac-retire-software-drawable.patch"
CHILD_VISIBILITY_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0026-winemac-hide-occluded-child-drawables.patch"
PROPSHEET_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0030-comctl32-paint-sw-lazy-property-pages.patch"
SHEETNAVIGATION_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0029-user32-scale-sw-sheet-navigation.patch"
DOCUMENTCAPTION_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0028-win32u-align-sw-document-caption-buttons.patch"
STATUSPANE_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0027-comctl32-respect-borderless-status-panes.patch"
INITIAL_DRAWABLE_CLEAR_PATCH="${WORKSPACE_ROOT}/patches/wine-crossover/0033-wined3d-clear-defined-drawable.patch"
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

BRANDING_PATCH_SHA256="$(shasum -a 256 "${BRANDING_PATCH}" | awk '{print $1}')"
DRIVER_PATCH_SHA256="$(shasum -a 256 "${DRIVER_PATCH}" | awk '{print $1}')"
INPUT_PATCH_SHA256="$(shasum -a 256 "${INPUT_PATCH}" | awk '{print $1}')"
OPENGL_PATCH_SHA256="$(shasum -a 256 "${OPENGL_PATCH}" | awk '{print $1}')"
TOPMOST_PATCH_SHA256="$(shasum -a 256 "${TOPMOST_PATCH}" | awk '{print $1}')"
SPACE_PATCH_SHA256="$(shasum -a 256 "${SPACE_PATCH}" | awk '{print $1}')"
COM_PATCH_SHA256="$(shasum -a 256 "${COM_PATCH}" | awk '{print $1}')"
BITMAP_PATCH_SHA256="$(shasum -a 256 "${BITMAP_PATCH}" | awk '{print $1}')"
SOFTWARE_RENDERER_PATCH_SHA256="$(shasum -a 256 "${SOFTWARE_RENDERER_PATCH}" | awk '{print $1}')"
TREEVIEW_PATCH_SHA256="$(shasum -a 256 "${TREEVIEW_PATCH}" | awk '{print $1}')"
FONTLINK_PATCH_SHA256="$(shasum -a 256 "${FONTLINK_PATCH}" | awk '{print $1}')"
SCREEN_READBACK_PATCH_SHA256="$(shasum -a 256 "${SCREEN_READBACK_PATCH}" | awk '{print $1}')"
MSXML_SCHEMA_PATCH_SHA256="$(shasum -a 256 "${MSXML_SCHEMA_PATCH}" | awk '{print $1}')"
WBEMPROX_PATCH_SHA256="$(shasum -a 256 "${WBEMPROX_PATCH}" | awk '{print $1}')"
WBEMPROX_IP_PATCH_SHA256="$(shasum -a 256 "${WBEMPROX_IP_PATCH}" | awk '{print $1}')"
MSXML_SERIALIZATION_PATCH_SHA256="$(shasum -a 256 "${MSXML_SERIALIZATION_PATCH}" | awk '{print $1}')"
PE_MAPPING_PATCH_SHA256="$(shasum -a 256 "${PE_MAPPING_PATCH}" | awk '{print $1}')"
FILE_MANAGER_PATCH_SHA256="$(shasum -a 256 "${FILE_MANAGER_PATCH}" | awk '{print $1}')"
FILE_PANEL_PATCH_SHA256="$(shasum -a 256 "${FILE_PANEL_PATCH}" | awk '{print $1}')"
MENU_BUILDER_PATCH_SHA256="$(shasum -a 256 "${MENU_BUILDER_PATCH}" | awk '{print $1}')"
WRITE_BUFFERS_PATCH_SHA256="$(shasum -a 256 "${WRITE_BUFFERS_PATCH}" | awk '{print $1}')"
DISPLAY_TOPOLOGY_PATCH_SHA256="$(shasum -a 256 "${DISPLAY_TOPOLOGY_PATCH}" | awk '{print $1}')"
SCRIPT_SHA256="$(shasum -a 256 "${BASH_SOURCE[0]}" | awk '{print $1}')"
COCOA_STARTUP_PATCH_SHA256="$(shasum -a 256 "${COCOA_STARTUP_PATCH}" | awk '{print $1}')"
OPENGL_TEARDOWN_PATCH_SHA256="$(shasum -a 256 "${OPENGL_TEARDOWN_PATCH}" | awk '{print $1}')"
OPENGL_VIEW_PATCH_SHA256="$(shasum -a 256 "${OPENGL_VIEW_PATCH}" | awk '{print $1}')"
OPENGL_RETIRE_PATCH_SHA256="$(shasum -a 256 "${OPENGL_RETIRE_PATCH}" | awk '{print $1}')"
CHILD_VISIBILITY_PATCH_SHA256="$(shasum -a 256 "${CHILD_VISIBILITY_PATCH}" | awk '{print $1}')"
PROPSHEET_PATCH_SHA256="$(shasum -a 256 "${PROPSHEET_PATCH}" | awk '{print $1}')"
SHEETNAVIGATION_PATCH_SHA256="$(shasum -a 256 "${SHEETNAVIGATION_PATCH}" | awk '{print $1}')"
DOCUMENTCAPTION_PATCH_SHA256="$(shasum -a 256 "${DOCUMENTCAPTION_PATCH}" | awk '{print $1}')"
STATUSPANE_PATCH_SHA256="$(shasum -a 256 "${STATUSPANE_PATCH}" | awk '{print $1}')"
INITIAL_DRAWABLE_CLEAR_PATCH_SHA256="$(shasum -a 256 "${INITIAL_DRAWABLE_CLEAR_PATCH}" | awk '{print $1}')"
BUILD_KEY="${WINE_VERSION}:${WINE_SOURCE_SHA256}:${WINE_DRIVER_DEPLOYMENT_TARGET}:${BRANDING_PATCH_SHA256}:${DRIVER_PATCH_SHA256}:${INPUT_PATCH_SHA256}:${OPENGL_PATCH_SHA256}:${TOPMOST_PATCH_SHA256}:${SPACE_PATCH_SHA256}:${BITMAP_PATCH_SHA256}:${SOFTWARE_RENDERER_PATCH_SHA256}:${TREEVIEW_PATCH_SHA256}:${FONTLINK_PATCH_SHA256}:${SCREEN_READBACK_PATCH_SHA256}:${MSXML_SCHEMA_PATCH_SHA256}:${WBEMPROX_PATCH_SHA256}:${WBEMPROX_IP_PATCH_SHA256}:${MSXML_SERIALIZATION_PATCH_SHA256}:${PE_MAPPING_PATCH_SHA256}:${FILE_MANAGER_PATCH_SHA256}:${FILE_PANEL_PATCH_SHA256}:${MENU_BUILDER_PATCH_SHA256}:${WRITE_BUFFERS_PATCH_SHA256}:${DISPLAY_TOPOLOGY_PATCH_SHA256}:${COCOA_STARTUP_PATCH_SHA256}:${OPENGL_TEARDOWN_PATCH_SHA256}:${OPENGL_VIEW_PATCH_SHA256}:${OPENGL_RETIRE_PATCH_SHA256}:${CHILD_VISIBILITY_PATCH_SHA256}:${SHEETNAVIGATION_PATCH_SHA256}:${PROPSHEET_PATCH_SHA256}:${DOCUMENTCAPTION_PATCH_SHA256}:${STATUSPANE_PATCH_SHA256}:${INITIAL_DRAWABLE_CLEAR_PATCH_SHA256}:${COM_PATCH_SHA256}:${SCRIPT_SHA256}"
ARCH_MODULES_READY=true
for ARCH in x86_64-windows i386-windows; do
    for MODULE in shell32.dll explorer.exe comdlg32.dll wined3d.dll; do
        [ -f "${OUTPUT_DIR}/${ARCH}/${MODULE}" ] || ARCH_MODULES_READY=false
    done
done
if [ -f "${WINEMAC_OUTPUT}" ] && [ -f "${WIN32U_OUTPUT}" ] && [ -f "${NTDLL_OUTPUT}" ] && [ -f "${WINE_LOADER_OUTPUT}" ] && [ -f "${COMBASE_OUTPUT}" ] && [ -f "${COMCTL32_V6_OUTPUT}" ] && [ -f "${USER32_OUTPUT}" ] && [ -f "${MSXML3_OUTPUT}" ] && [ -f "${WBEMPROX_OUTPUT}" ] && [ -f "${STAMP_FILE}" ] &&
   [ "${ARCH_MODULES_READY}" = true ] && [ "$(<"${STAMP_FILE}")" = "${BUILD_KEY}" ]; then
    echo "==> Patched Wine modules are up to date."
    exit 0
fi

STAGING_ROOT="$(mktemp -d "${WORKSPACE_ROOT}/build/.winemac.XXXXXX")"
trap 'rm -rf -- "${STAGING_ROOT}"' EXIT
SOURCE_DIR="${STAGING_ROOT}/source"
BUILD_DIR="${STAGING_ROOT}/build"
mkdir -p "${SOURCE_DIR}" "${BUILD_DIR}"
tar -xf "${SOURCE_ARCHIVE}" -C "${SOURCE_DIR}" --strip-components=1

git -C "${SOURCE_DIR}" init -q
git -C "${SOURCE_DIR}" apply --check "${BRANDING_PATCH}"
git -C "${SOURCE_DIR}" apply "${BRANDING_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${DRIVER_PATCH}"
git -C "${SOURCE_DIR}" apply "${DRIVER_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${INPUT_PATCH}"
git -C "${SOURCE_DIR}" apply "${INPUT_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${OPENGL_PATCH}"
git -C "${SOURCE_DIR}" apply "${OPENGL_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${TOPMOST_PATCH}"
git -C "${SOURCE_DIR}" apply "${TOPMOST_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${SPACE_PATCH}"
git -C "${SOURCE_DIR}" apply "${SPACE_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${COM_PATCH}"
git -C "${SOURCE_DIR}" apply "${COM_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${BITMAP_PATCH}"
git -C "${SOURCE_DIR}" apply "${BITMAP_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${SOFTWARE_RENDERER_PATCH}"
git -C "${SOURCE_DIR}" apply "${SOFTWARE_RENDERER_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${TREEVIEW_PATCH}"
git -C "${SOURCE_DIR}" apply "${TREEVIEW_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${FONTLINK_PATCH}"
git -C "${SOURCE_DIR}" apply "${FONTLINK_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${SCREEN_READBACK_PATCH}"
git -C "${SOURCE_DIR}" apply "${SCREEN_READBACK_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${MSXML_SCHEMA_PATCH}"
git -C "${SOURCE_DIR}" apply "${MSXML_SCHEMA_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${MSXML_SERIALIZATION_PATCH}"
git -C "${SOURCE_DIR}" apply "${MSXML_SERIALIZATION_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${PE_MAPPING_PATCH}"
git -C "${SOURCE_DIR}" apply "${PE_MAPPING_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${FILE_MANAGER_PATCH}"
git -C "${SOURCE_DIR}" apply "${FILE_MANAGER_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${FILE_PANEL_PATCH}"
git -C "${SOURCE_DIR}" apply "${FILE_PANEL_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${MENU_BUILDER_PATCH}"
git -C "${SOURCE_DIR}" apply "${MENU_BUILDER_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${WRITE_BUFFERS_PATCH}"
git -C "${SOURCE_DIR}" apply "${WRITE_BUFFERS_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${DISPLAY_TOPOLOGY_PATCH}"
git -C "${SOURCE_DIR}" apply "${DISPLAY_TOPOLOGY_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${COCOA_STARTUP_PATCH}"
git -C "${SOURCE_DIR}" apply "${COCOA_STARTUP_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${OPENGL_TEARDOWN_PATCH}"
git -C "${SOURCE_DIR}" apply "${OPENGL_TEARDOWN_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${OPENGL_VIEW_PATCH}"
git -C "${SOURCE_DIR}" apply "${OPENGL_VIEW_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${OPENGL_RETIRE_PATCH}"
git -C "${SOURCE_DIR}" apply "${OPENGL_RETIRE_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${CHILD_VISIBILITY_PATCH}"
git -C "${SOURCE_DIR}" apply "${CHILD_VISIBILITY_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${STATUSPANE_PATCH}"
git -C "${SOURCE_DIR}" apply "${STATUSPANE_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${DOCUMENTCAPTION_PATCH}"
git -C "${SOURCE_DIR}" apply "${DOCUMENTCAPTION_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${PROPSHEET_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${SHEETNAVIGATION_PATCH}"
git -C "${SOURCE_DIR}" apply "${PROPSHEET_PATCH}"
git -C "${SOURCE_DIR}" apply "${SHEETNAVIGATION_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${WBEMPROX_PATCH}"
git -C "${SOURCE_DIR}" apply "${WBEMPROX_PATCH}"
git -C "${SOURCE_DIR}" apply --check "${WBEMPROX_IP_PATCH}"
git -C "${SOURCE_DIR}" apply "${WBEMPROX_IP_PATCH}"

git -C "${SOURCE_DIR}" apply --check "${INITIAL_DRAWABLE_CLEAR_PATCH}"
git -C "${SOURCE_DIR}" apply "${INITIAL_DRAWABLE_CLEAR_PATCH}"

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
printf '%s' "${BUILD_KEY}" > "${STAMP_FILE}"

echo "==> Patched Wine components built: ${WINEMAC_OUTPUT}, ${WIN32U_OUTPUT}, ${NTDLL_OUTPUT}, ${WINE_LOADER_OUTPUT}, ${COMBASE_OUTPUT}, ${COMCTL32_V6_OUTPUT}, ${USER32_OUTPUT}, ${MSXML3_OUTPUT}, ${WBEMPROX_OUTPUT}"
