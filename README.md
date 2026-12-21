# MacSW

**English** | [简体中文](README.cn.md)

A standalone macOS app for installing, running, and maintaining SOLIDWORKS on
Apple Silicon Macs. MacSW bundles pinned Wine, compatibility fixes, and
[SWCLI](https://github.com/YJBeetle/SWCLI) in `MacSW.app`, with guided installation,
a menu bar launcher, and command-line automation. A built App does not require
the source checkout, Homebrew, a separately installed Python, or external launch scripts.

MacSW is an independent project. It is not affiliated with, endorsed by, or
supported by Dassault Systèmes or SOLIDWORKS. It does not provide SOLIDWORKS
installation media or licenses, or a product feature for modifying its official program files.

## Runtime and updates

Starting with 0.4.0, download one ZIP from [Releases](https://github.com/YJBeetle/MacSW/releases/latest). Choose `rosetta` for x86-64 Wine with Rosetta 2, or `fex` for experimental ARM64 Wine with FEX on Apple silicon running macOS 27 or later. To keep your current runtime, match the edition shown in Settings → Maintenance.
When updating from an older build, install the dual-runtime bridge, reopen MacSW and check again. The bridge selects the archive for the current bottle. To change editions manually, back up the bottle, quit SOLIDWORKS and follow the migration prompt.

New installations and repairs disable SOLIDWORKS Resource Monitor by default to avoid crash dialogs. You can enable it in Settings → Maintenance. Future repairs remember that choice.

## Requirements and verification scope

- An Apple Silicon Mac and Rosetta 2 for the bundled x86_64 Wine runtime.
- The App deployment target is macOS 13; see the [compatibility reports](docs/compatibility.md)
  for the systems and features actually tested.
- Your own official SOLIDWORKS installation media and applicable license configuration.
- Disk space for the App, installation bottle, and installation process. Back up bottle contents before reinstalling.

This is a development test package with ad-hoc signing, not Developer ID signing
or notarization. SOLIDWORKS 2025 SP5.0 installation, the main window, and some
interactions have been verified on real hardware; this does not establish support
for every component, add-in, or modeling workflow. Bundled SWCLI is pinned to a
development snapshot, not a claim that this version has been formally released.
Successful installation, startup, and complete automation tests are separate
results. See the [compatibility reports](docs/compatibility.md) and
[real-runtime CI documentation](docs/runtime-ci.md) for their respective evidence.

## Installation and use

**Back up before reinstalling: a clean installation clears MacSW's sole bottle, including models stored inside it.**

1. Download the App archive from the `MacSW-macOS-App` artifact of a
   [GitHub Actions build](https://github.com/YJBeetle/MacSW/actions/workflows/build-app.yml).
   Extract it and place `MacSW.app` in your applications directory.
   Alternatively, [build from source](#building-from-source).
2. Open the App. If SOLIDWORKS is not installed, the installation window appears.
3. Drag in or select official media: an ISO, `setup.exe`, or a directory containing the installer.
4. Confirm component serial numbers, UI language, and license server configuration,
   then start installation. Deployment is silent by default; settings allow using the official installer wizard instead.
5. Once installed, launch SOLIDWORKS from the MacSW menu bar icon.

Opening MacSW **does not launch SOLIDWORKS automatically** by default; enable that
option in settings if desired. Settings also provide Wine tools, license server
addresses, and installation, removal, start, and stop controls for managed FlexNet.
A managed server is copied into the bottle and no longer depends on the original
external directory. Before launching SOLIDWORKS, MacSW ensures the required local
managed service is running according to the current license configuration.

Chinese UI fallback uses macOS PingFang to supply missing glyphs; Apple fonts are
not bundled. Opening MacSW starts a background check of the installed bottle's
Tahoma font links, repairs missing links while preserving existing fallbacks,
and shares that preparation task with subsequent SOLIDWORKS launches.
See the [font documentation](docs/font-fallback.md).

For theme diagnostics, `make theme-probe` builds a read-only Win32 controls and MDI
gallery; see the [theme probe guide](docs/wine-theme-probe.md).

### Upgrade the bottle

If the menu shows **升级容器…**, save your work outside the bottle and quit SOLIDWORKS.
The menu opens Maintenance for confirmation. Upgrading stops processes in the
bottle and updates it in place without automatic backup or rollback. Launch
SOLIDWORKS once the upgrade finishes. The License pane reads the updated
configuration on its next visit. Choose **重新读取** to retry a failed read.

### Try FEX

Dual-runtime builds default to Rosetta. On Apple silicon with macOS 27 or later
and an APFS bottle, choose **设置 → 维护 → SOLIDWORKS 运行时 → FEX（实验性）**.
On a blank bottle, the setup wizard can also select FEX before choosing the
installation media. Reinstallation uses the current bottle runtime. After replacing
one single-runtime build with the other, confirm migration in Maintenance.
Older bottles without a valid baseline must record one in the original build first.

For separate build artifacts, `make archive` builds the standard Rosetta-only
package by default. `make fex-archive` stages a FEX-only package for Apple silicon
and macOS 27 or later. The FEX-only archive requires Developer ID signing with
the separate FEX loader profile and notarization before use. It has no Sparkle
feed until a dedicated release channel is available.

FEX setup caches the VC++ redistributable (about 24 MiB) for offline migration.
If ARM64 libraries need replacement, only the pinned 2025 SP5.0 installer is
supported. For older bottles without this cache, repair with the original media
in the updated FEX build first, leaving clean installation off.

Back up important files outside the bottle, quit SOLIDWORKS, and stop SWCLI
and other bottle processes. Allow space for temporary changes. MacSW tests
the selected runtime on an APFS clone before swapping it into place.
Use Maintenance to recover an interrupted switch. Switching back to Rosetta
migrates current data and preserves edits made while using FEX.

### Open files from Finder

MacSW registers as an alternative editor for `.sldprt` parts, `.sldasm` assemblies,
and `.slddrw` drawings. Use Finder's **Open With → MacSW**. To make it the default,
choose MacSW under **Get Info → Open with → Change All**; the App never sets the
system default itself.

Requests are queued in order. MacSW starts SW if needed, reuses the instance in
its bottle, and only activates an already-open document—never reloads, saves, or
closes it. Paths with spaces/Unicode use the bottle's actual drive mappings.
Missing installations show setup; installation/maintenance blocks opening with
a retry message. After a timeout or failure, inspect SW's dialogs and document
state before trying again.

## SWCLI quick start

In **Settings → Automation → Terminal command**, choose **Install to PATH**
to make `swcli` available in your terminal via `/usr/local/bin/swcli`.
This links to the current App; updates at the same location update the command too.
The same section can uninstall the link without removing the App or bottle.
Before moving the App, uninstall the command and reinstall it from the new location.
An existing command from another location is left untouched. Your shell must include
`/usr/local/bin` in `PATH`; the full App path below remains available.

The bundled `swcli` provides document and part automation. **Start the daemon
before document operations**: `document` and `part` commands do not implicitly launch SOLIDWORKS.

After an App upgrade, MacSW checks the managed Windows backend in the existing
bottle at App startup and before Windows-side CLI commands. Its source commit
and payload are verified; a matching runtime is not rewritten. An outdated or
damaged runtime is staged and verified before replacement, with the previous
copy retained. If a Python backend is running, stop it with `swcli daemon stop`
and retry; `daemon stop/status` remain available without upgrading first.
This updates only `C:\\MacSW\\Python311`, not SOLIDWORKS or the Wine bottle schema.

In **Settings → Automation → AI connection**, choose **Copy AI connection info** (复制 AI 接入信息). Share the text with an agent that can
read local files and run terminal commands. It contains the current App, CLI,
complete skill, guide, bottle and endpoint paths/configuration. The agent handles
skill installation using its own mechanism and your authorization; MacSW does
not change agent settings. Copying runs no discovery commands, starts no Wine or
SOLIDWORKS, creates no bottle, and does not establish daemon readiness.

The development SWCLI integration also supports MCP stdio through the App's
`Contents/MacOS/swcli mcp serve`. The App wrapper forwards arguments unchanged and supplies `SWCLI_DAEMON_UTILS`;
MCP initialization/status never starts Wine or SW. Explicit MCP lifecycle tools
can start/reuse or stop the daemon, with the same document and ownership guards
as the CLI. Startup may take several minutes. Native macOS Python bundles the
checksum-locked MCP SDK; Wine Python stays dedicated to swclid/COM. See the
packaged `macsw/references/mcp.md` guide. These source changes do not update an
already installed App until a new App is built and installed.


These examples assume `/Applications/MacSW.app`; change the first line for another location.

```bash
SWCLI="/Applications/MacSW.app/Contents/MacOS/swcli"

# SOLIDWORKS is not running: create a visible instance; omit --visible for hidden mode
"$SWCLI" daemon start --visible --json

# The start command waits for host readiness before document operations
"$SWCLI" document list --json
```

If SOLIDWORKS was already launched by MacSW, use this start command instead to
attach to its existing window without creating a second instance:

```bash
"$SWCLI" daemon start --attach-existing --json
```

To do this on each interactive SOLIDWORKS launch from MacSW, enable
**设置 → 自动化 → 启动 SOLIDWORKS 时自动连接 SWCLI** (off by default).
MacSW waits for COM registration and any Finder open request, then attaches
without creating a hidden instance. A healthy daemon is left running.
If the previous session disconnected, use **恢复服务** in Automation.
Turning the option off leaves an already connected daemon running.

Without a daemon, document and part commands return `DaemonUnavailable` and
startup guidance. Local paths are translated using the bottle's actual drive
mappings; Z: is not assumed, and an unmapped path fails explicitly. Access models
inside `drive_c` through their corresponding C: paths, not Z: aliases.
See the [SWCLI documentation](Dependencies/SWCLI/README.md) for commands and the protocol.

## Data and troubleshooting

MacSW uses one fixed bottle, with no bottle-switching feature:

```text
~/Library/Application Support/MacSW/bottle
~/Library/Application Support/MacSW/logs
```

**A clean installation clears the sole bottle.** Back up models and other files you need to retain first.

For installation failures, start with `install_msi_errors.log`, `install_msi.log`,
and `prerequisites.log`; for launch issues, inspect `sw_launch.log`. Login Manager,
language installation, and the Wine installer also have separate logs.
When reporting an issue, include the MacSW build, macOS/chip, SOLIDWORKS version,
whether the bottle was fresh, and reproduction steps.

**Do not publish full logs or bottles without review.** Detailed MSI logs may
contain plaintext serial numbers. Remove serial numbers, license files,
credentials, user names, and private paths before sharing. Keep the log directory private.

## Building from source

Development builds require a macOS toolchain/SDK supporting Swift 5.10,
Xcode Command Line Tools, and Homebrew. Check out the source and submodules, then run:

```bash
git clone --recurse-submodules https://github.com/YJBeetle/MacSW.git
cd MacSW
brew install bison mingw-w64
make app
```

The output is `build/app/MacSW.app`. The first build downloads and verifies pinned
dependencies; later builds reuse the `dist/` cache. See the
[development guide](docs/development.md) for tests, packaging, installer internals,
and Wine fixes. Relevant master pushes run `make test` (Swift, Python, host SWCLI and
launcher checks). Wine patch or build input changes also compile the Rosetta
modules and apply the FEX patch series to clean sources. Markdown-only changes
skip these checks. Use a manual build for App artifacts and FEX compilation.
Select `verify_solidworks=true` on master for real SOLIDWORKS checks. For full CAD
coverage choose `runtime_stage=full`, `runtime_profile=hidden-full` and
`diagnostic_test_set=all`; the default runtime profile is visible smoke.
The independent `runtime-test` job consumes this same run's verified App and
helpers without recompiling them. PRs do not execute these workflows.

A future `v<APP_VERSION>` tag pushed from a master-reachable commit automatically
runs both visible smoke and hidden release modeling checks on separate runners, then
signs/notarizes the same original App and publishes only after signed bootstrap
and original-asset checks pass. A secret-free tag policy runs first; tag runs
cannot select a diagnostic subset or skip runtime checks. See
[Direct Distribution](docs/direct-distribution.md#版本-tag-自动发布).

## Documentation

Some detailed implementation notes and reports are written in Chinese.

- [Development and builds](docs/development.md)
- [Compatibility and tested scope](docs/compatibility.md)
- [Real installation and runtime CI](docs/runtime-ci.md)
- [Chinese font fallback](docs/font-fallback.md)
- [TreeView icon spacing and clipping fix](docs/treeview-layout.md)
- [Bottom scrollbar and PrintWindow capture fix](docs/printwindow-capture.md)
- [Viewport layer clipping](docs/winemac-opengl-child-clipping.md)
- [OpenGL front-buffer and preselection fixes](docs/opengl-front-buffer.md)
- [Native modeling investigation and offscreen BMP rendering](docs/native-modeling-investigation.md)
- [Chinese IME and model-view shortcuts](docs/solidworks-space-ime.md)
- [SWCLI](Dependencies/SWCLI/README.md)

## License

Original MacSW code is licensed under the [Apache License 2.0](LICENSE). Wine and
[patches](patches/wine-crossover) directly modifying or derived from Wine remain
LGPL-2.1-or-later; third-party components retain their respective licenses.
Binary distributions include the corresponding licenses, notices, and exact Wine source information.

See [NOTICE](NOTICE) for project name, logo, other identifier ownership, and
third-party notices. Apache-2.0 does not grant branding rights to present a
modified or redistributed version as an official MacSW release.
