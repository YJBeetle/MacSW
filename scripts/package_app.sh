#!/usr/bin/env bash
set -euo pipefail

WORKSPACE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "${WORKSPACE_ROOT}/scripts/lib/config.sh"

APP_NAME="MacSW"
case "${MACSW_WINE_VARIANT:-standard}" in
    standard) ;;
    fex) export MACSW_INCLUDE_WINE_FEX=1 ;;
    *) echo "MACSW_WINE_VARIANT must be standard or fex" >&2; exit 1 ;;
esac
case "${MACSW_INCLUDE_WINE_FEX:-0}" in
    0|1) ;;
    *) echo "MACSW_INCLUDE_WINE_FEX must be 0 or 1" >&2; exit 1 ;;
esac
bash "${WORKSPACE_ROOT}/scripts/build_native_file_panel.sh"
BUILD_ROOT="${WORKSPACE_ROOT}/build"
OUTPUT_ROOT="${BUILD_ROOT}/app"
if [[ "${MACSW_WINE_VARIANT:-standard}" == fex ]]; then
    OUTPUT_ROOT="${OUTPUT_ROOT}/fex"
fi
FINAL_APP_DIR="${MACSW_APP_OUTPUT:-${OUTPUT_ROOT}/${APP_NAME}.app}"
LAUNCHER_BIN="${BUILD_ROOT}/bootstrap/MacSW"
APP_ICON="${BUILD_ROOT}/resources/AppIcon.icns"
MACSW_LICENSE="${WORKSPACE_ROOT}/LICENSE"
MACSW_NOTICE="${WORKSPACE_ROOT}/NOTICE"
WINE_ARCHIVE="${WORKSPACE_ROOT}/dist/${WINE_RUNTIME_ASSET}"
WINE_SOURCE_ARCHIVE="${WORKSPACE_ROOT}/dist/${WINE_SOURCE_ASSET}"
WINE_SOURCE_NOTICE_TEMPLATE="${WORKSPACE_ROOT}/resources/licenses/Wine-SOURCE.txt.in"
WINEMAC_PATCH="${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/winemac.so"
WIN32U_PATCH="${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/win32u.so"
NTDLL_PATCH="${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/ntdll.so"
COMBASE_PATCH="${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/combase.dll"
COMCTL32_V6_PATCH="${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/comctl32_v6.dll"
USER32_PATCH="${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/user32.dll"
MSXML3_PATCH="${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/msxml3.dll"
WBEMPROX_PATCH="${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/wbemprox.dll"
WINE_LOADER_PATCH="${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/MacSW"
ARCH_PATCH_DIR="${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}"
MONO_PATCH="${WORKSPACE_ROOT}/dist/${MONO_PATCH_RELEASE}/libmono-2.0-x86.dll"
MONO_MSCORLIB="${WORKSPACE_ROOT}/dist/${MONO_PATCH_RELEASE}/mscorlib.dll"
MONO_REGASM_X86="${WORKSPACE_ROOT}/dist/${MONO_PATCH_RELEASE}/regasm-x86.exe"
MONO_REGASM_X64="${WORKSPACE_ROOT}/dist/${MONO_PATCH_RELEASE}/regasm-x86_64.exe"
MONO_CCW_DLL="${WORKSPACE_ROOT}/dist/${MONO_PATCH_RELEASE}/libmono-2.0-x86_64.dll"
MONO_SOURCE_ARCHIVE="${WORKSPACE_ROOT}/dist/${MONO_SOURCE_ASSET}"
STDOLE_DLL="${WORKSPACE_ROOT}/dist/${STDOLE_OUTPUT_DIRECTORY}/stdole.dll"
SEVEN_Z_BIN="${WORKSPACE_ROOT}/dist/7zz"
SWCLI_ROOT="${WORKSPACE_ROOT}/Dependencies/SWCLI"
SWCLI_SOURCE="${SWCLI_ROOT}/src/swcli"
SWCLI_LICENSE="${SWCLI_ROOT}/LICENSE"
SWCLI_LAUNCHER="${WORKSPACE_ROOT}/scripts/swcli/swcli"
SWCLI_NATIVE_PATH_HELPER="${WORKSPACE_ROOT}/scripts/swcli/swcli-path"
SWCLI_NATIVE_PATH_SCRIPT="${WORKSPACE_ROOT}/scripts/swcli/swcli_path.py"
SWCLI_RUNTIME_SYNC="${WORKSPACE_ROOT}/scripts/swcli/swcli_runtime.py"
SWCLI_PATH_HELPER="${BUILD_ROOT}/native/swcli_path.exe"
SWCLI_PYTHON_ARCHIVE="${WORKSPACE_ROOT}/dist/${SWCLI_PYTHON_ARCHIVE_ASSET}"
SWCLI_PYWIN32_WHEEL="${WORKSPACE_ROOT}/dist/${SWCLI_PYWIN32_WHEEL_ASSET}"
SWCLI_NATIVE_PYTHON_ARCHIVE="${WORKSPACE_ROOT}/dist/${SWCLI_NATIVE_PYTHON_ARCHIVE_ASSET}"

require_file() {
    if [ ! -f "$1" ]; then
        echo "Missing package input: $1" >&2
        exit 1
    fi
}

for PACKAGE_INPUT in "${LAUNCHER_BIN}" "${APP_ICON}" "${MACSW_LICENSE}" "${MACSW_NOTICE}" \
    "${WINE_ARCHIVE}" "${WINE_SOURCE_ARCHIVE}" "${WINE_SOURCE_NOTICE_TEMPLATE}" \
    "${WINEMAC_PATCH}" "${WIN32U_PATCH}" "${NTDLL_PATCH}" "${COMBASE_PATCH}" "${COMCTL32_V6_PATCH}" "${USER32_PATCH}" "${MSXML3_PATCH}" "${WBEMPROX_PATCH}" "${WINE_LOADER_PATCH}" "${MONO_PATCH}" "${MONO_MSCORLIB}" \
    "${MONO_REGASM_X86}" "${MONO_REGASM_X64}" "${MONO_CCW_DLL}" "${MONO_SOURCE_ARCHIVE}" "${STDOLE_DLL}" "${SEVEN_Z_BIN}" \
    "${SWCLI_SOURCE}/__init__.py" "${SWCLI_LICENSE}" "${SWCLI_LAUNCHER}" \
    "${SWCLI_NATIVE_PATH_HELPER}" "${SWCLI_NATIVE_PATH_SCRIPT}" "${SWCLI_PATH_HELPER}" \
    "${SWCLI_PYTHON_ARCHIVE}" "${SWCLI_PYWIN32_WHEEL}" \
    "${SWCLI_NATIVE_PYTHON_ARCHIVE}" "${SWCLI_WHEEL_MANIFEST}"; do
    require_file "${PACKAGE_INPUT}"
done
unset PACKAGE_INPUT
for ARCH in x86_64-windows i386-windows; do
    for MODULE in shell32.dll explorer.exe comdlg32.dll wined3d.dll; do
        require_file "${ARCH_PATCH_DIR}/${ARCH}/${MODULE}"
    done
done

test "$(shasum -a 256 "${WINE_ARCHIVE}" | awk '{print $1}')" = "${WINE_RUNTIME_SHA256}" || { echo "Wine runtime checksum mismatch" >&2; exit 1; }
test "$(shasum -a 256 "${WINE_SOURCE_ARCHIVE}" | awk '{print $1}')" = "${WINE_SOURCE_SHA256}" || { echo "Wine source checksum mismatch" >&2; exit 1; }
test "$(shasum -a 256 "${MONO_PATCH}" | awk '{print $1}')" = "${MONO_PATCH_SHA256}" || { echo "Mono patch checksum mismatch" >&2; exit 1; }
test "$(shasum -a 256 "${MONO_CCW_DLL}" | awk '{print $1}')" = "${MONO_X64_SHA256}" || { echo "Shared Mono x64 checksum mismatch" >&2; exit 1; }
test "$(shasum -a 256 "${MONO_SOURCE_ARCHIVE}" | awk '{print $1}')" = "${MONO_SOURCE_SHA256}" || { echo "Shared Mono source checksum mismatch" >&2; exit 1; }
test "$(shasum -a 256 "${MONO_MSCORLIB}" | awk '{print $1}')" = "${MONO_MSCORLIB_SHA256}" || { echo "Mono mscorlib checksum mismatch" >&2; exit 1; }
test "$(shasum -a 256 "${MONO_REGASM_X86}" | awk '{print $1}')" = "${MONO_REGASM_X86_SHA256}" || { echo "x86 RegAsm checksum mismatch" >&2; exit 1; }
test "$(shasum -a 256 "${MONO_REGASM_X64}" | awk '{print $1}')" = "${MONO_REGASM_X64_SHA256}" || { echo "x64 RegAsm checksum mismatch" >&2; exit 1; }
test "$(shasum -a 256 "${STDOLE_DLL}" | awk '{print $1}')" = "${STDOLE_DLL_SHA256}" || { echo "stdole DLL checksum mismatch" >&2; exit 1; }
test "$(shasum -a 256 "${SWCLI_PYTHON_ARCHIVE}" | awk '{print $1}')" = "${SWCLI_PYTHON_ARCHIVE_SHA256}" || { echo "Windows Python archive checksum mismatch" >&2; exit 1; }
test "$(shasum -a 256 "${SWCLI_PYWIN32_WHEEL}" | awk '{print $1}')" = "${SWCLI_PYWIN32_WHEEL_SHA256}" || { echo "pywin32 wheel checksum mismatch" >&2; exit 1; }
test "$(shasum -a 256 "${SWCLI_NATIVE_PYTHON_ARCHIVE}" | awk '{print $1}')" = "${SWCLI_NATIVE_PYTHON_ARCHIVE_SHA256}" || { echo "native macOS Python archive checksum mismatch" >&2; exit 1; }
ACTUAL_SWCLI_COMMIT="$(git -C "${SWCLI_ROOT}" rev-parse HEAD)"
test "${ACTUAL_SWCLI_COMMIT}" = "${SWCLI_SOURCE_COMMIT}" || {
    echo "SWCLI submodule mismatch: expected ${SWCLI_SOURCE_COMMIT}, got ${ACTUAL_SWCLI_COMMIT}" >&2
    exit 1
}

mkdir -p "${BUILD_ROOT}/app"
STAGING_ROOT="$(mktemp -d "${BUILD_ROOT}/app/.package.XXXXXX")"
trap 'rm -rf -- "${STAGING_ROOT}"' EXIT
APP_DIR="${STAGING_ROOT}/${APP_NAME}.app"
CONTENTS_DIR="${APP_DIR}/Contents"
MAC_OS_DIR="${CONTENTS_DIR}/MacOS"
RESOURCES_DIR="${CONTENTS_DIR}/Resources"
FRAMEWORKS_DIR="${CONTENTS_DIR}/Frameworks"

echo "==> Assembling ${APP_NAME}.app..."
mkdir -p "${MAC_OS_DIR}" "${RESOURCES_DIR}" "${FRAMEWORKS_DIR}"
mkdir -p "${CONTENTS_DIR}/Helpers"
ditto "${BUILD_ROOT}/native/MacSWFilePanel.app" "${CONTENTS_DIR}/Helpers/MacSWFilePanel.app"
build_quicklook_extension() {
    local name="$1" plist="$2" extension="${CONTENTS_DIR}/PlugIns/$1.appex"
    shift 2
    mkdir -p "${extension}/Contents/MacOS"
    cp "${WORKSPACE_ROOT}/resources/${plist}" "${extension}/Contents/Info.plist"
    /usr/libexec/PlistBuddy -c "Set :CFBundleVersion ${APP_BUILD}" "${extension}/Contents/Info.plist"
    /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString ${APP_VERSION}" "${extension}/Contents/Info.plist"
    /usr/bin/clang -fobjc-arc -fapplication-extension -Wall -Wextra -Werror \
        -arch arm64 -arch x86_64 -mmacosx-version-min="${MACOS_DEPLOYMENT_TARGET}" \
        "${WORKSPACE_ROOT}/native/macsw_quicklook.m" -framework Foundation -framework ImageIO \
        -framework CoreGraphics -lz -Wl,-e,_NSExtensionMain "$@" \
        -o "${extension}/Contents/MacOS/${name}"
    /usr/bin/codesign --force --sign - --entitlements "${WORKSPACE_ROOT}/resources/signing/quicklook.plist" "${extension}"
}
build_quicklook_extension MacSWQuickLook QuickLook-Info.plist -framework QuickLookUI -framework UniformTypeIdentifiers
build_quicklook_extension MacSWThumbnail Thumbnail-Info.plist -DMACSW_QUICKLOOK_THUMBNAIL -framework QuickLookThumbnailing
cp "${LAUNCHER_BIN}" "${MAC_OS_DIR}/MacSW"
cp "${WORKSPACE_ROOT}/resources/Info.plist.in" "${CONTENTS_DIR}/Info.plist"
python3 "${WORKSPACE_ROOT}/scripts/package_updater.py" --app "${APP_DIR}" \
    --framework "$(cat "${BUILD_ROOT}/bootstrap/sparkle-framework-path")" \
    --license "${BUILD_ROOT}/bootstrap/Sparkle-LICENSE"
cp "${APP_ICON}" "${RESOURCES_DIR}/AppIcon.icns"
mkdir -p "${RESOURCES_DIR}/managed"
cp -p "${STDOLE_DLL}" "${RESOURCES_DIR}/managed/stdole.dll"
MESA_GLU_ARCHIVE="${STAGING_ROOT}/glu-9.0.3.tar.xz"
curl --fail --silent --show-error --location --retry 2 --proto '=https' \
    https://archive.mesa3d.org/glu/glu-9.0.3.tar.xz -o "${MESA_GLU_ARCHIVE}"
python3 -B "${WORKSPACE_ROOT}/scripts/experiments/mesa-glu/build.py" \
    --source "${MESA_GLU_ARCHIVE}" --output "${STAGING_ROOT}/mesa-glu"
mkdir -p "${RESOURCES_DIR}/licenses/MesaGLU"
cp "${STAGING_ROOT}/mesa-glu/glu32.dll" "${RESOURCES_DIR}/managed/glu32.dll"
cp "${MESA_GLU_ARCHIVE}" "${RESOURCES_DIR}/licenses/MesaGLU/"
cp "${WORKSPACE_ROOT}/scripts/experiments/mesa-glu/build.py" "${RESOURCES_DIR}/licenses/MesaGLU/"
cp -p "${SEVEN_Z_BIN}" "${MAC_OS_DIR}/7zz"
ln -sf 7zz "${MAC_OS_DIR}/7z"
SWCLI_RUNTIME="${RESOURCES_DIR}/SWCLI/runtime/Python311"
SWCLI_SITE_PACKAGES="${SWCLI_RUNTIME}/Lib/site-packages"
SWCLI_NATIVE_RUNTIME="${RESOURCES_DIR}/SWCLI/runtime/PythonNative"
SWCLI_NATIVE_SITE_PACKAGES="${SWCLI_NATIVE_RUNTIME}/lib/python3.11/site-packages"
mkdir -p "${RESOURCES_DIR}/SWCLI/bin" "${SWCLI_SITE_PACKAGES}" \
    "${SWCLI_NATIVE_RUNTIME}" "${SWCLI_NATIVE_SITE_PACKAGES}" \
    "${RESOURCES_DIR}/SWCLI/licenses"
# Scripts are resources; this location also avoids colliding with SWCLI on
# case-insensitive filesystems. The public executable is a relative alias.
cp -p "${SWCLI_LAUNCHER}" "${RESOURCES_DIR}/SWCLI/bin/swcli"
chmod +x "${RESOURCES_DIR}/SWCLI/bin/swcli"
ln -s ../Resources/SWCLI/bin/swcli "${MAC_OS_DIR}/swcli"
unzip -q "${SWCLI_PYTHON_ARCHIVE}" -d "${SWCLI_RUNTIME}"
unzip -q "${SWCLI_PYWIN32_WHEEL}" -d "${SWCLI_SITE_PACKAGES}"
tar -xzf "${SWCLI_NATIVE_PYTHON_ARCHIVE}" -C "${SWCLI_NATIVE_RUNTIME}" \
    --strip-components=1
bash "${WORKSPACE_ROOT}/scripts/package_swcli_dependencies.sh" \
    "${SWCLI_SITE_PACKAGES}" "${SWCLI_NATIVE_SITE_PACKAGES}"
cp -p "${SWCLI_WHEEL_MANIFEST}" "${RESOURCES_DIR}/SWCLI/wheels.tsv"
tr -d '\r' < "${SWCLI_RUNTIME}/python311._pth" | awk '
    /^#import site$/ { print "Lib\\site-packages"; print "import site"; next }
    { print }
' > "${SWCLI_RUNTIME}/python311._pth.new"
mv "${SWCLI_RUNTIME}/python311._pth.new" "${SWCLI_RUNTIME}/python311._pth"
rsync -a --exclude='__pycache__' --exclude='*.pyc' \
    "${SWCLI_SOURCE}/" "${SWCLI_SITE_PACKAGES}/swcli/"
rsync -a --exclude='__pycache__' --exclude='*.pyc' \
    "${SWCLI_SOURCE}/" "${SWCLI_NATIVE_SITE_PACKAGES}/swcli/"
cp -p "${SWCLI_LICENSE}" "${RESOURCES_DIR}/SWCLI/licenses/SWCLI-LICENSE"
unzip -p "${SWCLI_PYTHON_ARCHIVE}" LICENSE.txt \
    > "${RESOURCES_DIR}/SWCLI/licenses/Python-LICENSE.txt"
unzip -p "${SWCLI_PYWIN32_WHEEL}" win32/License.txt \
    > "${RESOURCES_DIR}/SWCLI/licenses/pywin32-LICENSE.txt"
cp -p "${SWCLI_NATIVE_RUNTIME}/lib/python3.11/LICENSE.txt" \
    "${RESOURCES_DIR}/SWCLI/licenses/Python-Native-LICENSE.txt"
cp -p "${SWCLI_PATH_HELPER}" "${RESOURCES_DIR}/SWCLI/bin/swcli_path.exe"
cp -p "${SWCLI_NATIVE_PATH_HELPER}" "${RESOURCES_DIR}/SWCLI/bin/swcli-path"
cp -p "${SWCLI_NATIVE_PATH_SCRIPT}" "${RESOURCES_DIR}/SWCLI/bin/swcli_path.py"
cp -p "${SWCLI_RUNTIME_SYNC}" "${RESOURCES_DIR}/SWCLI/bin/swcli_runtime.py"
cp -p "${WORKSPACE_ROOT}/scripts/swcli/swcli_update.py" "${RESOURCES_DIR}/SWCLI/bin/swcli_update.py"
cp -p "${WORKSPACE_ROOT}/scripts/swcli/wine_runtime.py" "${RESOURCES_DIR}/SWCLI/bin/wine_runtime.py"
cp -p "${WORKSPACE_ROOT}/scripts/swcli/swcli-daemon-utils" "${RESOURCES_DIR}/SWCLI/bin/swcli-daemon-utils"
chmod +x "${RESOURCES_DIR}/SWCLI/bin/swcli-daemon-utils"
cp -p "${WORKSPACE_ROOT}/scripts/swcli/open_document.py" "${RESOURCES_DIR}/SWCLI/bin/open_document.py"
mkdir -p "${RESOURCES_DIR}/SWCLI/skills"
cp -R "${WORKSPACE_ROOT}/resources/skills/macsw" "${RESOURCES_DIR}/SWCLI/skills/"
cp -p "${SWCLI_NATIVE_SITE_PACKAGES}/swcli/skills/swcli/references/usage.md" \
    "${RESOURCES_DIR}/SWCLI/skills/macsw/references/usage.md"
cp -p "${SWCLI_NATIVE_SITE_PACKAGES}/swcli/skills/swcli/references/mcp.md" \
    "${RESOURCES_DIR}/SWCLI/skills/macsw/references/mcp.md"
chmod +x "${RESOURCES_DIR}/SWCLI/bin/swcli-path"
"${SWCLI_NATIVE_RUNTIME}/bin/python3" -I -B "${SWCLI_RUNTIME_SYNC}" \
    --contents "${CONTENTS_DIR}" --build-manifest \
    --version "${SWCLI_VERSION}" --source-commit "${SWCLI_SOURCE_COMMIT}"

MACSW_LICENSES_DIR="${RESOURCES_DIR}/licenses/MacSW"
mkdir -p "${MACSW_LICENSES_DIR}"
cp -p "${MACSW_LICENSE}" "${MACSW_LICENSES_DIR}/Apache-2.0.txt"
cp -p "${MACSW_NOTICE}" "${MACSW_LICENSES_DIR}/NOTICE"

WINE_LICENSES_DIR="${RESOURCES_DIR}/licenses/Wine"
mkdir -p "${WINE_LICENSES_DIR}"
tar -xOf "${WINE_SOURCE_ARCHIVE}" "wine-${WINE_VERSION}/COPYING.LIB" \
    > "${WINE_LICENSES_DIR}/LGPL-2.1.txt"
sed \
    -e "s|@WINE_VERSION@|${WINE_VERSION}|g" \
    -e "s|@WINE_SOURCE_URL@|${WINE_SOURCE_URL}|g" \
    -e "s|@WINE_SOURCE_SHA256@|${WINE_SOURCE_SHA256}|g" \
    "${WINE_SOURCE_NOTICE_TEMPLATE}" > "${WINE_LICENSES_DIR}/SOURCE.txt"

/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString ${APP_VERSION}" "${CONTENTS_DIR}/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion ${APP_BUILD}" "${CONTENTS_DIR}/Info.plist"
/usr/libexec/PlistBuddy -c "Set :MacSWWineVersion ${WINE_VERSION}" "${CONTENTS_DIR}/Info.plist"
/usr/libexec/PlistBuddy -c "Set :MacSWMonoVersion ${WINE_MONO_VERSION}" "${CONTENTS_DIR}/Info.plist"
/usr/libexec/PlistBuddy -c "Set :MacSWMonoPatchSHA256 ${MONO_PATCH_SHA256}" "${CONTENTS_DIR}/Info.plist"
/usr/libexec/PlistBuddy -c "Set :MacSWMonoMscorlibSHA256 ${MONO_MSCORLIB_SHA256}" "${CONTENTS_DIR}/Info.plist"
/usr/libexec/PlistBuddy -c "Set :MacSWMonoRegAsmX86SHA256 ${MONO_REGASM_X86_SHA256}" "${CONTENTS_DIR}/Info.plist"
/usr/libexec/PlistBuddy -c "Set :MacSWMonoRegAsmX64SHA256 ${MONO_REGASM_X64_SHA256}" "${CONTENTS_DIR}/Info.plist"
/usr/libexec/PlistBuddy -c "Set :MacSWStdoleVersion ${STDOLE_VERSION}" "${CONTENTS_DIR}/Info.plist"
/usr/libexec/PlistBuddy -c "Set :MacSWStdoleSHA256 ${STDOLE_DLL_SHA256}" "${CONTENTS_DIR}/Info.plist"
/usr/libexec/PlistBuddy -c "Set :LSMinimumSystemVersion ${MACOS_DEPLOYMENT_TARGET}" "${CONTENTS_DIR}/Info.plist"

WINE_UNPACK="${STAGING_ROOT}/runtime"
mkdir -p "${WINE_UNPACK}"
tar -xf "${WINE_ARCHIVE}" -C "${WINE_UNPACK}"
# Wine is a mixed native/PE/data tree, not an Apple framework. Dotted data
# directories (icd.d, wine-mono-11.3.0, etc.) must not be parsed as nested
# code bundles. Keep the original public runtime path as a relative alias.
mv "${WINE_UNPACK}/Wine Devel.app/Contents/Resources/wine" "${RESOURCES_DIR}/Wine"
ln -s ../Resources/Wine "${FRAMEWORKS_DIR}/wine"
ln -sf wine "${FRAMEWORKS_DIR}/wine/bin/wineloader"

# Hardened dyld compares the requested leaf name with the library's LC_ID_DYLIB.
# The Wine archive ships this versioned file with an unversioned install name.
INOTIFY_LIBRARY="${RESOURCES_DIR}/Wine/lib/libinotify.0.dylib"
install_name_tool -id libinotify.0.dylib "${INOTIFY_LIBRARY}"
codesign --force --sign - "${INOTIFY_LIBRARY}"

WINEMAC_TARGET="${FRAMEWORKS_DIR}/wine/lib/wine/x86_64-unix/winemac.so"
WIN32U_TARGET="${FRAMEWORKS_DIR}/wine/lib/wine/x86_64-unix/win32u.so"
COMBASE_TARGET="${FRAMEWORKS_DIR}/wine/lib/wine/x86_64-windows/combase.dll"
COMCTL32_V6_TARGET="${FRAMEWORKS_DIR}/wine/lib/wine/x86_64-windows/comctl32_v6.dll"
USER32_TARGET="${FRAMEWORKS_DIR}/wine/lib/wine/x86_64-windows/user32.dll"
MSXML3_TARGET="${FRAMEWORKS_DIR}/wine/lib/wine/x86_64-windows/msxml3.dll"
WBEMPROX_TARGET="${FRAMEWORKS_DIR}/wine/lib/wine/x86_64-windows/wbemprox.dll"
NTDLL_TARGET="${FRAMEWORKS_DIR}/wine/lib/wine/x86_64-unix/ntdll.so"
BRANDED_WINE_LOADER="${FRAMEWORKS_DIR}/wine/lib/wine/x86_64-unix/MacSW"
WINE_LOADER_COMPAT="${FRAMEWORKS_DIR}/wine/lib/wine/x86_64-unix/wine"
cp "${WINEMAC_PATCH}" "${WINEMAC_TARGET}"
cp "${WIN32U_PATCH}" "${WIN32U_TARGET}"
cp "${NTDLL_PATCH}" "${NTDLL_TARGET}"
cp "${COMBASE_PATCH}" "${COMBASE_TARGET}"
cp "${COMCTL32_V6_PATCH}" "${COMCTL32_V6_TARGET}"
cp "${USER32_PATCH}" "${USER32_TARGET}"
cp "${MSXML3_PATCH}" "${MSXML3_TARGET}"
cp "${WBEMPROX_PATCH}" "${WBEMPROX_TARGET}"
for ARCH in x86_64-windows i386-windows; do
    for MODULE in shell32.dll explorer.exe comdlg32.dll wined3d.dll; do
        cp "${ARCH_PATCH_DIR}/${ARCH}/${MODULE}" "${FRAMEWORKS_DIR}/wine/lib/wine/${ARCH}/${MODULE}"
    done
done
cp "${WINE_LOADER_PATCH}" "${BRANDED_WINE_LOADER}"
ln -sf MacSW "${WINE_LOADER_COMPAT}"
codesign --force --sign - "${WINEMAC_TARGET}"
codesign --force --sign - "${WIN32U_TARGET}"
codesign --force --sign - "${NTDLL_TARGET}"
codesign --force --sign - "${BRANDED_WINE_LOADER}"
cp "${MONO_PATCH}" "${FRAMEWORKS_DIR}/wine/share/wine/mono/${WINE_MONO_DIRECTORY}/bin/libmono-2.0-x86.dll"
MONO_CCW_TARGET="${FRAMEWORKS_DIR}/wine/share/wine/mono/${WINE_MONO_DIRECTORY}/bin/libmono-2.0-x86_64.dll"
MONO_BTLS_TARGET="${FRAMEWORKS_DIR}/wine/share/wine/mono/${WINE_MONO_DIRECTORY}/lib/x86_64/libmono-btls-shared.dll"
require_file "${MONO_BTLS_TARGET}"
cp "${MONO_CCW_DLL}" "${MONO_CCW_TARGET}"
cp "${MONO_MSCORLIB}" "${FRAMEWORKS_DIR}/wine/share/wine/mono/${WINE_MONO_DIRECTORY}/lib/mono/4.5/mscorlib.dll"
cp "${MONO_REGASM_X86}" "${FRAMEWORKS_DIR}/wine/lib/wine/i386-windows/regasm.exe"
cp "${MONO_REGASM_X64}" "${FRAMEWORKS_DIR}/wine/lib/wine/x86_64-windows/regasm.exe"

BUILD_MANIFEST="${RESOURCES_DIR}/BuildManifest.plist"
plutil -create xml1 "${BUILD_MANIFEST}"
WINEMAC_BRANDING_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0001-winemac-macsw-branding.patch" | awk '{print $1}')"
WINEMAC_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0002-winemac-metal-layer-clipping.patch" | awk '{print $1}')"
WIN32U_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0003-win32u-no-capture-resend.patch" | awk '{print $1}')"
WINEMAC_OPENGL_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0004-winemac-preserve-front-buffer-flush.patch" | awk '{print $1}')"
WIN32U_TOPMOST_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0005-win32u-ignore-child-topmost.patch" | awk '{print $1}')"
WINEMAC_SPACE_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0006-winemac-preserve-solidworks-view-space.patch" | awk '{print $1}')"
COMBASE_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0007-combase-wait-solidworks-registration.patch" | awk '{print $1}')"
WINEMAC_BITMAP_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0008-winemac-bitmap-framebuffer.patch" | awk '{print $1}')"
WINEMAC_SOFTWARE_RENDERER_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0009-winemac-software-renderer-fallback.patch" | awk '{print $1}')"
TREEVIEW_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0010-comctl32-treeview-image-spacing.patch" | awk '{print $1}')"
FONTLINK_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0012-win32u-preserve-custom-font-links.patch" | awk '{print $1}')"
SCREEN_READBACK_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0013-winemac-screen-readback.patch" | awk '{print $1}')"
MSXML_SCHEMA_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0014-msxml-schema-cache-namespace.patch" | awk '{print $1}')"
WBEMPROX_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0031-wbemprox-sw-empty-mac-address.patch" | awk '{print $1}')"
WBEMPROX_IP_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0032-wbemprox-report-ip-enabled.patch" | awk '{print $1}')"
PE_MAPPING_PATCH_SHA256="$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0015-ntdll-probe-executable-file-mappings.patch" | awk '{print $1}')"
WINEMAC_MODULE_SHA256="$(shasum -a 256 "${WINEMAC_TARGET}" | awk '{print $1}')"
WIN32U_MODULE_SHA256="$(shasum -a 256 "${WIN32U_TARGET}" | awk '{print $1}')"
COMBASE_MODULE_SHA256="$(shasum -a 256 "${COMBASE_TARGET}" | awk '{print $1}')"
COMCTL32_V6_MODULE_SHA256="$(shasum -a 256 "${COMCTL32_V6_TARGET}" | awk '{print $1}')"
USER32_MODULE_SHA256="$(shasum -a 256 "${USER32_TARGET}" | awk '{print $1}')"
MSXML3_MODULE_SHA256="$(shasum -a 256 "${MSXML3_TARGET}" | awk '{print $1}')"
WBEMPROX_MODULE_SHA256="$(shasum -a 256 "${WBEMPROX_TARGET}" | awk '{print $1}')"
NTDLL_MODULE_SHA256="$(shasum -a 256 "${NTDLL_TARGET}" | awk '{print $1}')"
WINE_LOADER_SHA256="$(shasum -a 256 "${BRANDED_WINE_LOADER}" | awk '{print $1}')"
/usr/libexec/PlistBuddy -c "Add :AppVersion string ${APP_VERSION}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :AppBuild string ${APP_BUILD}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineNativeFileManagerPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0016-shell-native-file-manager.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineNativeFilePanelPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0017-comdlg32-native-file-panels.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMenuBuilderPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0018-shell32-disable-host-menu-builder.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineWriteBuffersPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0019-ntdll-serialize-process-write-buffer-flush.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineDisplayTopologyPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0021-winemac-refresh-display-topology.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineCocoaStartupPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0022-winemac-own-cocoa-startup-state.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMacOpenGLTeardownPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0023-winemac-serialize-cocoa-opengl-teardown.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMacOpenGLViewPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0024-winemac-preserve-software-context-view.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMacOpenGLRetirePatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0025-winemac-retire-software-drawable.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMacChildVisibilityPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0026-winemac-hide-occluded-child-drawables.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WinePropertySheetPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0030-comctl32-paint-sw-lazy-property-pages.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineSheetNavigationPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0029-user32-scale-sw-sheet-navigation.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineDocumentCaptionPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0028-win32u-align-sw-document-caption-buttons.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineStatusPanePatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0027-comctl32-respect-borderless-status-panes.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
for SPEC in 'x86_64-windows WineComdlg32X64ModuleSHA256' 'i386-windows WineComdlg32X86ModuleSHA256'; do
    read -r ARCH KEY <<< "$SPEC"
    /usr/libexec/PlistBuddy -c "Add :${KEY} string $(shasum -a 256 "${FRAMEWORKS_DIR}/wine/lib/wine/${ARCH}/comdlg32.dll" | awk '{print $1}')" "${BUILD_MANIFEST}"
done
for SPEC in 'x86_64-windows shell32.dll WineShell32X64ModuleSHA256' \
            'i386-windows shell32.dll WineShell32X86ModuleSHA256' \
            'x86_64-windows explorer.exe WineExplorerX64ModuleSHA256' \
            'i386-windows explorer.exe WineExplorerX86ModuleSHA256' \
            'x86_64-windows wined3d.dll WineD3DX64ModuleSHA256' \
            'i386-windows wined3d.dll WineD3DX86ModuleSHA256'; do
    read -r ARCH MODULE KEY <<< "${SPEC}"
    /usr/libexec/PlistBuddy -c "Add :${KEY} string $(shasum -a 256 "${FRAMEWORKS_DIR}/wine/lib/wine/${ARCH}/${MODULE}" | awk '{print $1}')" "${BUILD_MANIFEST}"
done
/usr/libexec/PlistBuddy -c "Add :WineD3DInitialDrawableClearPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0033-wined3d-clear-defined-drawable.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineVersion string ${WINE_VERSION}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineRuntimeSHA256 string ${WINE_RUNTIME_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineSourceSHA256 string ${WINE_SOURCE_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMacBrandingPatchSHA256 string ${WINEMAC_BRANDING_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMacPatchSHA256 string ${WINEMAC_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineInputPatchSHA256 string ${WIN32U_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WinePrintWindowImplementation string upstream-surface-copy" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineFontLinkPatchSHA256 string ${FONTLINK_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineScreenReadbackPatchSHA256 string ${SCREEN_READBACK_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMSXMLSchemaPatchSHA256 string ${MSXML_SCHEMA_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineWbemproxPatchSHA256 string ${WBEMPROX_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineWbemproxIPPatchSHA256 string ${WBEMPROX_IP_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMSXMLSerializationPatchSHA256 string $(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0020-msxml-preserve-empty-element-namespace.patch" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WinePEMappingPatchSHA256 string ${PE_MAPPING_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMSXML3ModuleSHA256 string ${MSXML3_MODULE_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineWbemproxModuleSHA256 string ${WBEMPROX_MODULE_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMacOpenGLPatchSHA256 string ${WINEMAC_OPENGL_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineChildTopmostPatchSHA256 string ${WIN32U_TOPMOST_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMacSpacePatchSHA256 string ${WINEMAC_SPACE_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineCOMActivationPatchSHA256 string ${COMBASE_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMacBitmapPatchSHA256 string ${WINEMAC_BITMAP_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMacSoftwareRendererPatchSHA256 string ${WINEMAC_SOFTWARE_RENDERER_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineTreeViewPatchSHA256 string ${TREEVIEW_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineMacModuleSHA256 string ${WINEMAC_MODULE_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineInputModuleSHA256 string ${WIN32U_MODULE_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineCOMBaseModuleSHA256 string ${COMBASE_MODULE_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineComctl32V6ModuleSHA256 string ${COMCTL32_V6_MODULE_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineUser32ModuleSHA256 string ${USER32_MODULE_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineNtdllModuleSHA256 string ${NTDLL_MODULE_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :WineLoaderSHA256 string ${WINE_LOADER_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :MonoVersion string ${WINE_MONO_VERSION}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :MonoPatchRelease string ${MONO_PATCH_RELEASE}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :MonoPatchSourceCommit string ${MONO_PATCH_SOURCE_COMMIT}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :MonoPatchSHA256 string ${MONO_PATCH_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :MonoMscorlibSHA256 string ${MONO_MSCORLIB_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :MonoRegAsmX86SHA256 string ${MONO_REGASM_X86_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :MonoRegAsmX64SHA256 string ${MONO_REGASM_X64_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :MonoSourceCommit string ${MONO_SOURCE_COMMIT}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :MonoSourceSHA256 string ${MONO_SOURCE_SHA256}" "${BUILD_MANIFEST}"
# Retain this identity key so existing local-overlay containers upgrade safely.
/usr/libexec/PlistBuddy -c "Add :MonoCCWModuleSHA256 string ${MONO_X64_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :MonoBTLSModuleSHA256 string $(shasum -a 256 "${MONO_BTLS_TARGET}" | awk '{print $1}')" "${BUILD_MANIFEST}"
MONO_LICENSES_DIR="${RESOURCES_DIR}/licenses/Mono"
mkdir -p "${MONO_LICENSES_DIR}"
for MONO_LICENSE_FILE in LICENSE COPYING.LIB PATENTS.TXT; do
    tar -xOf "${MONO_SOURCE_ARCHIVE}" "mono-${MONO_SOURCE_COMMIT}/${MONO_LICENSE_FILE}" > "${MONO_LICENSES_DIR}/${MONO_LICENSE_FILE}"
done
printf 'Mono engine source: %s\nSHA-256: %s\nShared build source: https://github.com/YJBeetle/wine-mono/tree/%s\nRelease: %s\nBTLS library remains from the pinned Wine runtime.\n' \
    "${MONO_SOURCE_URL}" "${MONO_SOURCE_SHA256}" "${MONO_PATCH_SOURCE_COMMIT}" "${MONO_PATCH_RELEASE}" > "${MONO_LICENSES_DIR}/SOURCE.txt"
/usr/libexec/PlistBuddy -c "Add :StdoleVersion string ${STDOLE_VERSION}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :StdolePackageSHA256 string ${STDOLE_PACKAGE_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :StdoleDLLSHA256 string ${STDOLE_DLL_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :MesaGLUDLLSHA256 string $(shasum -a 256 "${RESOURCES_DIR}/managed/glu32.dll" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :SevenZipVersion string ${SEVEN_Z_VERSION}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :SWCLIVersion string ${SWCLI_VERSION}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :SWCLISourceCommit string ${SWCLI_SOURCE_COMMIT}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :SWCLIWheelManifestSHA256 string $(shasum -a 256 "${SWCLI_WHEEL_MANIFEST}" | awk '{print $1}')" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :SWCLIPythonVersion string ${SWCLI_PYTHON_VERSION}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :SWCLIPythonArchiveSHA256 string ${SWCLI_PYTHON_ARCHIVE_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :SWCLIPyWin32Version string ${SWCLI_PYWIN32_VERSION}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :SWCLIPyWin32WheelSHA256 string ${SWCLI_PYWIN32_WHEEL_SHA256}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :SWCLINativePythonVersion string ${SWCLI_NATIVE_PYTHON_VERSION}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :SWCLINativePythonRelease string ${SWCLI_NATIVE_PYTHON_RELEASE}" "${BUILD_MANIFEST}"
/usr/libexec/PlistBuddy -c "Add :SWCLINativePythonArchiveSHA256 string ${SWCLI_NATIVE_PYTHON_ARCHIVE_SHA256}" "${BUILD_MANIFEST}"

if [[ "${MACSW_INCLUDE_WINE_FEX:-0}" == 1 ]]; then
    python3 -B "${WORKSPACE_ROOT}/scripts/wine_fex.py" stage \
        --app "${APP_DIR}" --dist "${WORKSPACE_ROOT}/dist" --work "${STAGING_ROOT}"
    if [[ "${MACSW_WINE_VARIANT:-standard}" == fex ]]; then
        python3 -B "${WORKSPACE_ROOT}/scripts/sign_app.py" stage-fex-only --app "${APP_DIR}"
    else
        python3 -B "${WORKSPACE_ROOT}/scripts/sign_app.py" inventory --app "${APP_DIR}" >/dev/null
    fi
fi

mkdir -p "$(dirname "${FINAL_APP_DIR}")"
if [ -d "${FINAL_APP_DIR}" ]; then
    rm -rf -- "${FINAL_APP_DIR}"
fi
mv "${APP_DIR}" "${FINAL_APP_DIR}"
echo "==> Packaged: ${FINAL_APP_DIR}"
