# ARM64 Wine + FEX 分发验收

本流程只处理独立实验 App。正式包的签名清单和容器迁移策略不变，实验包不加入正式更新源。实验入口要求 Apple 芯片、macOS 27 或更高版本、已有的隔离克隆和有效的 Developer ID 公证。实际验证环境为 macOS 27.2.1，尚未验证 macOS 28。

## 准备和签名

沿用 [实验准备流程](README.md) 创建的私有实验目录、已签开发版 loader、已升级的克隆和 x64 探针记录。不要再复制一套容器。通过 Xcode 的 Developer ID 导出取得与实验 loader 标识完全一致、包含跨架构权限的 macOS 分发描述文件。开发设备描述文件不能用于分发。

在本目录运行以下命令。变量 `lab` 为已有的实验目录，`team` 为开发团队标识，`profile` 为 Xcode 导出包内的分发描述文件路径。不要把证书、描述文件、归档和测试数据加入 Git。

```sh
python3 -B -m unittest discover -s . -p 'test_*.py'
python3 -B distribution.py --team "$team" stage "$lab" --profile "$profile"
app="$lab/FEX Candidate.app"
python3 -B distribution.py --team "$team" verify "$app"
python3 -B distribution.py --team "$team" archive "$app"
```

签名只针对新建的暂存副本。已存在候选包时停止。签名工具核对描述文件、有效期、团队和本地 Developer ID Application 身份，只对审核过的四个执行入口与指定目录内的 ARM64 库签名。仅嵌套的 `wine.app` loader 同时使用跨架构和 `disable-library-validation` 权限。此例外放宽了该进程加载第三方代码的限制，仍需限定在隔离实验版。正式 Wine 的策略没有扩展。

## 公证与验票

`archive` 仅生成临时目录，里面有独立 App 归档和两份 Developer ID 导出配置。将其输出的目录赋给 `work`。先在本地导出并检查 Xcode 重签后的实际内容。

```sh
xcodebuild -exportArchive -archivePath "$work/Lab.xcarchive" -exportPath "$work/export" \
  -exportOptionsPlist "$work/export.plist" -allowProvisioningUpdates
python3 -B distribution.py --team "$team" verify "$work/export/FEX Candidate.app"
```

仅经授权后向 Apple 提交公证。已有进行中的公证时，继续跟进同一份归档。不要重复提交。确认 Apple 接受后再导出并验证最终包。

```sh
xcodebuild -exportArchive -archivePath "$work/Lab.xcarchive" -exportPath "$work/submission" \
  -exportOptionsPlist "$work/upload.plist" -allowProvisioningUpdates
xcodebuild -exportNotarizedApp -archivePath "$work/Lab.xcarchive" -exportPath "$work/notarized"
final="$work/notarized/FEX Candidate.app"
python3 -B distribution.py --team "$team" verify "$final"
xcrun stapler validate "$final"
spctl --assess --type execute --verbose=2 "$final"
```

## 只启动本次实验

将验票通过的 App 放在实验目录的 `FEX Candidate.app`。启动带实验入口的 MacSW 时显式设置环境变量 `MACSW_FEX_LAB` 为该目录的物理路径，形如 `/private/tmp/macsw-wine-11.23-arm64.XXXXXX`。在「设置 → 维护 → FEX 实验版」确认启动。未设置时隐藏入口。主窗口启动、Finder 打开文件以及 SWCLI 仍使用正式运行时。实验窗口和文档需要单独关闭。

入口核对隔离目录、主容器路径、标记、克隆盘符、已安装的 FEX 模块、候选 App 及 loader 的签名身份和进程状态。实验目录必须归当前用户独占，C 盘和 Z 盘分别指向克隆和专用共享目录。只使用样件副本。正式安装、手动打开实验 App、命令行直接运行脚本不经过这个设置入口。

## 装配与图纸

在克隆空会话中，只复制安装自带的测试数据。下例使用新构建的 `run documents-probe`。旧实验包没有此子命令时，重新构建后再用，避免修改已签名的资源。

```sh
samples="$lab/data/bottle/drive_c/Program Files/SOLIDWORKS/sldBenchmarking/Macro"
job=$(mktemp -d "$lab/data/shares/fex-cad.XXXXXX")
mkdir "$job/Moldbase"
cp "$samples/Mold/Moldbase/bezel moldbase lifter.sldasm" \
  "$samples/Mold/Moldbase/unilifter u-coupling.sldprt" "$job/Moldbase/"
cp "$samples/cavity.slddrw" "$samples/cavity.sldprt" test-documents.py "$job/"
"$app/Contents/Resources/run" documents-probe "$(basename "$job")"
cat "$job/documents.json"
pdfinfo "$job/cavity.pdf"
```

检查装配的组件路径、图纸的六个关联视图、零打开错误和警告、只读状态、文件哈希、关档清场及 PDF 实际页面。当前用例固定为 2025 SP5 的样件。需要分别验证更大装配、其他图纸和插件。

## 2026 年 12 月 13 日实测

- 在 M2 Max、macOS 27.2.1 上使用一个已迁移的实验克隆。Developer ID 描述文件授权跨架构且不限开发设备。手工签名暂存包及 Xcode 本地重新导出的包均通过 507 个库、4 个可执行文件与签名权限核对。
- 首次沿用正式版的 Wine 内存权限，系统拒绝将 `wineboot.exe` 和 `ntdll.dll` 的部分段设为可执行，x64 探针退出码 1。仅为嵌套 loader 增加外部库加载例外后，同一个克隆的探针退出码为 0，架构值 9，加载记录含 `libarm64ecfex.dll`。这一对照只说明该配置能解除这次启动阻塞。
- 使用手工签名暂存包，通过实验沙箱直接启动克隆。SOLIDWORKS 2025 SP5 的 PID 加载 ARM64 版 win32u、winemac 和 FEX。首次在启动画面期间尝试连接 COM 返回 MK_E_UNAVAILABLE。主窗口就绪后，建模、保存、关档重开、STEP 和 STL 导出通过。宿主核对 STEP 的实体 B-rep 和 STL 的 12 个三角面，包围盒为 100 × 50 × 20 mm。
- 轻量 lifter 装配关联到预期的 u-coupling 零件。cavity 工程图有 1 张图纸、6 个关联视图。两份文件只读打开均为 0 错误、0 警告，源文件哈希未变。导出的 PDF 为 98,291 字节，宿主解析为 1 页，栅格化后能看到剖面、尺寸和着色视图。两次会话均在文档数归零后正常退出。新增的脚本子命令在该包归档后才加入仓库，本轮通过独立 Windows Python 客户端执行了验收逻辑。

### 仍需追查

1. 较重的 fixed half 装配枚举到 28 个组件。一次复测中，克隆继承的 SOLIDWORKS 当前目录指向已删除的旧路径，旧脚本在恢复路径时提前退出，装配留在窗口内。采样的进程物理内存占用达到 12,602 MiB，关档后回落到 2,552 MiB。已修正脚本清场顺序。该次峰值超出以往的 4 GiB 保护线，尚未确认归因。后续应对照主线，在打开阶段就监测内存。
2. ejector set 装配和 carrier 工程图各有一次打开错误码 2。样件内原始 F 盘引用不在克隆中，按副本工作目录重新查找可解析到本地文件。尚未证明引用路径是唯一原因，也未把这两个样件记为通过。
3. Wine 日志仍有 Gecko 缺失及 ODBC 动态库加载失败记录。依赖这些组件的内容和插件尚未验收。早先开发签名版的长测结果不能替代当前分发包的长测。

### 公证后复验

2026 年 12 月 13 日，Apple 公证结果为 `Accepted`，状态码 0，未列出问题。提交 ID 为 `43f2900c-6666-4fe9-90ea-7088ce606498`，Apple 记录的上传归档 SHA-256 为 `a2c3941e72b58310e945f5914ed8fcda9cc6d1561df1e1597b58a912b7c08159`。票据 513 条，含 ARM64 loader。Xcode 从同一归档导出后，分发检查核对 507 个库和 4 个可执行文件。`stapler validate` 成功，Gatekeeper 评估为 `Notarized Developer ID`。

用本次 MacSWCore 入口代码核对实际目录。未配置时不提供入口，公证前的同标识包被拒绝。换成带票据的最终 App 后校验放行，通过 NSWorkspace 启动，实际 SOLIDWORKS 进程加载了最终包的 win32u、winemac 和 FEX。没有操作正式 MacSW 的设置按钮。

- 通过包内 `run model-probe` 再次完成建模、保存、关档、重开、STEP 和 STL 导出。宿主检查实体 B-rep、12 个三角面及 100 × 50 × 20 mm 尺寸通过。
- 用克隆内的 Windows Python 执行仓库的 `test-documents.py`。轻量装配和 cavity 工程图打开均为 0 错误、0 警告。组件和 6 个视图的引用、只读状态及副本哈希通过。PDF 为 98,248 字节，1 页，核对了渲染结果。与公证前的 PDF 渲染输出有少量像素差异，未做逐像素一致性承诺。
- 主窗口就绪、零件关档后、装配与图纸关档后分别采到 1,460、1,987、2,349 MiB 的物理内存占用。这三次是离散采样，不能据此推算泄漏率或峰值。会话确认无文档后调用 ExitApp，实验进程和实验 wineserver 均已退出。

正式 App 仍按原路径使用 x86-64 Wine。当前成果只覆盖本机独立实验包，未验证正式包内集成、其他 Mac 的首次启动、自动更新或正式容器原地迁移。
