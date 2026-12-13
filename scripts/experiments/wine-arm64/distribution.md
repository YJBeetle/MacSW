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

### 扩展用例

在同一克隆的空会话准备一个全新目录。保留安装样件的目录层级。使用含 `extended-documents-probe` 的实验包，不能把新脚本写进已经签名的 App。命令中的 `app`、`lab` 和 `samples` 沿用上文。

```sh
job=$(mktemp -d "$lab/data/shares/fex-cad.XXXXXX")
mkdir -p "$job/Mold/Moldbase"
cp "$samples/Mold/Moldbase/"*.sldprt "$samples/Mold/Moldbase/"*.sldasm "$job/Mold/Moldbase/"
cp "$samples/Mold/bezel.sldprt" "$job/Mold/"
cp "$samples/carrier.slddrw" "$samples/carrier.sldprt" "$samples/cavity.sldprt" test-documents.py "$job/"
"$app/Contents/Resources/run" extended-documents-probe "$(basename "$job")"
cat "$job/documents.json"
pdfinfo "$job/carrier-copy/carrier.pdf"
```

- `GetDocumentDependencies2` 递归查找引用。要求结果均在样件目录内且文件存在。ejector set 和 fixed half 分别只读打开，核对 22、28 个已解析组件。只数顶层组件无法发现派生零件缺失的源文件。
- `carrier.slddrw` 引用 `carrier.sldprt`，后者又引用 `cavity.sldprt`。脚本在新建的 `carrier-copy` 中操作这三个文件的副本，检查一张图纸、七个关联视图。若加载引用让其他文档成为活动文档，先切回目标图纸并核对完整路径。若图纸有未保存修改，只允许保存这个工作副本，要求保存成功且无警告，再用 SWCLI 严格导出 PDF。原有 cavity 用例始终只读。
- 关档后若仅剩工作目录内未修改的 cavity 源零件，关闭它。其他剩余文档均使验收失败。核对输入文件和工作副本中两个零件的哈希。只有新建的 carrier 图纸工作副本可以变化。检查 PDF 页数并人工核对渲染。需要中止时可在任务目录创建 `stop`，脚本在下一次开档前检查。

## 2026 年 12 月 13 日实测

- 在 M2 Max、macOS 27.2.1 上使用一个已迁移的实验克隆。Developer ID 描述文件授权跨架构且不限开发设备。手工签名暂存包及 Xcode 本地重新导出的包均通过 507 个库、4 个可执行文件与签名权限核对。
- 首次沿用正式版的 Wine 内存权限，系统拒绝将 `wineboot.exe` 和 `ntdll.dll` 的部分段设为可执行，x64 探针退出码 1。仅为嵌套 loader 增加外部库加载例外后，同一个克隆的探针退出码为 0，架构值 9，加载记录含 `libarm64ecfex.dll`。这一对照只说明该配置能解除这次启动阻塞。
- 使用手工签名暂存包，通过实验沙箱直接启动克隆。SOLIDWORKS 2025 SP5 的 PID 加载 ARM64 版 win32u、winemac 和 FEX。首次在启动画面期间尝试连接 COM 返回 MK_E_UNAVAILABLE。主窗口就绪后，建模、保存、关档重开、STEP 和 STL 导出通过。宿主核对 STEP 的实体 B-rep 和 STL 的 12 个三角面，包围盒为 100 × 50 × 20 mm。
- 轻量 lifter 装配关联到预期的 u-coupling 零件。cavity 工程图有 1 张图纸、6 个关联视图。两份文件只读打开均为 0 错误、0 警告，源文件哈希未变。导出的 PDF 为 98,291 字节，宿主解析为 1 页，栅格化后能看到剖面、尺寸和着色视图。两次会话均在文档数归零后正常退出。新增的脚本子命令在该包归档后才加入仓库，本轮通过独立 Windows Python 客户端执行了验收逻辑。

### 初次验收发现的问题（后续进展见下文）

1. 较重的 fixed half 装配枚举到 28 个组件。一次复测中，克隆继承的 SOLIDWORKS 当前目录指向已删除的旧路径，旧脚本在恢复路径时提前退出，装配留在窗口内。采样的进程物理内存占用达到 12,602 MiB，关档后回落到 2,552 MiB。已修正脚本清场顺序。该次峰值超出以往的 4 GiB 保护线，尚未确认归因。当时尚未完成主线对照。
2. ejector set 装配和 carrier 工程图各有一次打开错误码 2。样件内原始 F 盘引用不在克隆中，按副本工作目录重新查找可解析到本地文件。该轮未把这两个样件记为通过。
3. Wine 日志仍有 Gecko 缺失及 ODBC 动态库加载失败记录。依赖这些组件的内容和插件尚未验收。早先开发签名版的长测结果不能替代当前分发包的长测。

### 公证后复验

2026 年 12 月 13 日，Apple 公证结果为 `Accepted`，状态码 0，未列出问题。提交 ID 为 `43f2900c-6666-4fe9-90ea-7088ce606498`，Apple 记录的上传归档 SHA-256 为 `a2c3941e72b58310e945f5914ed8fcda9cc6d1561df1e1597b58a912b7c08159`。票据 513 条，含 ARM64 loader。Xcode 从同一归档导出后，分发检查核对 507 个库和 4 个可执行文件。`stapler validate` 成功，Gatekeeper 评估为 `Notarized Developer ID`。

用本次 MacSWCore 入口代码核对实际目录。未配置时不提供入口，公证前的同标识包被拒绝。换成带票据的最终 App 后校验放行，通过 NSWorkspace 启动，实际 SOLIDWORKS 进程加载了最终包的 win32u、winemac 和 FEX。没有操作正式 MacSW 的设置按钮。

- 通过包内 `run model-probe` 再次完成建模、保存、关档、重开、STEP 和 STL 导出。宿主检查实体 B-rep、12 个三角面及 100 × 50 × 20 mm 尺寸通过。
- 用克隆内的 Windows Python 执行仓库的 `test-documents.py`。轻量装配和 cavity 工程图打开均为 0 错误、0 警告。组件和 6 个视图的引用、只读状态及副本哈希通过。PDF 为 98,248 字节，1 页，核对了渲染结果。与公证前的 PDF 渲染输出有少量像素差异，未做逐像素一致性承诺。
- 主窗口就绪、零件关档后、装配与图纸关档后分别采到 1,460、1,987、2,349 MiB 的物理内存占用。这三次是离散采样，不能据此推算泄漏率或峰值。会话确认无文档后调用 ExitApp，实验进程和实验 wineserver 均已退出。

正式 App 仍按原路径使用 x86-64 Wine。当前成果只覆盖本机独立实验包，未验证正式包内集成、其他 Mac 的首次启动、自动更新或正式容器原地迁移。

### 同日补测与问题定位

使用已有的公证实验包和唯一的克隆，SOLIDWORKS 2025 SP5、192 DPI，加载的模块包含 `aarch64-unix/win32u.so`、`winemac.so`、`wbemprox.dll` 和 `libarm64ecfex.dll`。以下是同一台 M2 Max 的结果。扩展脚本经隔离的 Windows Python 执行，公证包早于新增入口，未改动该包。

1. fixed half 的双架构对照使用 29 个同哈希文件、同一 1826×1050 模型视口和相同显示配置。x86-64 使用正式容器和带 WMI 修复的临时运行时，FEX 使用实验克隆。打开至关档前的进程物理内存峰值分别为 2502 和 2161 MiB，静置 55 秒的中位数分别为 2452 和 2088 MiB。单次打开各用 13.21 和 18.03 秒。x86-64 的外围客户区在最后一次采样从 2294×1430 变成 2278×1416，严格的外围尺寸一致性检查未通过。模型视口在打开、静置和关档前三次检查中均相同。
2. ejector set 首次复测已解析 22 个组件，仍返回错误 2。递归查找的九个依赖中只有上一级的 `bezel.sldprt` 指向不存在的 F 盘。按原层级补齐后，错误和警告均为零。carrier 同时提供 cavity 源文件后也零错误、零警告打开，未单独隔离其历史错误 2 的唯一原因。
3. carrier 加载后实际活动文档曾为 cavity 零件。切回图纸后 SWCLI 严格导出仍返回 `SourceNotClean`。在新的可写工作副本上保存后，保存错误和警告均为零，严格导出通过。检查了单页 PDF，能看到剖面、局部详图和着色视图。
4. 同一 FEX 进程交替打开、核对并关闭 fixed half 和 ejector set 各四次，八次开档均零错误、零警告，关档均回到零文档。139.4 秒、443 个采样，进程物理内存起点 2796 MiB、峰值 2964 MiB、终点 2841 MiB。未复现 12602 MiB 的历史峰值，无法据此排除偶发增长。

扩展用例和原有轻量用例在同一进程连续运行，均返回成功。carrier 输出 157902 字节、cavity 输出 98263 字节，宿主使用 `pdfinfo` 和 `pdftoppm` 核对各一页及实际渲染。两轮后文档数为零，`ExitApp` 已返回。整段测试的分阶段采样最高为 3229 MiB，退出前仍有 3058 MiB，未连续覆盖客户端之间的空档。Wine 日志另见 D3D 帧缓冲错误，尚未确定与界面显示的关系。

仍需另测数小时交互、更大装配、Toolbox、插件、Gecko、ODBC、其他 Mac 和 macOS 28。运行时切换、正式容器迁移与回退、FEX 专项 CI 尚未交付。正式应用继续使用 x86-64 Wine。

### 2026-12-13 工程图内存长测

同一台 M2 Max、192 DPI、Apple M2 Max 硬件渲染，复用公证实验包和同一个隔离克隆，四组分别启动 SOLIDWORKS 2025 SP5。每组使用全新的样件副本。按进程采样 macOS physical footprint，约每 0.84 秒一次。到 3820 MiB 通知客户端结束本次测试，允许完成当前调用和关档，因此采样峰值可超过保护线。以下数字不代表 RSS。

| 同一进程内的操作 | 结果 | 峰值 MiB |
| --- | --- | ---: |
| 每十分钟交替打开 28 和 22 组件装配中的一个，开两张工程图并导出 PDF，再建模、保存、重开和导出 STEP/STL | 完成 4 轮，第 5 轮导出 carrier 后因内存保护停止，未通过两小时目标 | 3876 |
| 各 5 次，依次测试 cavity 只读开关、加导出、再只读开关、carrier 副本保存并导出、建模与导出 | 25 次完成。后 5 次 cavity 只读结束时 2321 MiB，随后 5 次 carrier 结束时 3353 MiB，5 次建模结束时 3415 MiB | 3547 |
| 每次刷新 carrier 副本，连续 4 次丢弃修改、4 次只保存、4 次丢弃、再保存并导出 | 第 15 次导出后触发保护。第二组丢弃修改期间仍增长约 200 MiB | 3837 |
| 固定同一份 carrier，不重新复制、不保存、不导出，每十分钟打开并关闭一次 | 连续 7200 秒完成 12 轮，未触发保护，内存持续增长 | 2955 |

四组均确认 34 份输入哈希未变、退出前文档数为零、实验进程已退出。宿主独立渲染了 23 份单页非空 PDF，另核对 9 组 STEP 实体标记、STL 三角面数及 100 × 50 × 20 mm 外形尺寸。未做逐像素工程图正确性验收。

固定副本复现时，在同一目录放置 carrier.slddrw、carrier.sldprt、cavity.sldprt。按 test-documents.py 中的 carrier 路径打开可写副本，核对派生关系和 7 个关联视图，必要时切回图纸。跳过保存和导出，关闭图纸并清理已确认未修改的剩余引用，检查三个副本和初始字节一致。每轮打开后有 3 份文档，关闭后均为 0。每轮最后 60 秒的物理内存中位数依次为 2235、2391、2452、2486、2537、2574、2625、2657、2708、2741、2793、2824 MiB。

- 第 9 至 12 轮关档后的 vmmap 快照中，起始地址落在 1 至 2 GiB 区间的未分类可读写区域，脏页和换出量合计从 457 增至 578 MiB，其中 64 KiB 区域数从 6338 增至 8192。进程未分类可执行区域用量基本不变。下节补充了同工况 x86-64 对照。
- 四组各出现一次 GL_INVALID_FRAMEBUFFER_OPERATION (0x506)，都出现在首次开工程图、创建 format 33 的 OpenGL 4.1 上下文时，位置为 Wine 11.23 的 dlls/wined3d/context_gl.c:2245，调用 glClear。无导出时也能触发。固定副本测试按 WGL 日志配对，12 次关档后的上下文数均为 2、绘图表面数均为 3。没有发现报错次数或对象数随内存同步增加，未证明二者有因果关系。
- 客户端关档附近仍记录 IRemUnknown_RemRelease 0x80070057。需要分别跟踪 COM 对象释放和图形表面的初始化。暂不据此修改渲染路径或忽略错误。

### 2026-12-13 同一工程图的正式版对照

在同一台 Apple M2 Max 上分别运行正式 MacSW 0.2.9（x86-64 Wine 11.23，经 Rosetta）
和上述 ARM64 Wine + FEX。两边均用 SOLIDWORKS 2025 SP5.0、192 DPI 和硬件 OpenGL，
34 份样件的 SHA-256 清单相同。使用上面的固定副本流程，每 600 秒一轮，共两小时。
每轮打开 3 份文档，确认 7 个关联视图和两份引用，未保存或导出，关闭后为 0 份文档。

| 指标 | 正式版 | FEX |
| --- | ---: | ---: |
| 开图、检查、关档 | 12/12 | 12/12 |
| 第 3 至 12 轮开图耗时中位数（秒） | 7.06 | 6.50 |
| 采样峰值（MiB） | 2957.77 | 2955.24 |
| 第 3 轮末（MiB） | 2435.75 | 2451.67 |
| 第 12 轮末（MiB） | 2836.57 | 2824.14 |
| 第 3 至 12 轮平均增量（MiB/轮） | 44.54 | 41.39 |
| 第 9 至 12 轮平均增量（MiB/轮） | 41.48 | 38.62 |
| 首次打开时 glClear 0x506 次数 | 3 | 1 |
| 关档附近 IRemUnknown_RemRelease 0x80070057 次数 | 24 | 24 |

内存按 SOLIDWORKS 进程的 phys_footprint 采样，每轮末取最后 60 秒的中位数。
平均增量为两端差除以间隔数。正式版第 1 轮静置时窗口曾放大，恢复后第 10 轮静置时
另有一次较小尺寸的记录。开图及关档后 24 次核对均为 1154 × 725。第 3 轮起进行比较，
数据用于诊断增长趋势，单次顺序运行的用时不能作为稳定的架构性能差距。

第 9 至 12 轮，正式版全地址 WINE_RESERVE 的脏页加换出量增 121.39 MiB，
FEX 的 Untagged 增 123.59 MiB。对应的全地址可读写 64 KiB 区域分别净增 1813 和
1856 个，占用增 113.39 和 116.36 MiB。正式版要用 `vmmap -w -noCoalesce`，
默认输出会合并相邻区域。仅看 1 至 2 GiB 会漏掉 2 至 3 GiB 区间内的新增块。
FEX 历史快照用 `vmmap -w`，两个标签和分块口径不同，不能推断分配者相同。

两边仅首次开图在 WineD3D 新绘图表面初始化时记录 glClear 0x506，均在
`dlls/wined3d/context_gl.c:2245`。按 WGL 日志配对，正式版每次关档后保留 4 个上下文、
6 个绘图表面，FEX 保留 2 个上下文、3 个绘图表面。数量没有逐轮增加。
两种运行方式均可复现内存增长，尚无证据证明由该 GL 错误、COM 释放错误或 FEX 翻译引起。
进一步对第 4 至 12 轮分别取开图前 60 秒、关图后 30 至 90 秒、轮末 60 秒的中位数。
从开图前到关图后的变化，正式版 9 轮均值为 +63.12 MiB，FEX 为 +50.81 MiB。
从关图后到轮末，两边 9 轮均有回落，平均分别为 −18.59 和 −9.43 MiB。

正式版业务循环计时 7200.10 秒。结束后 `SetWindowPlacement` 返回错误，脚本未执行后续工作目录恢复，
外层测试返回 1。另行确认文档数为 0、ExitApp 返回、SOLIDWORKS 正常退出。
业务循环完成，环境恢复未通过。下次采集应先记录原目录，分别恢复并校验目录和窗口。

### 2026-12-13 Windows 工程图短测

在 Parallels Windows ARM64 中运行同版 AMD64 SOLIDWORKS 2025 SP5.0，直接用 Python COM 调用，
不经过 Wine、FEX 或 SWCLI 服务。核对工程图和两份引用的 SHA-256 与上面相同后，
在独立工作目录对三份副本重复相同的打开、校验与关档操作，无保存和导出。
12 轮均零错误、零警告，每次 3 份文档、7 个关联视图、2 份引用，关档后文档数为 0。
窗口读数固定为 1925 × 1082、120 DPI。每轮至少 60 秒，关档后至少取 12 个一秒样本。
第 3 至 5 轮开图分别耗时 98、103、114 秒，全部循环共 965.44 秒。未做跨系统速度比较。

| Windows 轮末最后 10 个样本的中位数 | 第 3 轮 | 第 9 轮 | 第 12 轮 | 第 3 至 12 轮平均增量 |
| --- | ---: | ---: | ---: | ---: |
| 私有提交量（MiB） | 585.855 | 883.44 | 992.54 | +45.19 MiB/轮 |
| 工作集（MiB） | 970.245 | 1311.81 | 1440.89 | +52.29 MiB/轮 |

私有提交量取 [PagefileUsage](https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-process_memory_counters_ex)。
各轮末 GDI 对象均为 1060，USER 对象为 1575 至 1577。工作目录已恢复并读回，副本哈希未变。
调用 ExitApp 后 SOLIDWORKS 进程返回 1。性能日志在关闭阶段记录了 PenThreadWorker、
ShutdownComm 相关的 RCW 异常，尚未确定退出码与异常或内存增长之间的因果关系。

Windows 也复现了逐轮增长。三组的指标、采样窗口、DPI 与运行环境有差异，只能对照趋势。
尚无分配栈证据表明三组来自同一分配点，也未排除缓存、插件、图纸引用或 COM 对象生命周期的影响。
下一步应在同一宿主比较仅打开关闭与遍历视图引用两组，观察延长静置后是否回落。
