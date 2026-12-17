# MacSW ARM64 Wine + FEX 发布构建

在 Apple 芯片上用能够访问 macOS 27 SDK 或更新版本的 Xcode 构建。Xcode 27.2 的 SDK 已核对。构建需安装 Homebrew Bison、FreeType 和正常 x86-64 Wine 构建所需的 MinGW。Homebrew 默认位置是 `/opt/homebrew`，用 `HOMEBREW_PREFIX` 指定其他位置。llvm-mingw UCRT 20260616 通过固定 SHA‑256 的上游资产提供，打包时在临时目录解包，编译器不会安装到系统。默认 x86-64 构建仍可使用原有环境。

```sh
brew install bison freetype mingw-w64
bash scripts/experiments/wine-arm64/fetch-release-inputs.sh
MACSW_INCLUDE_WINE_FEX=1 make archive
```

构建从仓库固定的 WineHQ 11.23 源包重编译两项 macOS 驱动及 ARM64 和 i386 的 msxml3、user32、comctl32_v6、wbemprox、wined3d。预编译底包来自 [wine-darwin-nix 11.23](https://github.com/fractuscontext/wine-darwin-nix/releases/tag/wine-11.23)，脚本检查原始 ZIP、ARM64 Wine Mono 压缩包和 MSI，以及工具链和 FEX 许可证的 SHA‑256。已通过 GitHub Releases API 独立核对二进制资产名和发布校验值。FEX 基底版本是 2611.1，构建方案还引用数项上游补丁。固定构建方案、Nix 锁文件、补丁、Wine Mono 来源与校验值写入 `Contents/Resources/licenses/WineFEX/SOURCE.txt`。

构建结果位于 `Contents/Resources/WineFEX`。其中包含 `bin/wine`、`bin/wineserver`、ARM64 原生运行库、FEX 的两个 Windows DLL、x64 探针和 ARM64 Wine Mono。打包和签名校验读取 `BuildManifest.plist` 的 FEX 来源和模块哈希。签名后更新受签名影响的 Mach-O 哈希再封印外层 App。检查对 Mach-O 的动态依赖要求指向 macOS 系统目录或包内审核过的 ARM64 代码。纳入分发签名的唯一受限入口是 `lib/wine/aarch64-unix/MacSW.app`。

签名环境通过 `MACSW_FEX_PROFILE_BASE64` 提供 Apple 签发的 Developer ID 分发描述文件，App ID 为 `com.yjbeetle.macsw.winearm64lab.loader`。权限检查包括 Apple CMS 签名、有效期、Team、App ID、全设备授权、跨架构权限，以及实际签名证书与授权证书匹配。此 loader 保留实验分发验证使用的 unsigned executable memory 和 disable library validation 权限。其余程序继续使用各自签名策略。既有实验包的公开签名及动态依赖通过新增校验，正式包仍需用独立的公证结果和同一产物的真实 FEX 冒烟验收。

本机已在临时目录完成 ARM64 运行时构建和模块校验。完整双运行时 App 的签名、公证与实际 CAD 验收以[发布流程](../../../docs/direct-distribution.md)的同一份产物为准。
