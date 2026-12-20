#!/usr/bin/env bash
set -euo pipefail

WORKSPACE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "${WORKSPACE_ROOT}/scripts/lib/config.sh"
OUTPUT_ROOT="${WORKSPACE_ROOT}/build/app"
if [[ "${MACSW_WINE_VARIANT:-standard}" == fex ]]; then
    OUTPUT_ROOT="${OUTPUT_ROOT}/fex"
fi
APP_DIR="${1:-${MACSW_APP_OUTPUT:-${OUTPUT_ROOT}/MacSW.app}}"
CONTENTS_DIR="${APP_DIR}/Contents"
verify_mcp() {
    "${CONTENTS_DIR}/Resources/SWCLI/runtime/PythonNative/bin/python3" -I -B \
        "${WORKSPACE_ROOT}/scripts/ci/verify-packaged-mcp.py" "${CONTENTS_DIR}/MacOS/swcli"
}
if [[ "$(/usr/libexec/PlistBuddy -c 'Print :MacSWWineVariant' "${CONTENTS_DIR}/Info.plist" 2>/dev/null || true)" == fex ]]; then
    python3 -B "${WORKSPACE_ROOT}/scripts/sign_app.py" check-payload --app "${APP_DIR}"
    verify_mcp
    echo "==> Verified standalone FEX payload: ${APP_DIR}"
    exit 0
fi
INFO_PLIST="${CONTENTS_DIR}/Info.plist"
RUNTIME_DIR="${CONTENTS_DIR}/Frameworks/wine"
RUNTIME_RESOURCE_DIR="${CONTENTS_DIR}/Resources/Wine"
MONO_DLL="${RUNTIME_DIR}/share/wine/mono/${WINE_MONO_DIRECTORY}/bin/libmono-2.0-x86.dll"
MONO_MSCORLIB="${RUNTIME_DIR}/share/wine/mono/${WINE_MONO_DIRECTORY}/lib/mono/4.5/mscorlib.dll"
MONO_REGASM_X86="${RUNTIME_DIR}/lib/wine/i386-windows/regasm.exe"
MONO_REGASM_X64="${RUNTIME_DIR}/lib/wine/x86_64-windows/regasm.exe"
MONO_CCW_DLL="${RUNTIME_DIR}/share/wine/mono/${WINE_MONO_DIRECTORY}/bin/libmono-2.0-x86_64.dll"
MONO_BTLS_DLL="${RUNTIME_DIR}/share/wine/mono/${WINE_MONO_DIRECTORY}/lib/x86_64/libmono-btls-shared.dll"
WINEMAC_DRIVER="${RUNTIME_DIR}/lib/wine/x86_64-unix/winemac.so"
WIN32U_DRIVER="${RUNTIME_DIR}/lib/wine/x86_64-unix/win32u.so"
COMBASE_MODULE="${RUNTIME_DIR}/lib/wine/x86_64-windows/combase.dll"
COMCTL32_V6_MODULE="${RUNTIME_DIR}/lib/wine/x86_64-windows/comctl32_v6.dll"
USER32_MODULE="${RUNTIME_DIR}/lib/wine/x86_64-windows/user32.dll"
MSXML3_MODULE="${RUNTIME_DIR}/lib/wine/x86_64-windows/msxml3.dll"
WBEMPROX_MODULE="${RUNTIME_DIR}/lib/wine/x86_64-windows/wbemprox.dll"
NTDLL_UNIX="${RUNTIME_DIR}/lib/wine/x86_64-unix/ntdll.so"
BRANDED_WINE_LOADER="${RUNTIME_DIR}/lib/wine/x86_64-unix/MacSW"
WINE_LOADER_COMPAT="${RUNTIME_DIR}/lib/wine/x86_64-unix/wine"
STDOLE_DLL="${CONTENTS_DIR}/Resources/managed/stdole.dll"
BUILD_MANIFEST="${CONTENTS_DIR}/Resources/BuildManifest.plist"
SWCLI_DIR="${CONTENTS_DIR}/Resources/SWCLI"
SWCLI_LAUNCHER="${CONTENTS_DIR}/MacOS/swcli"
SWCLI_LAUNCHER_RESOURCE="${CONTENTS_DIR}/Resources/SWCLI/bin/swcli"
SWCLI_PATH_HELPER="${SWCLI_DIR}/bin/swcli_path.exe"
SWCLI_NATIVE_PATH_HELPER="${SWCLI_DIR}/bin/swcli-path"
SWCLI_RUNTIME="${SWCLI_DIR}/runtime/Python311"
SWCLI_NATIVE_RUNTIME="${SWCLI_DIR}/runtime/PythonNative"
WINE_LICENSES_DIR="${CONTENTS_DIR}/Resources/licenses/Wine"
MACSW_LICENSES_DIR="${CONTENTS_DIR}/Resources/licenses/MacSW"

test -d "${APP_DIR}"
if [[ "${MACSW_INCLUDE_WINE_FEX:-0}" == 1 ]]; then
    test -d "${CONTENTS_DIR}/Resources/WineFEX"
fi
python3 -B "${WORKSPACE_ROOT}/scripts/wine_fex.py" verify --app "${APP_DIR}"
plutil -lint "${INFO_PLIST}" >/dev/null
test "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "${INFO_PLIST}")" = "${APP_VERSION}"
test "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "${INFO_PLIST}")" = "${APP_BUILD}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MacSWWineVersion' "${INFO_PLIST}")" = "${WINE_VERSION}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MacSWMonoVersion' "${INFO_PLIST}")" = "${WINE_MONO_VERSION}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MacSWMonoMscorlibSHA256' "${INFO_PLIST}")" = "${MONO_MSCORLIB_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MacSWMonoRegAsmX86SHA256' "${INFO_PLIST}")" = "${MONO_REGASM_X86_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MacSWMonoRegAsmX64SHA256' "${INFO_PLIST}")" = "${MONO_REGASM_X64_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MacSWStdoleVersion' "${INFO_PLIST}")" = "${STDOLE_VERSION}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MacSWStdoleSHA256' "${INFO_PLIST}")" = "${STDOLE_DLL_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :LSMinimumSystemVersion' "${INFO_PLIST}")" = "${MACOS_DEPLOYMENT_TARGET}"

test -x "${CONTENTS_DIR}/MacOS/MacSW"
test -f "${CONTENTS_DIR}/Frameworks/Sparkle.framework/Versions/B/Sparkle"
test -x "${CONTENTS_DIR}/Frameworks/Sparkle.framework/Versions/B/Autoupdate"
test "$(/usr/libexec/PlistBuddy -c 'Print :SUFeedURL' "${INFO_PLIST}")" = "https://github.com/YJBeetle/MacSW/releases/latest/download/appcast.xml"
otool -L "${CONTENTS_DIR}/MacOS/MacSW" | grep -q '@rpath/Sparkle.framework/'
test -x "${CONTENTS_DIR}/MacOS/7zz"
test -x "${SWCLI_LAUNCHER}"
test ! -e "${CONTENTS_DIR}/MacOS/sw-cli" && test ! -L "${CONTENTS_DIR}/MacOS/sw-cli"
test ! -e "${CONTENTS_DIR}/Resources/sw-cli" && test ! -L "${CONTENTS_DIR}/Resources/sw-cli"
test -x "${SWCLI_DIR}/bin/swcli-daemon-utils"
cmp "${WORKSPACE_ROOT}/scripts/swcli/swcli-daemon-utils" "${SWCLI_DIR}/bin/swcli-daemon-utils"
test -L "${SWCLI_LAUNCHER}"
test "$(readlink "${SWCLI_LAUNCHER}")" = "../Resources/SWCLI/bin/swcli"
test -f "${SWCLI_LAUNCHER_RESOURCE}"
test ! -L "${SWCLI_LAUNCHER_RESOURCE}"
cmp "${WORKSPACE_ROOT}/scripts/swcli/swcli" "${SWCLI_LAUNCHER_RESOURCE}"
test -L "${CONTENTS_DIR}/MacOS/7z"
test -f "${CONTENTS_DIR}/Resources/AppIcon.icns"
test -f "${BUILD_MANIFEST}"
test -f "${SWCLI_RUNTIME}/python.exe"
test -f "${SWCLI_RUNTIME}/pythonw.exe"
test -f "${SWCLI_RUNTIME}/Lib/site-packages/pywin32_system32/pythoncom311.dll"
test -f "${SWCLI_RUNTIME}/Lib/site-packages/win32com/client/__init__.py"
test -f "${SWCLI_RUNTIME}/Lib/site-packages/swcli/__main__.py"
test -f "${SWCLI_RUNTIME}/Lib/site-packages/swcli/schemas/v1/request.schema.json"
test -x "${SWCLI_NATIVE_RUNTIME}/bin/python3"
test -f "${SWCLI_NATIVE_RUNTIME}/lib/python3.11/site-packages/swcli/__main__.py"
test -f "${SWCLI_NATIVE_RUNTIME}/lib/python3.11/site-packages/swcli/schemas/v1/request.schema.json"
test -s "${SWCLI_NATIVE_RUNTIME}/lib/python3.11/site-packages/swcli/skills/swcli/SKILL.md"
test -s "${SWCLI_NATIVE_RUNTIME}/lib/python3.11/site-packages/swcli/skills/swcli/references/usage.md"
cmp "${WORKSPACE_ROOT}/Dependencies/SWCLI/src/swcli/skills/swcli/SKILL.md" \
    "${SWCLI_NATIVE_RUNTIME}/lib/python3.11/site-packages/swcli/skills/swcli/SKILL.md"
cmp "${WORKSPACE_ROOT}/Dependencies/SWCLI/src/swcli/skills/swcli/references/usage.md" \
    "${SWCLI_NATIVE_RUNTIME}/lib/python3.11/site-packages/swcli/skills/swcli/references/usage.md"
MACSW_SKILL="${SWCLI_DIR}/skills/macsw"
cmp "${WORKSPACE_ROOT}/resources/skills/macsw/SKILL.md" "${MACSW_SKILL}/SKILL.md"
cmp "${WORKSPACE_ROOT}/resources/skills/macsw/references/solidworks-api.md" \
    "${MACSW_SKILL}/references/solidworks-api.md"
cmp "${SWCLI_NATIVE_RUNTIME}/lib/python3.11/site-packages/swcli/skills/swcli/references/usage.md" \
    "${MACSW_SKILL}/references/usage.md"
cmp "${SWCLI_NATIVE_RUNTIME}/lib/python3.11/site-packages/swcli/skills/swcli/references/mcp.md" \
    "${MACSW_SKILL}/references/mcp.md"
test -f "${SWCLI_RUNTIME}/Lib/site-packages/jsonschema/__init__.py"
test -f "${SWCLI_RUNTIME}/Lib/site-packages/rpds/rpds.cp311-win_amd64.pyd"
test "$(shasum -a 256 "${SWCLI_DIR}/wheels.tsv" | awk '{print $1}')" = "$(shasum -a 256 "${SWCLI_WHEEL_MANIFEST}" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :SWCLIWheelManifestSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${SWCLI_WHEEL_MANIFEST}" | awk '{print $1}')"
PYTHONDONTWRITEBYTECODE=1 "${SWCLI_NATIVE_RUNTIME}/bin/python3" -B -c \
    'import attrs, jsonschema, referencing, rpds, typing_extensions, mcp.server.stdio; from swcli.mcp import tool_definitions; from swcli.operation_schemas import operation_schemas; [jsonschema.Draft202012Validator.check_schema(schema) for schema in operation_schemas().values()]'
# Exercise the optional native image dependency, including its compiled codec.
PYTHONDONTWRITEBYTECODE=1 "${SWCLI_NATIVE_RUNTIME}/bin/python3" -B - <<'PYIMAGE'
import io
from PIL import Image
from swcli.mcp_artifacts import png_preview
with Image.new("RGB", (2, 2), (24, 88, 160)) as source:
    bmp = io.BytesIO()
    source.save(bmp, format="BMP")
with Image.open(io.BytesIO(png_preview(bmp.getvalue()))) as preview:
    assert preview.format == "PNG" and preview.size == (2, 2)
    assert preview.getpixel((0, 0)) == (24, 88, 160)
PYIMAGE
grep -Fxq 'Lib\site-packages' "${SWCLI_RUNTIME}/python311._pth"
grep -Fxq 'import site' "${SWCLI_RUNTIME}/python311._pth"
test -f "${SWCLI_DIR}/licenses/SWCLI-LICENSE"
test -s "${SWCLI_DIR}/licenses/Python-LICENSE.txt"
test -s "${SWCLI_DIR}/licenses/Python-Native-LICENSE.txt"
test -s "${SWCLI_DIR}/licenses/pywin32-LICENSE.txt"
test -s "${MACSW_LICENSES_DIR}/Apache-2.0.txt"
test -s "${MACSW_LICENSES_DIR}/NOTICE"
grep -Fq "Apache License" "${MACSW_LICENSES_DIR}/Apache-2.0.txt"
grep -Fq "Copyright 2026 YJBeetle" "${MACSW_LICENSES_DIR}/NOTICE"
test -s "${WINE_LICENSES_DIR}/LGPL-2.1.txt"
test -s "${WINE_LICENSES_DIR}/SOURCE.txt"
grep -Fq "GNU LESSER GENERAL PUBLIC LICENSE" "${WINE_LICENSES_DIR}/LGPL-2.1.txt"
grep -Fq "${WINE_SOURCE_URL}" "${WINE_LICENSES_DIR}/SOURCE.txt"
grep -Fq "${WINE_SOURCE_SHA256}" "${WINE_LICENSES_DIR}/SOURCE.txt"
test -z "$(find "${SWCLI_RUNTIME}" -type d -name __pycache__ -print -quit)"
test -z "$(find "${SWCLI_RUNTIME}" -type f -name '*.pyc' -print -quit)"
test -f "${SWCLI_PATH_HELPER}"
test -x "${SWCLI_NATIVE_PATH_HELPER}"
cmp "${WORKSPACE_ROOT}/scripts/swcli/swcli_path.py" "${SWCLI_DIR}/bin/swcli_path.py"
cmp "${WORKSPACE_ROOT}/scripts/swcli/swcli_runtime.py" "${SWCLI_DIR}/bin/swcli_runtime.py"
cmp "${WORKSPACE_ROOT}/scripts/swcli/wine_runtime.py" "${SWCLI_DIR}/bin/wine_runtime.py"
cmp "${WORKSPACE_ROOT}/scripts/swcli/open_document.py" "${SWCLI_DIR}/bin/open_document.py"
"${SWCLI_NATIVE_RUNTIME}/bin/python3" -I -B "${SWCLI_DIR}/bin/swcli_runtime.py" \
    --contents "${CONTENTS_DIR}" --verify
"${SWCLI_NATIVE_RUNTIME}/bin/python3" -I -B -c \
    'import json, sys; m=json.load(open(sys.argv[1])); assert m["version"] == sys.argv[2] and m["source_commit"] == sys.argv[3]' \
    "${SWCLI_DIR}/runtime-manifest.json" "${SWCLI_VERSION}" "${SWCLI_SOURCE_COMMIT}"
(
    mapping_test="$(mktemp -d)"
    trap 'rm -rf -- "${mapping_test}"' EXIT
    mkdir -p "${mapping_test}/drive_c" "${mapping_test}/dosdevices"
    ln -s ../drive_c "${mapping_test}/dosdevices/c:"
    # Deliberately omit Z:; a configured C: must still translate correctly.
    test "$(WINEPREFIX="${mapping_test}" "${SWCLI_NATIVE_PATH_HELPER}" \
        "${mapping_test}/drive_c/models/example.SLDPRT")" = 'C:\models\example.SLDPRT'
)
test "$(shasum -a 256 "${STDOLE_DLL}" | awk '{print $1}')" = "${STDOLE_DLL_SHA256}"
MESA_GLU_DLL="${CONTENTS_DIR}/Resources/managed/glu32.dll"
MESA_GLU_SOURCE="${CONTENTS_DIR}/Resources/licenses/MesaGLU/glu-9.0.3.tar.xz"
test -f "${MESA_GLU_DLL}" && test ! -L "${MESA_GLU_DLL}"
test "$(shasum -a 256 "${MESA_GLU_DLL}" | awk '{print $1}')" = \
    "$(/usr/libexec/PlistBuddy -c 'Print :MesaGLUDLLSHA256' "${BUILD_MANIFEST}")"
test "$(shasum -a 256 "${MESA_GLU_SOURCE}" | awk '{print $1}')" = \
    bd43fe12f374b1192eb15fe20e45ff456b9bc26ab57f0eee919f96ca0f8a330f
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMacBrandingPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0001-winemac-macsw-branding.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMacPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0002-winemac-metal-layer-clipping.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineInputPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0003-win32u-no-capture-resend.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WinePrintWindowImplementation' "${BUILD_MANIFEST}")" = "upstream-surface-copy"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineFontLinkPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0012-win32u-preserve-custom-font-links.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineScreenReadbackPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0013-winemac-screen-readback.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMSXMLSchemaPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0014-msxml-schema-cache-namespace.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineWbemproxPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0031-wbemprox-sw-empty-mac-address.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineWbemproxIPPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0032-wbemprox-report-ip-enabled.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMSXMLSerializationPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0020-msxml-preserve-empty-element-namespace.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WinePEMappingPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0015-ntdll-probe-executable-file-mappings.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineWriteBuffersPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0019-ntdll-serialize-process-write-buffer-flush.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineDisplayTopologyPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0021-winemac-refresh-display-topology.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineCocoaStartupPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0022-winemac-own-cocoa-startup-state.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMacOpenGLTeardownPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0023-winemac-serialize-cocoa-opengl-teardown.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMacOpenGLViewPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0024-winemac-preserve-software-context-view.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMacOpenGLRetirePatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0025-winemac-retire-software-drawable.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMacChildVisibilityPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0026-winemac-hide-occluded-child-drawables.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WinePropertySheetPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0030-comctl32-paint-sw-lazy-property-pages.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineSheetNavigationPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0029-user32-scale-sw-sheet-navigation.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineDocumentCaptionPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0028-win32u-align-sw-document-caption-buttons.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineStatusPanePatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0027-comctl32-respect-borderless-status-panes.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineNativeFileManagerPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0016-shell-native-file-manager.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineNativeFilePanelPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0017-comdlg32-native-file-panels.patch" | awk '{print $1}')"
test -x "${APP_DIR}/Contents/Helpers/MacSWFilePanel.app/Contents/MacOS/MacSWFilePanel"
codesign --verify --strict "${APP_DIR}/Contents/Helpers/MacSWFilePanel.app"
test -x "${CONTENTS_DIR}/PlugIns/MacSWQuickLook.appex/Contents/MacOS/MacSWQuickLook"
codesign --verify --strict "${CONTENTS_DIR}/PlugIns/MacSWQuickLook.appex"
test -x "${CONTENTS_DIR}/PlugIns/MacSWThumbnail.appex/Contents/MacOS/MacSWThumbnail"
codesign --verify --strict "${CONTENTS_DIR}/PlugIns/MacSWThumbnail.appex"
for SPEC in 'x86_64-windows shell32.dll WineShell32X64ModuleSHA256' \
            'x86_64-windows comdlg32.dll WineComdlg32X64ModuleSHA256' \
            'i386-windows comdlg32.dll WineComdlg32X86ModuleSHA256' \
            'i386-windows shell32.dll WineShell32X86ModuleSHA256' \
            'x86_64-windows explorer.exe WineExplorerX64ModuleSHA256' \
            'i386-windows explorer.exe WineExplorerX86ModuleSHA256' \
            'x86_64-windows wined3d.dll WineD3DX64ModuleSHA256' \
            'i386-windows wined3d.dll WineD3DX86ModuleSHA256'; do
    read -r ARCH MODULE KEY <<< "${SPEC}"
    test "$(/usr/libexec/PlistBuddy -c "Print :${KEY}" "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${RUNTIME_DIR}/lib/wine/${ARCH}/${MODULE}" | awk '{print $1}')"
    cmp "${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/${ARCH}/${MODULE}" "${RUNTIME_DIR}/lib/wine/${ARCH}/${MODULE}"
done
test "$(/usr/libexec/PlistBuddy -c 'Print :WineD3DInitialDrawableClearPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0033-wined3d-clear-defined-drawable.patch" | awk '{print $1}')"
file "${RUNTIME_DIR}/lib/wine/x86_64-windows/wined3d.dll" | grep -q 'PE32+ executable.*x86-64'
file "${RUNTIME_DIR}/lib/wine/i386-windows/wined3d.dll" | grep -q 'PE32 executable.*Intel 80386'
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMSXML3ModuleSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${MSXML3_MODULE}" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineWbemproxModuleSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WBEMPROX_MODULE}" | awk '{print $1}')"
cmp "${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/msxml3.dll" "${MSXML3_MODULE}"
cmp "${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/wbemprox.dll" "${WBEMPROX_MODULE}"
file "${MSXML3_MODULE}" | grep -q 'PE32+ executable.*x86-64'
file "${WBEMPROX_MODULE}" | grep -q 'PE32+ executable.*x86-64'
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMacOpenGLPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0004-winemac-preserve-front-buffer-flush.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineChildTopmostPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0005-win32u-ignore-child-topmost.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMacSpacePatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0006-winemac-preserve-solidworks-view-space.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineCOMActivationPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0007-combase-wait-solidworks-registration.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMacBitmapPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0008-winemac-bitmap-framebuffer.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMacSoftwareRendererPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0009-winemac-software-renderer-fallback.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineMacModuleSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WINEMAC_DRIVER}" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineInputModuleSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WIN32U_DRIVER}" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineCOMBaseModuleSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${COMBASE_MODULE}" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineTreeViewPatchSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${WORKSPACE_ROOT}/patches/wine-crossover/0010-comctl32-treeview-image-spacing.patch" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineComctl32V6ModuleSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${COMCTL32_V6_MODULE}" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineUser32ModuleSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${USER32_MODULE}" | awk '{print $1}')"
cmp "${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/comctl32_v6.dll" "${COMCTL32_V6_MODULE}"
cmp "${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/user32.dll" "${USER32_MODULE}"
file "${COMCTL32_V6_MODULE}" | grep -q 'PE32+ executable.*x86-64'
file "${USER32_MODULE}" | grep -q 'PE32+ executable.*x86-64'
cmp "${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/combase.dll" "${COMBASE_MODULE}"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineNtdllModuleSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${NTDLL_UNIX}" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :WineLoaderSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${BRANDED_WINE_LOADER}" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :MonoPatchRelease' "${BUILD_MANIFEST}")" = "${MONO_PATCH_RELEASE}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MonoPatchSourceCommit' "${BUILD_MANIFEST}")" = "${MONO_PATCH_SOURCE_COMMIT}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MonoPatchSHA256' "${BUILD_MANIFEST}")" = "${MONO_PATCH_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MonoMscorlibSHA256' "${BUILD_MANIFEST}")" = "${MONO_MSCORLIB_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MonoRegAsmX86SHA256' "${BUILD_MANIFEST}")" = "${MONO_REGASM_X86_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MonoRegAsmX64SHA256' "${BUILD_MANIFEST}")" = "${MONO_REGASM_X64_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MonoSourceCommit' "${BUILD_MANIFEST}")" = "${MONO_SOURCE_COMMIT}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MonoSourceSHA256' "${BUILD_MANIFEST}")" = "${MONO_SOURCE_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MonoCCWModuleSHA256' "${BUILD_MANIFEST}")" = "${MONO_X64_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :MonoCCWModuleSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${MONO_CCW_DLL}" | awk '{print $1}')"
test "$(/usr/libexec/PlistBuddy -c 'Print :MonoBTLSModuleSHA256' "${BUILD_MANIFEST}")" = "$(shasum -a 256 "${MONO_BTLS_DLL}" | awk '{print $1}')"
cmp "${WORKSPACE_ROOT}/dist/${MONO_PATCH_RELEASE}/libmono-2.0-x86_64.dll" "${MONO_CCW_DLL}"
grep -Fq "${MONO_SOURCE_SHA256}" "${CONTENTS_DIR}/Resources/licenses/Mono/SOURCE.txt"
grep -Fq "${MONO_PATCH_SOURCE_COMMIT}" "${CONTENTS_DIR}/Resources/licenses/Mono/SOURCE.txt"
for license_file in LICENSE COPYING.LIB PATENTS.TXT; do
    test -s "${CONTENTS_DIR}/Resources/licenses/Mono/${license_file}"
done
file "${MONO_CCW_DLL}" | grep -q 'PE32+ executable.*x86-64'
test "$(/usr/libexec/PlistBuddy -c 'Print :StdoleVersion' "${BUILD_MANIFEST}")" = "${STDOLE_VERSION}"
test "$(/usr/libexec/PlistBuddy -c 'Print :StdolePackageSHA256' "${BUILD_MANIFEST}")" = "${STDOLE_PACKAGE_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :StdoleDLLSHA256' "${BUILD_MANIFEST}")" = "${STDOLE_DLL_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :SWCLIVersion' "${BUILD_MANIFEST}")" = "${SWCLI_VERSION}"
test "$(/usr/libexec/PlistBuddy -c 'Print :SWCLISourceCommit' "${BUILD_MANIFEST}")" = "${SWCLI_SOURCE_COMMIT}"
test "$(/usr/libexec/PlistBuddy -c 'Print :SWCLIPythonVersion' "${BUILD_MANIFEST}")" = "${SWCLI_PYTHON_VERSION}"
test "$(/usr/libexec/PlistBuddy -c 'Print :SWCLIPythonArchiveSHA256' "${BUILD_MANIFEST}")" = "${SWCLI_PYTHON_ARCHIVE_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :SWCLIPyWin32Version' "${BUILD_MANIFEST}")" = "${SWCLI_PYWIN32_VERSION}"
test "$(/usr/libexec/PlistBuddy -c 'Print :SWCLIPyWin32WheelSHA256' "${BUILD_MANIFEST}")" = "${SWCLI_PYWIN32_WHEEL_SHA256}"
test "$(/usr/libexec/PlistBuddy -c 'Print :SWCLINativePythonVersion' "${BUILD_MANIFEST}")" = "${SWCLI_NATIVE_PYTHON_VERSION}"
test "$(/usr/libexec/PlistBuddy -c 'Print :SWCLINativePythonRelease' "${BUILD_MANIFEST}")" = "${SWCLI_NATIVE_PYTHON_RELEASE}"
test "$(/usr/libexec/PlistBuddy -c 'Print :SWCLINativePythonArchiveSHA256' "${BUILD_MANIFEST}")" = "${SWCLI_NATIVE_PYTHON_ARCHIVE_SHA256}"
test -L "${RUNTIME_DIR}"
test "$(readlink "${RUNTIME_DIR}")" = "../Resources/Wine"
test -d "${RUNTIME_RESOURCE_DIR}"
test ! -L "${RUNTIME_RESOURCE_DIR}"
test -x "${RUNTIME_DIR}/bin/wineloader"
test "$(otool -arch x86_64 -D "${RUNTIME_DIR}/lib/libinotify.0.dylib" | tail -n 1)" = "libinotify.0.dylib"
test -x "${RUNTIME_DIR}/bin/wineserver"
test -f "${CONTENTS_DIR}/Resources/SWCLI/bin/swcli_update.py"
test -x "${BRANDED_WINE_LOADER}"
test -L "${WINE_LOADER_COMPAT}"
test "$(readlink "${WINE_LOADER_COMPAT}")" = "MacSW"
test "$(shasum -a 256 "${MONO_DLL}" | awk '{print $1}')" = "${MONO_PATCH_SHA256}"
test "$(shasum -a 256 "${MONO_MSCORLIB}" | awk '{print $1}')" = "${MONO_MSCORLIB_SHA256}"
test "$(shasum -a 256 "${MONO_REGASM_X86}" | awk '{print $1}')" = "${MONO_REGASM_X86_SHA256}"
test "$(shasum -a 256 "${MONO_REGASM_X64}" | awk '{print $1}')" = "${MONO_REGASM_X64_SHA256}"
file "${MONO_REGASM_X86}" | grep -q 'PE32 executable.*Intel 80386 Mono/.Net assembly'
file "${MONO_REGASM_X64}" | grep -q 'PE32+ executable.*x86-64 Mono/.Net assembly'
file "${SWCLI_PATH_HELPER}" | grep -q 'PE32+ executable.*x86-64'
file "${SWCLI_RUNTIME}/python.exe" | grep -q 'PE32+ executable.*x86-64'
file "${SWCLI_RUNTIME}/pythonw.exe" | grep -Fq 'PE32+ executable (GUI) x86-64'
file "${COMBASE_MODULE}" | grep -q 'PE32+ executable.*x86-64'
file "${SWCLI_NATIVE_RUNTIME}/bin/python3" | grep -q 'Mach-O 64-bit executable arm64'
file "${WINEMAC_DRIVER}" | grep -q 'Mach-O 64-bit dynamically linked shared library x86_64'
file "${WIN32U_DRIVER}" | grep -q 'Mach-O 64-bit dynamically linked shared library x86_64'
file "${NTDLL_UNIX}" | grep -q 'Mach-O 64-bit dynamically linked shared library x86_64'
file "${BRANDED_WINE_LOADER}" | grep -q 'Mach-O 64-bit executable x86_64'
otool -l "${BRANDED_WINE_LOADER}" | grep -A2 '__info_plist' | grep -q '__TEXT'
strings "${BRANDED_WINE_LOADER}" | grep -q '<string>com.macsw.winehost</string>'
test "$(strings "${BRANDED_WINE_LOADER}" | grep -c '<string>MacSW</string>')" -ge 3
otool -l "${WIN32U_DRIVER}" | grep -A2 LC_RPATH | grep -q '@loader_path/../../'
codesign --verify --verbose=2 "${WINEMAC_DRIVER}"
codesign --verify --verbose=2 "${WIN32U_DRIVER}"
codesign --verify --verbose=2 "${NTDLL_UNIX}"
codesign --verify --verbose=2 "${BRANDED_WINE_LOADER}"

ACTUAL_WINE_VERSION="$("${BRANDED_WINE_LOADER}" --version)"
test "${ACTUAL_WINE_VERSION}" = "wine-${WINE_VERSION}" || {
    echo "Packaged Wine version mismatch: ${ACTUAL_WINE_VERSION}" >&2
    exit 1
}

"${SWCLI_LAUNCHER}" --help >/dev/null
verify_mcp
test "$("${SWCLI_LAUNCHER}" version --json | /usr/bin/python3 -c 'import json,sys; print(json.load(sys.stdin)["client_version"])')" = "${SWCLI_VERSION}"

echo "==> Verified ${APP_DIR}: MacSW ${APP_VERSION} (${APP_BUILD}), Wine ${WINE_VERSION}, Mono ${WINE_MONO_VERSION}, SWCLI ${SWCLI_VERSION}"
