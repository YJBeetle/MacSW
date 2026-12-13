# Wine 11.23 ARM64 本机实验

实验 App 使用 Wine 11.23、FEX 和官方 Wine Mono 11.3.0。验证目标是现有 x64 SOLIDWORKS 能否在 macOS 原生 ARM64 Wine 中启动。实验包基于预编译的 ARM64 Wine/FEX，并从同版本 Wine 源码重建带 MacSW 补丁的 winemac、win32u 和 ARM64／x86 的 msxml3、user32、comctl32_v6、wbemprox。本页介绍独立实验包。0.3.0 的[双运行时构建](release-build.md)另有入口，使用同一容器切换，日常用户无需创建实验目录。

[Developer ID 签名分发、实验启动和装配工程图验收](distribution.md)

[与正式版 0.2.7 的性能和稳定性对照](benchmark-0.2.7.md)涵盖 192 DPI、中文属性、建模导出和空闲内存采样。

## 准备

- 把 [wine-darwin-nix 的原始 Wine + FEX 构建](https://github.com/fractuscontext/wine-darwin-nix/releases/tag/wine-11.23) 的 `wine-11.23.zip` 和 [Wine Mono 11.3.0](https://github.com/wine-mono/wine-mono/releases/tag/wine-mono-11.3.0) 的 `wine-mono-11.3.0-arm64.tar.xz`、`wine-mono-11.3.0-arm64.msi` 放到实验目录的 `downloads/`。Wine 和 FEX 的构建源码固定在 `fa1a946a7289ab26e5c5b05f7f36f80c474c2537`。脚本检查三份文件的 SHA‑256。另将主线 `make fetch-wine-source` 下载的 `wine-11.23.tar.xz` 放到 `downloads/`，构建会按 `config/versions.env` 校验源码。
- 用 `mktemp -d /private/tmp/macsw-wine-11.23-arm64.XXXXXX` 创建实验目录。用 `python3 lab.py clone "$lab" --source-bottle "$bottle"` 克隆指定容器，再用 `python3 lab.py stage "$lab"` 构建实验 App。需要 Xcode 工具链、Homebrew 的 Bison、FreeType 和 x86‑64 MinGW GCC，以及加入 `PATH` 的 macOS llvm-mingw UCRT 工具链（aarch64、arm64ec、i686）。编译日志在 `evidence/build-runtime.log`。
- 克隆后检查三个注册表文件的一致性和独立身份。克隆里指向外部目录的链接重新映射到实验目录。实验运行另设 HOME、Wine 前缀和 wineserver，并用进程沙箱保护正式 App 和默认正式容器。

## 签名与运行

用 App ID `com.yjbeetle.macsw.winearm64lab.loader` 的 macOS 开发描述文件签名。该文件必须授权 Cross-architecture Compatibility Framework 并覆盖本机。用 `python3 lab.py sign-loader "$lab" --profile "$profile"` 签名。当本机有多个证书都与描述文件匹配时，用 `--identity` 指定 Xcode 为实验描述文件选择的证书 SHA‑1。

在宿主终端调用实验 App 的 `Contents/Resources/run version` 和 `run probe`，分别核对 Wine 版本、x64 探针结果和 FEX 加载。探针通过后，先确认克隆已退出，再用 `python3 lab.py prepare-clone "$lab"` 只在克隆注册表中设置 AMD64 与 x86 的 FEX 加载器并拷贝相应 DLL。执行 `run upgrade` 更新克隆的 Wine 内置组件和 Mono。运行 `run solidworks` 或打开实验 App 启动克隆中的 SOLIDWORKS。若要复测打开和重开，把独立样件副本存为 `data/shares/Wine1123Probe.SLDPRT`，等主窗口出现后执行 `run cad-probe`。以 `evidence/` 中的日志为准。用 `run stop` 或只针对实验前缀的 wineserver 停止克隆进程。

## 与主线对齐显示设置

v0.2.7 的 Wine 补丁 0027 至 0030 涉及主题状态栏、文档标题按钮、工作表导航和属性页。更新实验 App 后应先在停用的克隆中执行 `run upgrade`，再核对 `system32` 的 user32、msxml3 和 WinSxS 中 ARM64 的 comctl32 与实验包的对应模块一致。WinSxS 中的文件名为 `comctl32.dll`，包内对应 `comctl32_v6.dll`。检查运行中 SOLIDWORKS 的实际加载路径，避免只检查构建目录。

对比高清显示时，从同一份正式容器继承 `RetinaMode=Y`、`LogPixels=192` 和 `ThemeActive=1`。实验入口不经过 MacSW 设置页。开始计时前检查窗口 DPI、视口大小和实际 OpenGL 渲染器，记录 SWCLI 版本与样件哈希。

## 本机结果

2026 年 12 月 11 日在 macOS 27.2.1 完成以下验证。

- 开发描述文件覆盖本机并授权跨架构权限。签名后的 loader 成功启动。空容器 x64 探针输出架构 AMD64 并正常退出，日志显示加载 `libarm64ecfex.dll`。
- 旧 x64 Wine 克隆经过 FEX 设置和 `wineboot -u` 后，`kernel32.dll` 与 `ntdll.dll` 都已换成 ARM64 构建，官方 ARM64 Mono 已安装进克隆。
- SOLIDWORKS 2025 SP5 的 x64 主程序加载 FEX，并打开启动画面。macOS 对该 PID 的采样显示 `Code Type: ARM64`。第一次启动在 Wine 内建 `concrt140.dll` 的 `Concurrency::GetProcessorCount` 未实现入口处中止，转储异常为 `0x80000100`。
- 复用正式 App 全套 VC++ 加载顺序时，实际加载了微软的 x64 `concrt140.dll`，但在初始化 Wine 混合架构的 `MSVCP140.dll` 时返回 `0xc0000005`。
- 仅让 SOLIDWORKS 加载微软的 `concrt140.dll` 后，确认显示标题为 `SOLIDWORKS Premium 2025 SP5.0` 的主窗口。随后为切换到 x86‑64 基线，停止了此实验克隆。这一轮验收到主窗口。

## x86‑64 Wine 11.23 对照

使用 [Gcenx 11.23 x86‑64 运行包](https://github.com/Gcenx/macOS_Wine_builds/releases/tag/11.23) 和另一份从正式 Wine 容器生成的克隆。x86‑64 启动由 Rosetta 翻译，已在 SOLIDWORKS PID 的 macOS 采样中核对。此对照使用正式 MacSW 的 x64 Mono 和 VC++ 加载顺序，并禁用菜单助手。

原始运行包先遇到共享 Mono 查找失败。将现有 MacSW 的 Mono 放进克隆的 `C:\windows\mono\mono-2.0` 后，原始运行包在没有稳定显示主窗口前退出，日志包含 OpenGL 上下文和窗口驱动错误。MacSW 的 22 个补丁中两处仅调整了补丁上下文，随后 `make winemac` 从 11.23 官方源码构建通过，60 项 Wine Python 测试通过。

补丁版实验克隆使用同一台 Mac 上已经运行的授权管理器。三处 SolidNetWork 客户端注册表值与主容器一致。为实验克隆安装了 WineHQ Gecko 2.47.4 的 x86 与 x86‑64 MSI，SHA‑256 与 11.23 源码一致。SOLIDWORKS 2025 SP5.0 最终显示主窗口。用 COM 以只读方式打开随安装提供的 Flange 样件副本，关闭、重开，前后均为一个实体，SOLIDWORKS 的两次打开警告均为 0，源文件 SHA‑256 未变化。

x86‑64 基线通过后，顺序重开 ARM64 + FEX 实验克隆，使用相同的 Flange 样件做同样的只读打开、关闭和重开。SOLIDWORKS 修订号为 33.5.0，打开和重开警告均为 0，实体数为 1，样件 SHA‑256 无变化。日志确认 x64 SOLIDWORKS 和 x64 客户端中加载了 FEX。ARM64 实验缺少 Gecko，内嵌 HTML 未启用。此轮没有测试建模、保存、装配、导出或发布签名。

## ARM64 + FEX 原生建模、保存和导出复测

2026 年 12 月 11 日，用 SOLIDWORKS 2025 SP5.0 在独立克隆中新建、拉伸并重建一个 100 × 50 × 20 mm 的长方体。保存 `FEX-Box.SLDPRT` 后关档，重新只读打开，仍为一个实体，三轴近似包围盒与建模目标一致。保存错误、重开错误和重开警告均为 0。从重开的零件输出 STEP 与 STL，宿主独立确认 STEP 为 `CONFIG_CONTROL_DESIGN` 且含实体 B-rep，STL 有 12 个三角面，三个坐标范围与长方体一致。实测结束时打开文档数为 0。macOS 对该 SOLIDWORKS 进程的采样为 ARM64，Wine 日志确认加载了 FEX。

复跑时用 `mktemp -d "$lab/data/shares/fex-cad.XXXXXX"` 建立输出目录，把 `test-model.py` 复制到该目录。实验实例进入主窗口后，运行 `run model-probe <目录名>`。脚本复用克隆内的 SWCLI 建模和导出实现。实验仅认证该简单零件的流程，装配、内嵌 Gecko 和正式打包尚未验收。
