# 鼠标手势轮盘背景

## 原因

SOLIDWORKS 2025 SP5.0 的 `swGestureTarget` 并不是分层透明窗口。实测扩展样式为
`0x88`（topmost/toolwindow），没有 `WS_EX_LAYERED`，也没有显式窗口区域。

对 `slduiu.dll` 的调用路径分析表明，创建轮盘时会先通过 `GetDC(NULL)` 获取屏幕 DC，
再用 `CreateCompatibleBitmap` 和 `BitBlt(..., SRCCOPY)` 保存窗口所在矩形的背景。
绘制时先复制这张背景，再绘制圆环和图标。因此视觉上的“透明”实际是背景快照，
不是黑色色键或 DWM alpha 合成。

未修复的 Mac 驱动没有 `pGetImage` 屏幕读取实现。独立采样得到：

- `BitBlt` 返回 0，预填充的目标像素未改变；
- `GetPixel` 返回 `CLR_INVALID`；
- SW 继续绘制轮盘，未成功填充的背景位图呈黑色。

## 修复

[`0013-winemac-screen-readback.patch`](../patches/wine-crossover/0013-winemac-screen-readback.patch)
补充桌面 DC 的 `pGetImage`，从 macOS 的合成画面读取实际可见背景。

- 仅处理 `GetDC(NULL)` 关联的桌面 DC；其他 DC 仍向下一层驱动委派，DIB/普通窗口路径不变。
- 原生取图在 Cocoa 主线程和 autorelease pool 内执行。直接从 Windows 线程调用的早期原型
  虽已修复 SW 轮盘，但反复 `GetPixel` 的小程序曾停滞，因此不采用该版本。
- 使用现有 Retina 坐标转换，输出 sRGB、32 位 BGR 的 top-down DIB。
- 对 Retina 单像素对应的半点边界，先取整宿主矩形再按 backing pixels 裁剪，
  避免原生接口处理不足一个点的矩形时返回空图像。
- 对可见源矩形进行取图，并将源坐标调整到返回图像内部，覆盖非零位置及子区域复制。
- 动态解析原生接口，沿用已有 Dock 快照的方式。接口不可用或取图返回 NULL 时报告失败，
  不伪造背景；不自动请求或绕过 macOS 屏幕录制权限。

此实现依赖宿主仍提供 `CGWindowListCreateImage`。本轮宿主 macOS 15.8 可用；
该接口在新 SDK 中已标记 obsolete，不能把本轮结果扩展为未来 macOS 的保证。
若宿主移除此接口，需单独接入 ScreenCaptureKit，不以强制黑色透明替代屏幕读取。

## 验证

隔离克隆容器中的 SOLIDWORKS 已由用户实际触发轮盘并确认正常。圆环外侧、中心，
以及跨出 SW 窗口的背景均恢复，不修改 SOLIDWORKS DLL。

可重复的原生回归程序：

```sh
make screen-readback-probe
# 在指定的临时 WINEPREFIX/运行时内执行：
wine build/native/wine_screen_readback_probe.exe
wine build/native/wine_screen_readback_probe.exe --unaware
```

程序检查普通窗口复制、屏幕复制、`GetPixel` 和非零目标位置的子区域复制，共 16 项。
屏幕像素容许每通道 3 级以内的合成色彩管理舍入；普通窗口像素要求完全一致。
探针不随 App 打包，不由启动器自动运行。

2026-10-10 最终原型回归：Retina 开/关 × 96/120 DPI × aware/unaware 的 8 种组合，
共 128 项检查无失败。Windows 交互桌面 120 DPI 上同一探针的 aware/unaware 两种模式
共 32 项检查无失败。测试对 DPI-unaware 的窗口坐标先显式转换成物理屏幕坐标，
不把窗口坐标虚拟化误当作屏幕读取行为。Parallels `exec` 默认的 Session 0 没有可用
交互桌面，不能用其屏幕读取失败当作 Windows 参考；有效参考在已登录用户的桌面执行。

构建缓存包含补丁 SHA，打包记录 `WineScreenReadbackPatchSHA256`，验证同时核对补丁
及 `WineMacModuleSHA256`。真实运行时验证不由离线脚本断言替代。

正式 App 已于 2026-10-10 构建、验证并替换主运行时，旧 App 完整保留为
`build/app/MacSW.before-screen-readback-20261010.app`。主 SOLIDWORKS 已退出并重启，
主容器的屏幕读取探针返回成功且取得实际背景像素；部署模块与最终矩阵测试模块的
SHA-256 一致。离线测试共运行 134 项，无失败，跳过 1 项。

用户随后提供的轮盘截图也已没有中心及外围黑底。不过独立截图采样时的
`swGestureTarget` 属于仍在运行的隔离实例 PID 80420，而非重启后的主实例
PID 77415；因此不能仅凭该次采样声称主实例轮盘的 PID 级视觉复核已完成。

## 0040 · Retina 无边框弹窗右侧和底部的单像素线

### 定位

用户提供的两张完整截图中，轮盘占 462 × 462 像素，最右列和最下行均有
462 个连续的 `#171717` 像素。跨出 SW 窗口后，线条颜色不变。截图本身不能
确定 Windows 请求的窗口尺寸，也无法确定首次出现问题的版本。

用纯色背景和无边框弹窗复现，不运行 SW。桌面 DC 读取范围刻意超出弹窗边界，
黑线仍贴在弹窗边缘。Retina 下请求 461 × 461 像素，驱动记录到 Wine 请求
230.5 × 230.5 点，AppKit 窗框实际为 231 × 231 点。仅宽为奇数时右边出现线，
仅高为奇数时底边出现线。只改透明度不能消除多出的像素，显式设置矩形区域有效。

### 修复边界

`0040-winemac-clip-retina-popup-padding.patch` 随两套 Wine 的 `winemac.drv`
构建。在 Retina 开启、无标题栏、宿主尺寸向上取整时，沿用 Wine 的窗口形状
处理，按原请求大小裁剪。奇偶尺寸切换时重新计算。应用指定的区域优先，清除该区域
后恢复自动裁剪。保留 0013 的屏幕读取逻辑，未修改屏幕录制权限、窗口位置或 SW 文件。

### 本机复测方法

在 MacSW 源码目录执行 `make retina-popup-probe`。使用独立的测试前缀及对应
Wine 11.23 运行时，设置 192 DPI，分别打开和关闭 Retina。每次修改后等该前缀
的 wineserver 退出再运行。保持屏幕左上方的测试色块无遮挡。

```sh
WINEPREFIX="$TEST_PREFIX" WINESERVER="$TEST_RUNTIME/bin/wineserver" \
    "$TEST_RUNTIME/bin/wine" "$PWD/build/native/wine_retina_popup_probe.exe"
```

探针使用普通和恒定透明度两种弹窗，在同一窗口上依次切换
461 × 461、462 × 461、461 × 462、462 × 462、461 × 461。
分别核对右边、底边、右下角的内外像素，并验证设置区域、带区域缩放和清除区域。
退出码 0 表示全部符合，1 表示像素不符，2 表示测试条件或 API 调用失败。

### 本机记录（基线 dbcbc9de，macOS 27.2.1，192 DPI）

| 运行时 | 无 0040，Retina 开 | 有 0040，Retina 开 | 有 0040，Retina 关 |
| --- | --- | --- | --- |
| FEX | 18 / 72 失败 | 72 / 72 通过 | 72 / 72 通过 |
| Rosetta | 18 / 72 失败 | 72 / 72 通过 | 72 / 72 通过 |

两套驱动分别编译为 arm64 和 x86_64，使用临时运行时和独立空白测试前缀。
FEX 使用 0.4.1 运行时副本，按原生模块模式单独构建驱动；Rosetta 使用 Wine
11.23 x64 运行时及本地 MacSW 驱动。两套完整补丁序列均从干净源码应用，
生成的 `cocoa_window.m` 与测试时编译的源码逐字节一致。Retina 开、关时桌面
分别为 6016 × 3384 和 3008 × 1692。未改动已安装 App 或用户容器。

72 项检查使用偶数原点 (280, 280)。另用 (281, 281) 抽测，两套运行时均消除了
黑线，但仍可观察到宿主对原点取整造成的单像素位置偏差。本补丁不校正原点。
上述结果限于独立弹窗探针，未在新签名包上用真实 SW 手势轮盘验收。
