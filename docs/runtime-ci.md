# MacSW 真实安装与运行 CI

`Build & Package MacSW.app` 的日常 `master` push 运行 `make test` 和按需 Wine 检查，不打包、不安装 SW。
需要在原始构建上验证 SOLIDWORKS 时，手动选择 `verify_solidworks=true`。
0.4.0 的[独立包发行](direct-distribution.md#独立包发行顺序)采用手动构建、签名预览、预览补测和手动发布。
直接推送版本标签会被拆包策略拒绝。

常规检查、单运行时构建和可见冒烟使用 GitHub 托管的 Apple Silicon `macos-26` 及镜像默认 Xcode。双运行时构建先在 macOS 26 使用 SDK 26 编译同一提交的 Rosetta Wine 模块，再由配置的 macOS 27+ runner 构建 FEX 和打包。仅接收本轮 SHA 对应的模块归档，解包前校验摘要，打包后确认 x86-64 ntdll.so 未被重编译。原包交叉验证见 [macOS 26 初始化对照](https://github.com/YJBeetle/MacSW/actions/runs/49630692316)。两种构建缓存分别保存。验收使用仓库固定版本的
Wine/Mono/SWCLI，以及同次运行打包后的原始 App。
`runtime_stage=install` 只执行真实安装和私有夹具准备，不等待共享建模入口；
`runtime_stage=full` 表示执行选定运行测试，并不表示 CAD full 档。
工作流不响应 PR。私有资源仅允许本仓库 master 显式手动运行，或通过版本与
master 祖先政策检查的本仓库版本 tag 访问；任意 tag、fork、PR 和其他 ref 无法放行。

完整隐藏 CAD 验证的手动示例（不会自动签名或发布）：

```bash
gh workflow run build-app.yml --ref master \
  -f verify_solidworks=true -f runtime_stage=full \
  -f runtime_profile=hidden-full -f diagnostic_test_set=all
```

`runtime_profile` 支持以下入口：

- `visible-smoke`（默认）：独立共享 `verify-visible.py` 入口。新建独占可见
  CLI／SW 会话，只读打开官方 Part、inspect、关闭并确认空文档，正常停止 daemon，
  然后确认 SW 进程消失。不创建模型、不重建、不保存、不导出、不运行尺寸或 Toolbox。
- `visible-release` 在同一个独占可见进程中先验证原生建模和三角形建模、保存重开及几何，
  再执行只读样例验证并退出。两个阶段必须使用同一个 SOLIDWORKS 进程。
- `release-candidate`：在同一手动构建上并行验收 `visible-release` 和 `hidden-release`，
  不签名、不发布。命令同上，将 `runtime_profile` 换为 `release-candidate`，无需指定诊断用例。
- `hidden-release`：用包内 SWCLI 验证原生建模、保存、重开以及一个三角形多边形用例。
  固定软件 OpenGL，须由 Wine 日志核对同一 SOLIDWORKS 进程的实际 renderer；检查每个
  用例清场、daemon 正常退出和 SOLIDWORKS 进程结束。
- `hidden-full`（独立手动诊断）：共享 `verify-runtime-sets.py --suite full --mode hidden`，
  默认跑隐藏完整 19 组。每组启动新的 CLI／SW，会核对归属、进程退出和文档清场，
  组内不重启；失败续用→Front 直径保留同一宿主。


`desktop-auto` 标签固定跑 `visible-release`。沿第一父提交历史与上一个版本标签比较，
Wine、Mono、SWCLI 版本或依赖、补丁、原生代码、MacSWCore、渲染器及运行时脚本有变化，
或无法确认基线时，额外跑独立的 `hidden-release`。可见发布测试最多 65 分钟，
隐藏发布测试最多 40 分钟。旧标签沿用各自的配置。
每个要求的 `MacSW-SOLIDWORKS-runtime-evidence-<profile>` 都须脱敏。
签发和发布核对同一 SHA、同一构建、各份原始证据摘要、用例覆盖和退出清场。
隐藏测试还核对软件渲染器。诊断或局部日志不能用作发布凭据。
SWCLI 的 Windows 功能全量不在每次 MacSW 发布时重跑；`hidden-full` 留作独立
Wine 兼容回归和长时间软件渲染排查，诊断超时不能记为通过。

手动 `hidden-full` 可额外选择 `diagnostic_test_set=drawing-save|drawing-save-as|drawings`，
仅聚焦一组现有断言，不调整超时或重试原生调用。默认 `all` 保持完整计划。
子集记录 `diagnostic_set` 和 `full_acceptance_eligible: false`；共享记录还标记
`coverage_scope: selected-set`。子集成功不等于完整 CAD 验收，也不能代替它；
完整模式拒绝带有子集标记的记录。此选项只作用于手动隐藏诊断，不改变 push 或签名门禁。

单组诊断还可选 `diagnostic_visible=true`，仅将该独立宿主改为可见，用于与隐藏
实例做单变量对照；共享测试顺序、图纸夹具、600 秒请求限制和断言均不变。
必须同时选择非 `all` 的 `diagnostic_test_set`，否则拒绝执行。记录实际 `visible`
覆盖和 `diagnostic_visible: true`，仍不可用于完整隐藏验收。默认值 `false` 不改变完整计划。

`39993956744` 的完整诊断在旧 `drawing-save` 组打开可写图纸副本时触发 600 秒
`WorkerTimeout`。原生跟踪停在 `SldWorks.OpenDoc6`，尚未运行新增 `drawings` 组。
已保留原始记录和线程采样；仅凭这些证据不能归因于渲染器或 Wine 源码缺陷。

单组诊断 `40004718507` 在新宿主中也于同一可写副本 `OpenDoc6` 超时，
因此不能仅归因于前面测试组的累积状态。只读原图打开约 140 秒并成功关闭。
诊断采样保留同一日志最近观察到的原生边界，避免 Wine 输出超过 128 KiB 后
丢失阻塞调用上下文；使用缓存时明确标记 `boundary_source: cached-observation`，
它不证明该调用仍在执行，不参与健康判断或 CAD 门禁。日志替换／截断会丢弃缓存。

`40039000123` 再次于同一可写 `OpenDoc6` 超时；本次已获得 13 份采样，其中
10 份覆盖可写调用。线程栈仍有 Rosetta/Wine 展开局限，不能用重复 syscall 栈认定
递归或死循环；下一步使用上述可见单组对照，不重复无差异的隐藏运行。

可见对照 `40042201724` 的可写打开约 587 秒后成功并完成保存，但随后只读
重开又超时，不能解释为仅隐藏窗口或仅可写模式失败。`40045579941` 的隐藏
单组 `drawings`（自建简单零件／装配体的三视图、保存重开、严格导出）已通过；
这仍不是完整 19 组验收，复杂官方样例的问题尚未解决。

`diagnostic_test_set=drawing-copy-first` 是独立探针，不属于默认完整计划：
直接在新宿主中仅打开私有图纸副本，不先打开／关闭原始图纸、不保存、不重试。
用于区分前序原图生命周期与副本本身的加载；保留原副本、源文件哈希和清场检查，
其结果不能代替 `drawing-save`／`drawing-save-as` 的原有完整断言。

首开诊断 `40048409106` 已通过（原生打开约 182 秒，关闭约 6 秒，源／副本哈希
不变）。下一对照 `drawing-copy-reopen` 在同一新宿主对同一私有路径关闭重开一次，
仍不先打开原图、不保存，检查边界空文档、全新 ID、特征结构和文件哈希；它只用于
区分重复加载生命周期与切换同源文件路径，不能作为保存或完整验收的证据。

`40050704884` 证明同路径第二次打开也会超时：首开 175.255 秒成功，关闭
6.896 秒成功且目录为零，源／副本哈希不变，无保存或原图预开。下一单变量对照
`drawing-reopen-no-inspect` 仅移除两次结构遍历，保留打开、关闭、空目录、全新 ID
及哈希检查。证据明确 `structure_inspected=false`；它不验证结构、保存或完整验收，
不改变现有完整断言、600 秒请求上限和组内宿主策略。

无结构遍历对照 `40061926742` 仍在同路径第二次 OpenDoc6 超时，说明结构遍历
也不是必要触发因素，不能据此归因具体 Wine／COM 实现。
`drawing-native-reopen` 是独立的 CI-only 原生 COM 对照：由固定 SWCLI 共享脚本
在原生 Windows Python 中持有一个 STA、一个自有新宿主，直接打开私有副本、释放
返回引用、关闭、确认空目录、同路径再次打开关闭。不经过 daemon、SWCLI 文档目录
或逐请求 CommandInProgress 范围，不保存、不遍历结构、不重试或中途重启。
宿主只提供隔离安装、路径和与 swcli 一致的 Wine 环境，并复用现有启动租约检查。
共享监督进程保留逐调用 600 秒、启动 300 秒预算，超时只终止其已确认自有 PID；
未知宿主不被采用。证据位于 `hidden/native-control/native-com.json`，明确
`coverage_scope=direct-native-control`、`full_acceptance_eligible=false`；不证明结构、
保存重开或完整 19 组验收，也不改变产品默认 COM 策略。

原生对照 `40082804144` 仍在第二次 OpenDoc6 超 600 秒：首开 138.708 秒、
关闭 2.798 秒，空目录和源／副本哈希检查通过，清场无错误。它绕过 daemon、
目录和逐请求范围仍复现，但尚无足够 PE 调用栈确定具体原因。
现为此手动原生诊断增加 `--timeout-backtrace`：先持久化原生超时失败，才对
探针已确认自有 PID 的线程逐一运行 WineDbg 文本 backtrace，随后照常清场。
不得使用会遍历其他进程的 `bt all`；不生成或上传内存 dump，不执行目标函数。
调试器最多运行 30 秒，文本最多保留 2 MiB，经原有文本脱敏屏障上传；工具缺失
在启动 CAD 前失败，不以无观测重复替代。调试失败单独记入诊断回执，不覆盖业务
首个失败，调试中原调用即使返回也不能改判通过。调用预算和默认 19 组均不变。
命令边界依据 [WineDbg parser](https://github.com/wine-mirror/wine/blob/master/programs/winedbg/dbg.y)
和 [thread backtrace implementation](https://github.com/wine-mirror/wine/blob/master/programs/winedbg/stack.c)。

两类运行复用构建、安装基底缓存和证据清理，但采用不同并发队列；
不重复两模式 CAD 全套，也不复制安装脚本。隐藏档是诊断测试，
不作为签名／公证前置条件；失败不重试、不静默忽略。
普通手动签名需要同一提交的轻量可见验证。独立包签名预览允许延后至签名后执行真实验收，
仍校验可信来源和产物完整性。

## 构建与运行分离

- `checks` 运行 `make test`，`build` 在其通过后执行 `make archive` 编译、校验和归档。
  上传发布 App 和 Wine 源码；需要运行验证时另行编译、归档 CI helper。
  不读取 rclone 或 SOLIDWORKS 序列号 Secret，不安装 SOLIDWORKS，不注入私有夹具。
- `runtime-test`：通过 `needs: build` 等待构建成功，在另一台 runner 下载本轮的
  `MacSW-macOS-App` 和 `MacSW-CI-Helpers`，核对构建 job 输出的 SHA-256 后解包。
  不重编译、不使用其他运行的 App；helper 只注入临时 App 副本，不进入发布 zip。
  App 使用原有 zip、helper 使用 tar 传递，以保留可执行权限、符号链接及包结构。
  随后恢复官方安装基底或执行首次安装，再运行共享门禁并清理。

构建和每个模式的运行 job 分别显示状态；安装／运行失败时，构建可保持成功，但工作流整体仍失败。
构建与运行采用独立并发组；运行组仍不取消进行中的安装，避免重复读取 Drive 介质。
官方安装缓存的身份、权限校验、私有夹具注入顺序和证据脱敏边界均不因拆分而改变。
独立包的发布工作流只接受通过所需签名验收和补测的原包，构建 job 不发布 Release。
官方 Actions 使用 Node.js 24 版本：checkout v7、cache（含 restore/save）v6、
upload-artifact v7、download-artifact v8。上传明确保留 `archive: true`，不启用
单文件直传模式；App/helper 产物名称、相对路径、内层 App zip/helper tar 和缓存 key 均保持不变。
运行证据分别命名为 `MacSW-SOLIDWORKS-runtime-evidence-visible` / `-hidden`。

## 职责与顺序

MacSW 只负责宿主准备、复用实际安装链路、路径转换、daemon 生命周期和证据收集。
CAD 测试操作与断言只由 `Dependencies/SWCLI/scripts/ci` 的共享测试维护：

1. 检查 Secrets、runner 架构、共享入口和可用磁盘。
2. 通过 rclone 下载较小的私有验证夹具，使用 `rclone nfsmount` 只读挂载 ISO
   所在目录。不引入 macOS FUSE 依赖，也不完整下载 ISO；`MacSWCore` 仍使用原有
   `IsoService`/`hdiutil` 挂载路径，安装器访问哪些镜像区段就读取哪些区段。
   NFS 使用 `ro,locallocks,intr`：镜像文件的 advisory lock 由 runner 本地处理，
   不请求 rclone 未提供的网络锁管理器。首轮没有此设置时 `hdiutil` 报
   `No locks available`；这发生在读取 ISO/运行 MSI 之前，不是 SOLIDWORKS 安装失败。
   VC++ 的 `/log` 参数经当前容器的 `winepath -w` 转换为 Windows 路径，不直接传
   macOS 路径，也不假定 Z: 存在。退出码 86 可能是 1622（无法打开安装日志）的
   低 8 位，但不能只凭截断码确认原因或将其忽略。
3. 在 `$RUNNER_TEMP/MacSW-runtime/app-support/bottle` 创建全新测试容器。
   CI 专用 `MacSWCI` 入口调用 `BootstrapStore`，复用介质、Wine/Mono/COM、VC++、
   Login Manager、核心 MSI、语言、主题和安装结果校验。这里先选“不配置许可”，
   在隔离 Wine 停止后制作官方已安装基底快照（保留获准公开的假 SN）；托管 FlexNet 在下一阶段仍调用
   `LicenseServerStore.configureDuringInstallation` 的实际安装路径。
4. 官方安装结束后，在此临时容器应用与 DockerSW 相同布局的私有验证资源。
   对所有程序覆盖文件逐字节校验，只记录校验数量和总大小；复制命令成功本身不算覆盖证明。
   此操作只是为了 CI 无法访问开发者局域网许可服务器时验证可行性，
   不是 MacSW 产品功能，也不证明正版许可服务器联通性。
5. 执行 App 的 `RuntimeStore.startup(autoLaunch: false)` 字体准备路径，
   在隔离活动容器中通过 MacSW 的 `SolidWorksResourceMonitorService` 禁用
   `sldProcMon.exe`（可逆重命名，与 DockerSW 相同），记录 VC++ 模块大小、哈希和
   Wine builtin/placeholder 标记，并将 Mono 的宿主路径按实际映射重新绑定，再
   启动打包 `swcli daemon serve`，等待健康检查确认 COM 主机就绪。
6. 默认调用独立 `verify-visible.py`，只需要官方 Part，不要求装配体或 drawing
   样例存在。核对共享成功证据和前后宿主 PID／归属／可见性；停止确认不代替退出证明。
7. 手动隐藏档改为调用 `verify-runtime-sets.py`，full 17 组，按方面分脚本。
   每组使用新的 CLI／SW 会话，组内核对同一宿主身份并保留全部原生断言。
   不重新安装或部署；失败不重试，也不以重启跳过；未知文档、错误归属或异常退出阻止后续组。
8. 无论成功或失败，都停止隔离 Wine server、弹出本次 ISO、卸载 rclone NFS，
   删除本地 VFS 稀疏缓存、验证资源、临时 App
   和整个测试容器。只上传通过最终发布检查的测试 JSON、daemon 日志、白名单安装日志和 CAD 阶段截图。
   测试生成的 SLDPRT 会被共享测试检查，但不上传二进制模型，以收紧敏感数据边界。

启动可见 SOLIDWORKS 之前，运行 MacSW 专属的 `check_bitmap_opengl.exe` 原生
位图探针。它不依赖 SW 或私有夹具，检查 24/32 位、宽度 7/8、上下行方向的
八组 DIB/WGL 实际像素、深度模板和上下文切换；缺失、非零退出或任一结果不符
都会使运行门禁失败。八组结果写入 `runtime.json` 的 `bitmap_driver`。
探针从仓库 C 源码构建，随原有 helper tar 传递，仅注入临时 CI App，不进入
发布 App zip。它验证 MacSW 图形驱动，不复制 SWCLI 的 CAD 操作或几何断言；
通过原生探针也不能代替所选共享可见冒烟或隐藏 CAD 测试。

宿主命令通过私有匿名临时文件接收 stdout/stderr，单独等待直接子进程退出，
不等待 Wine 后台进程关闭继承的日志管道。每条命令记录 `unix_pid`、真实
`exit_code`、耗时和退出时的有限日志快照；真正超时仍失败，并记录
`running_at_timeout`，终止、回收本条命令。日志只按原有 `runtime.json` 脱敏
流程上传，不上传原始临时文件。位图的 60 秒期限、退出码 0 和八组完整断言
均不变，也不为读取日志重启 Wine、daemon 或 SW。

位图探针前还执行 `check_cgl_arm64` / `check_cgl_x86_64`，将原生与 Rosetta
CGL renderer 清单和四种 legacy 上下文请求写入 `runtime.json.cgl_renderers`：
Wine 原有主显示器加速请求、任意加速 renderer、自动选择和指定软件 renderer。
它们仅作只读观察，不启动 Wine/SW，也不切换产品的绘图后端；某种模式不可用
会保留原始 CGL 错误，不能据此跳过或通过位图、建模和尺寸门禁。两个程序同样
只进入 CI helper，不进入发布 App。

`0009-winemac-software-renderer-fallback.patch` 的独立候选保留硬件优先，只在
legacy 加速格式不存在时尝试 Apple 软件 renderer，不将 core 请求降为 legacy，
也不更改 SW 的“软件 OpenGL”选项。位图探针额外核对真实 renderer、GL 版本及
WGL 加速属性；软件格式必须报告 `PFD_GENERIC_FORMAT` / `WGL_NO_ACCELERATION_ARB`。
这不会跳过八组像素门禁；隐藏诊断的跨脚本续用组仍须在同一宿主顺序通过。
候选状态、已知风险及验收边界见[软件 renderer 待办](software-renderer-compatibility.md)。

共享入口参数约定：`--output-dir`（本机输出目录）、`--cli-command`（打包后的 CLI）、
`--endpoint`。建模和尺寸入口另传 `--host-output-dir`
（同一物理目录的 Wine 可见路径）。
输出目录在容器 `drive_c` 内；本机与 Wine 必须看到同一批模型与 JSON，不能只给
两侧分别建立独立目录。每次共享入口结束或失败后，再将白名单文件复制到上传证据目录。
SWCLI 固定版本以 `config/versions.env` 与子模块的成对固定为准；
本次同步独立可见冒烟入口，但 MacSW 不沿用 Windows／DockerSW 默认隐藏 full 策略。
隐藏档的建模和尺寸门禁使用明确的十分钟租约，并在写操作、预期拒绝断言及关闭前
续租；尺寸门禁的协议和 CLI 写操作均覆盖。此修改针对慢调用导致租约过期的测试问题，
不改变 daemon 默认期限、原生断言或命令超时，也不重试过期/失败操作。
续用检查组的尺寸入口额外传入 `--after-modeling` 指向同组的成功 `modeling.json`，
由 SWCLI 核对前序成功、拒绝切除后的续用证明及原生宿主 PID。外层宿主检查仍保留。
共享入口缺失时，runtime 预检明确失败，**不静默跳过**。

## 有限预算与截图

可见冒烟共享入口的外层预算为 900 秒，workflow 步骤最多 30 分钟；
共享可见入口沿用其原有单请求预算，不改变产品默认值。
隐藏诊断单请求为 600 秒，每组 CAD 期限 1800 秒，启动单独限制 300 秒。
full 全部隐藏测试组共享 19200 秒总预算，不是每组重新获得全轮预算；
workflow 隐藏步骤最多 330 分钟。
一个 runtime job 仍最多 360 分钟，
安装等前置步骤也占用该全局预算；全新安装不保证能用完所有阶段的独立上限。
这些限制与会话隔离不证明软件渲染内存积累已修复；不删断言、不重试、不在组内换宿主。

手动 `runtime_renderer=software` 对应 adapter 的 `--renderer software`，
显式选择真实 Apple 软件 renderer；默认 `auto` 保持硬件优先。位图门禁会验证实际
renderer，不以请求参数冒充真实选择。本机诊断也可设置 `MACSW_OPENGL_RENDERER`，
它只影响新启动进程，不写永久注册表，不等于切换 SW 内部的“软件 OpenGL”。

按仓库所有者授权，CAD 阶段截图使用 GitHub 托管 runner 的主显示器全屏，
以保留额外弹窗、遮挡和宿主退出后的桌面。观察到新组宿主时尝试截图，模式结束或失败时截图，长步骤
每 300 秒追加一张；每模式最多 64 次尝试，预留结束和失败截图名额。
只在已确认 daemon 独占宿主的公开可见冒烟或 CAD test-sets 阶段启用，
安装、许可、凭据设置不截图。截图工具限制 15 秒，适配层限制 20 秒；
不可用或无屏幕权限只记录诊断缺口，不改变 CAD 原始结果、不交互请求权限。

`screenshots/*.png` 与 JSON 回执包含 UTC、阶段、模式、宿主存在性、显示器编号、
尺寸及 SHA-256，并与日志一起上传。发布检查核对来源、获准阶段、宿主归属和
实际图像哈希；不上传未验证图片。PNG 不能文本脱敏，允许阶段的全屏画面会公开
进入 14 天保留的 artifact。不要在测试阶段打开 Secret 或私有许可配置。
本机 helper 默认只截指定 SW 窗口，全屏模式拒绝本机与自托管 runner。

Toolbox 入口传入 `--wine-prefix` 指向本轮隔离容器，且必须 `--require-toolbox`。
共享脚本通过真实注册表中的 Toolbox Data Location 与 `dosdevices` 映射读取完整
标准配置、官方索引、标准件模型和数据库，再通过公共 CLI 对代表件执行只读
`open → diagnose → measure → close`。它不重建、不保存或回写安装数据，不传
`--host-output-dir`，仅将本机 JSON 证据写入每模式的 `toolbox/` 目录。
MacSW 不另写 CAD 断言，也不以 inventory-only 代替真实同宿主验证；本接线的离线
回归不等于这项门禁已经在真实 CI 通过。部署原理与既有验证边界见
[Toolbox 标准件部署](toolbox-deployment.md)。

运行前部署校验将程序 payload 与 `.macsw-runtime.json` 部署回执分开验证：
当前 App 的 `runtime-manifest.json` 必须逐文件匹配实际源文件，回执必须是普通
JSON 文件且完整等于该清单，然后才比较所有目标 payload 的路径与 SHA-256。
仅分离这一项已验证回执；未知文件、字节码缓存、缺失或修改的程序文件仍失败。
缺失、畸形、不同版本或篡改的回执也失败，不走旧部署宽容分支，不启动 COM。
`runtime.json.swcli_deployments` 记录 payload 摘要、回执验证及实际版本和源提交。

[运行 38045757942](https://github.com/YJBeetle/MacSW/actions/runs/38045757942)
的安装和宿主 prepare 均成功，但旧 CI 将同步器生成的正常回执当成额外 payload，
在 `visible.prepare` 拒绝部署，尚未创建 COM 主机或进入建模／Toolbox 门禁。
离线回归用真实同步器与 CI 校验器复现并覆盖此接口漂移；修复本身不代表真实
Toolbox 运行已通过，也不通过更新 SWCLI 指针绕过文件一致性检查。

### 托管机器的时间预算（历史连续门禁）

以下描述 2026-10-10 的历史配置；当前两档的实际预算见上面的“有限预算与截图”。

共享测试接受 `--request-timeout`（秒），默认仍为 120；MacSW CI 明确传入
300，让托管软件渲染和慢 COM 调用有更多余量。CLI 和直接协议请求使用同一
预算，CLI 子进程额外留 15 秒用于接收终局结果及退出，不更改 SWCLI 产品默认值。
每模式建模门禁最多 30 分钟、尺寸门禁最多 60 分钟、Toolbox 门禁最多 10 分钟；
双模式步骤最多 225 分钟，
仍受运行 job 的 360 分钟上限约束。启动的同一次 Wine 激活最多 240 秒，daemon
启动 300 秒、外层就绪等待 330 秒，正常停止等待 90 秒。

`runtime.json.budgets_seconds`、每条宿主命令的 `timeout_seconds` 和共享 JSON
记录实际配置，避免将不同预算的运行混为同一证据。2026-10-10 的预算调整
考虑用户确认的托管机器性能：此前成功运行的单次矩形约 52 秒、可见尺寸门禁
约 31 分钟。预算增加不是 `CloseDoc` 阻塞已修复的证明；失败仍须保留原始错误、
调用边界和采样，不重试失败操作、不在同模式中途重启、不修改几何断言。

当前 MacSW 接线不自行复制 Windows/DockerSW 的启动矩阵、外部实例附着或几何断言。
这些测试若需要纳入跨平台运行，也应由 SWCLI 提供共享入口，再在此调用。
本次 CI 的 `Visible` 校验来自 COM 元数据，不等于人工验证窗口焦点、字体像素、IME、
Metal/OpenGL 图层或鼠标交互。

### 2026-10-09：矩形原生中心拓扑修复

Windows 托管 CI 的可见门禁通过后，隐藏门禁在中心固定处失败：原生矩形工具
只有四个角点，没有中心点。本机 macOS/Wine 的三个平面也复现了相同差异。
SWCLI `a857b75` 只在本次新建草图中核对四角与两条对角线的真实身份，再补建
中心点及两条原生重合约束；关闭编辑后仍严格核对。已有或导入草图不修复，
真实额外原点约束样例仍须拒绝，不放宽几何／拓扑断言或重试失败操作。

同一候选 wheel 在 Windows VM 和本机 macOS/Wine 的可见、隐藏四套完整门禁
均通过，各为 85 个建模与 361 个尺寸事件，同模式宿主不变、清理无错误。
macOS 本机使用现成 App 的硬件宿主，不含 CI 的 0009 软件 renderer 补丁；
不能据此宣布托管软件 renderer 已通过。
[新版 MacSW 运行 37894268328](https://github.com/YJBeetle/MacSW/actions/runs/37894268328)
已在 MacSW `4e9e002` / SWCLI `a857b75` 上完整成功。独立复核终局产物确认
可见 PID 504、隐藏 PID 464 各完成 85 个建模及 361 个尺寸事件，每个模式的
两条门禁保持同一宿主、清理无错误。三平面中心固定、重复调用不修改、保存重开
和真实额外原点约束拒绝均通过；八项位图探针也在 Apple Software Renderer
上得到正确像素且 GL 错误为零。这是托管软件 renderer 的完整共享序列证明，
不是对任意 Wine 原生故障的根因或全局修复结论，也不覆盖之后的 v3 缓存改造。
此前的 `37890122051` 已被新版替代并主动取消以释放运行组，不是成功证据。
上游详细记录见
[SWCLI 原生尺寸验证记录](https://github.com/YJBeetle/SWCLI/blob/e3d1a8bca09c626543068b4be084054c56a9000a/docs/verification/rectangle-dimensions-2026-10-08.md)。

## 原生调用分段诊断

[run 37727420806](https://github.com/YJBeetle/MacSW/actions/runs/37727420806)
在 MacSW `ac3dd87`、SWCLI `86c52f2` 上完成安装和可见模式启动（SW PID 488、
版本 33.5.0），但共享建模的第一次实际后台 front 矩形操作超过 120 秒。
之前的无租约及错误 stamp 请求均为预期拒绝，尚未执行实际切除；不能将本次
失败归因于拒绝切除后的残留状态。后续清理的注册错误也不代表首次启动失败。
原日志没有方法开始／结束记录，暂不能确定阻塞在切换前台、平面选择、进入草图、
创建矩形、退出或几何观察的哪一步。

隔离运行适配器现在向 daemon 继承 `SWCLI_TRACE_NATIVE_CALLS=1`，将 SWCLI
原生调用边界与 Wine 诊断一起写入 `visible-daemon.log`／`hidden-daemon.log`。
每个开始事件先落盘并刷新再调用 COM，即使 worker 被超时终止也保留已写记录。
按 `(worker_pid, request_id, sequence)` 配对 `swcli.native-call` 的
`begin`、`end`、`error`；最后未配对的内层 begin 指出进入过哪个已覆盖调用，
不是死锁或供应商根因的结论。`end` 只表示返回，不代替业务成功和几何断言。
日志记录调用名、阶段、关联标识和耗时，不记录原生参数、结果或异常原文。

此开关仅在隔离 CI 中启用，日常产品默认关闭。共享建模 → 尺寸顺序、单宿主
身份校验、租约和几何断言保持原样；当前时间预算见上节，不通过重试或中途
重启消除失败。诊断接线本身不证明原生超时已修复。
SWCLI 的对应记录见 `Dependencies/SWCLI/docs/verification/macsw-background-rectangle-2026-10-08.md`。

当前 backend 对 daemon-owned 宿主的每个业务请求使用官方 `CommandInProgress`
作用域，结束时恢复并验证原值，以减少连续进程外调用的中间更新开销。它不是
CI 开关，也不改变断言、超时、租约、可见/隐藏矩阵或失败后的行为；共享交互
实例不启用。恢复失败会终止自有宿主并要求显式重启，不在未知状态中续跑。
本机同实例只读对照支持这一方向；`37741088903` 已完成三平面建模并保存模型，
随后关闭后台文档返回原生 `0x800703e6`，未进入尺寸或隐藏模式。当前版本补上
`SldWorks.CloseDoc` 的立即刷新调用边界，仍需新的完整共享 CI 验证，不能预记成功。
其他已完成运行的不同失败点、本机交叉验证及当前调查边界汇总在
[原生建模 CI 调查](native-modeling-investigation.md)。

共享门禁期间另有每 15 秒一次的只读宿主指标，写入
`visible-host-metrics.log` / `hidden-host-metrics.log`：已知 Wine 进程的 macOS
PID、CPU、累计 CPU 时间、RSS、状态，以及系统负载、空闲磁盘和时间。
不保存命令行、参数、环境或 `ps` stderr，不访问 COM，不控制进程；诊断采集失败
不影响共享门禁的原始结果。RSS 不是 Rosetta 进程的物理 footprint 证明。
日志走相同的最终脱敏屏障，不进入 App 或官方安装缓存身份。
Actions 控制台每分钟输出一次 `macsw.runtime-progress`：当前阶段、该门禁已用
秒数、观察到的 SW 进程数量和 CPU 百分比。只复用上述指标，不额外访问 COM；
不包含路径、参数或环境，也不把进程存在／CPU 活跃称为健康或测试通过。

同一原生 begin 边界持续至少 30 秒时，每个共享门禁至多执行一次 `/usr/bin/sample`，
仅针对已确认的唯一自有 CI SW PID。采样持续 2 秒、间隔 10 毫秒，工具预算
30 秒，独立于 300 秒 CI CAD 期限；工具失败仍记录请求、方法、PID 和是否
留下报告，不改变业务结果。`sample` 会短暂暂停线程取得栈，可能影响时序，
不是零扰动观察；不挂调试器、不转储内存、不手工暂停或重试业务操作。
工作流 `37930459544` 的采样已触发，但旧 4 秒工具期限导致 `TimeoutExpired`，
不能把缺少栈文件误认为未触发采样或已确定 Wine 根因。

针对托管 `CloseDoc / 0x800703e6`，运行适配器另启用 Wine 内建 `wgl` 日志，
记录驱动的 renderer、像素格式、上下文创建/绑定/释放，与请求级关闭边界配对。
不启用逐 GL 调用的 `opengl` trace，不安装/注入调试器，不改变 API 参数或关闭
顺序。驱动的物理上下文不等同于应用的逻辑 HGLRC，不能单凭非零驱动指针认定
`wglGetCurrentContext` 返回了非零值。日志仍走最终脱敏屏障；增加日志可能影响
时序，因此仅作诊断，不以带日志的通过或失败单独确定根因。

## 隔离与路径

CI 入口只允许在 GitHub Actions 中运行，路径固定在 runner 的临时目录。
拒绝复用已有测试容器，不调用 `AppPaths.live()`，不使用日常主容器。
缓存命中时，先校验清洁快照，再复制到新隔离目录，绝不在缓存本体上运行。
`MacSWCI` 和 `MacSWCIRuntime` 只放进 CI 私有 App 副本，不进入发布 zip。
后者只做运行前宿主准备和诊断，不执行安装、不改动官方基底，也不进入安装缓存身份；
仅修改这些运行步骤时仍可恢复与当前安装源码及 Wine 模块一致的官方快照。
缓存清除非 C: 盘映射后，安装期 Mono `RuntimePath` 不能沿用旧的 Z: 宿主路径；
运行准备经 `winepath -w` 使用当前实际映射重新写入，路径也进入宿主准备证据。

模型和临时 CLI 输出置于测试容器的 `drive_c` 内；给临时 App 配置独立 `M:` 映射。
所有 Mac 路径经 App 的 `swcli-path` 按实际 `dosdevices` 转换；不拼接或假定 `Z:`。
CLI 生命周期中的辅助 EXE、当前目录及临时输出也使用同一真实映射解析器。

## 私密数据与产物

需要 `RCLONE_CONFIG_B64` 与 `SW_SERIAL_SOLIDWORKS` 两个仓库 Secret。
rclone 配置以 0600 临时文件保存，下载脚本退出或安装挂载结束时删除。
NFS 仅绑定 runner 的 loopback，不对外提供服务，远端介质只读。
序列号传给安装入口和上传前的脱敏步骤，rclone 进程不继承它。
后续 daemon 和测试进程不继承这两个 Secret。

CI 序列号为私有验证夹具使用的测试值；经授权可以上传官方 VC++/MSI 安装诊断日志，
但仍通过脱敏屏障。只收集 Wine 初始化、VC++、Login Manager、核心 MSI 和语言安装
日志，UTF-16 转为 UTF-8，每个文件最多 16 MiB；不收集 rclone 或许可服务器日志。
**不上传完整容器、注册表 hive、rclone 配置、许可文件、私有夹具或补丁后的任何二进制**。
上传前清除 rclone 凭据与 token，并隐藏 SOLIDWORKS 测试序列号及其他产品的序列号属性。
此隐私检查失败时禁止上传。
发布 App 在应用私有夹具前独立归档、上传，绝不能用测试容器内容重新打包。
失败时保留阶段、命令退出状态及部分 JSON 证据，不以日志上传成功代替运行验证成功。
独立包签名验收按安装阶段将 `installer-logs/`、`prerequisite-diagnostics.json` 和 `media.json`
分别归档到 `evidence/installs/rosetta-install/`、`evidence/installs/fex-install/` 和
`evidence/installs/fex-repair/`，便于对照 Rosetta 安装、FEX 冷装和原容器重装。
`prerequisite-diagnostics.json` 仅记录 VC++ 日志是否生成、大小及固定格式的错误/结果码，
不保存日志原文、文件名、命令行、注册表值或安装属性。
`installer-logs/*.log` 保留安装步骤、错误、路径和堆栈。脱敏覆盖测试序列号的紧凑、
空格或连字符分组形式，以及 MSI 单独写出的 16 位主体和 8 位后缀。
工作流的清理步骤覆盖通常的失败/取消；runner 被强制终止时由托管 VM 的销毁收尾。

本机现有容器实测约 8.3 GiB，其中 SOLIDWORKS 目录约 7.2 GiB（仅用于容量估算，
不是 CI 峰值）。首轮 runner 提供约 39 GiB 空闲空间，旧的 45 GiB 预检门槛误挡安装，
现改为挂载方案下的 24 GiB。VFS `full` 使用稀疏文件，只缓存已读取区段，目标缓存
大小 8 GiB、最低剩余空间 4 GiB；这些是软目标，打开的 ISO 不能被逐出，不能当作硬上限。
`media.json` 记录安装期间最低空闲空间及 VFS 实际磁盘分配量，供后续调优。
安装完就解除挂载，不删除或修改 Google Drive 上的 ISO。

## 下载资产缓存

构建 job 使用独立的 `macsw-runtime-assets-v2` 身份：Wine/Mono/stdole/7zz、
Windows/macOS Python、pywin32、其他固定 wheels 的配置，以及抓取/构建脚本
和公开 Wine 补丁。SWCLI 源码提交、SWCLI 版本、App 发布号不参与；构建仍每次
将本次固定的 SWCLI 源码打包，不从此缓存恢复旧 App 或旧 SWCLI 包。
只有安装基底身份排除全部 `SWCLI_*`；下载资产仍包含这些 Python/pywin32 依赖。
两层都不以不完整的前缀 key 回退，不把缓存命中当作真实运行测试通过。

## 完整官方安装基底缓存

每个可见/隐藏模式启动前，CI 专用运行准备器都从**本次已校验的 App**重新部署
Windows Python/pywin32/SWCLI，随后逐文件比较 App 与 bottle 的路径和 SHA-256。
`runtime.json` 的 `swcli_deployments` 记录模式、文件数和部署摘要；缺失、额外、
过期文件或符号链接会在启动 daemon 前失败。官方基底缓存不能作为当前 SWCLI
版本的来源；每次完整替换也会去掉旧部署残留文件，不在共享门禁中途更新。

缓存整个官方已安装 Wine bottle，但必须在私有补丁/许可夹具注入前生成：

- 只复制 bottle，不包含宿主安装日志、ISO、rclone 配置、私有资源或托管 FlexNet。
- 删除容器内日志、dump、临时目录及非 C: 的本次运行映射；保留官方安装程序、
  Mono/COM/VC++、语言资源与注册表。假 SOLIDWORKS SN 经授权保留，不改写文本、
  十六进制 hive 或二进制安装状态，也不因出现此假 SN 拒绝缓存。
- 存在许可文件、rclone 配置或私有 FlexNet 时仍拒绝发布；必须在补丁夹具注入之前制作。
- 缓存格式为 v3，key 包含 macOS/架构、介质路径、Drive ISO 内容摘要、
  语言、Wine/Mono/stdole/7zz 版本、安装源码与假 SN 的指纹。
  工作流通过 `rclone lsjson --stat --hash` 获取 Drive 上的 ISO 内容摘要。
  若拿不到摘要，本次跳过安装缓存的读取和写入。恢复时逐文件核对
  SHA-256、文件权限、符号链接和 manifest，校验失败不启动容器，也不把坏缓存当作成功安装。
  Wine 构建脚本和公开 Wine 补丁也进入缓存 key，避免恢复由旧模块初始化的基底。
- SWCLI 源码、版本和独立 Python/pywin32 配置、App 发布号不再参与安装 key。
  快照只移除其副本中的 `drive_c/MacSW/Python311`，不修改安装后的活动 bottle；
  v3 校验拒绝包含此部署的缓存，也不回退旧 v2 key。运行前从当前 App 重新部署并核验。
  非 SWCLI 的未知新增配置仍保守参与身份；MacSWCore/安装入口源码也仍参与，
  不能因为某次看似只改 UI 就未经依赖分析删除安装依赖。首次 v3 运行须重新安装，
  随后的仅 SWCLI 更新可复用同一官方安装基底。
- `cache.json` 区分 `fresh-install` 与 `installed-base-cache`。缓存命中不是本次全新安装
  证明；`force_fresh_install=true` 忽略缓存并重新挂载介质完成整个安装链。
- 每次运行都重新下载、注入临时验证资源；不缓存补丁后的容器，不公开这些二进制。

恢复通过独立 `restore-base.py` 调用原有严格校验与复制逻辑，诊断修改不使安装缓存失效。
失败时仍停止运行，仅增加 `cache-restore-failure.json`：阶段、错误类别、磁盘余量、
OS errno，以及缺失/新增/变更数量和变更字段。样例路径仅保存 SHA-256，模式只保存数字；
不输出原始复制异常、注册表、链接目标或文件内容，也不将校验失败降为缓存未命中。
官方基底的 Actions 恢复步骤单独设置 `TAR_OPTIONS=--same-permissions`，让 GNU tar
保留归档权限，避免 runner 的 umask 改写它们；不修改 manifest，也不忽略权限差异。
参见 [GNU tar 权限恢复说明](https://www.gnu.org/software/tar/manual/html_node/Setting-Access-Permissions.html)。

禁用 PR 触发不能保证缓存只有维护者可读，不能缓存含有敏感内容的测试容器。
缓存的隔离副本和活动测试容器结束后都删除；只有通过隐私检查的官方基底留在 Actions cache。
参考 SWCLI Windows CI 的官方安装/私有夹具分层及缓存导出、恢复脚本。最新 Windows
工作流暂禁用安装快照，等待新 runner 的原生 COM/方程等价性验证；MacSW 按要求保留
整瓶缓存，但全新安装与缓存恢复必须分别验证，不能由快照完整性检查替代原生运行证明。

## 触发与验证边界

主线相关推送自动执行 Swift、Python、宿主相关 SWCLI 测试和脚本检查。仅修改 Markdown 不触发。
比较推送前后的完整差异。Wine 补丁目录、补丁工具、模块构建脚本、Makefile、共享配置脚本、
Wine 源码版本、校验值或部署目标变化时，额外在 SDK 26 编译 Rosetta 模块，
并在另一份干净源码应用 FEX 补丁。取不到基线时也执行这两项。单独递增 App 构建号不触发编译。
FEX 编译需要 SDK 27，留给包含 FEX 的构建。日常检查不产出可签名 App，不能替代真实验收。

在 Actions 中选择该工作流，勾选 `verify_solidworks`，确认 Drive 介质与夹具路径。
CLI 等效调用：

```bash
gh workflow run build-app.yml --repo YJBeetle/MacSW --ref master \
  -f verify_solidworks=true -f runtime_stage=install -f language=chinese-simplified
```

将 `runtime_stage` 改为 `full` 默认执行轻量可见冒烟，可作为同提交的签名构建输入。
需要隐藏完整诊断时追加 `-f runtime_profile=hidden-full`，不运行可见完整组，
也不影响其他轻量运行的签名／公证资格。需要软件渲染对照时追加 `-f runtime_renderer=software`。
首次安装或排查安装回归时可追加 `-f force_fresh_install=true`。

首轮 [run 37694344157](https://github.com/YJBeetle/MacSW/actions/runs/37694344157)
的真实安装、官方基底保存和夹具准备已经通过，VC++ 使用实际 Windows 日志路径后
不再出现退出码 86。该轮共享运行失败，且使用的是先前的 SWCLI 固定版本；
最新版本与 v2 缓存恢复仍需要各自的实际验证。
该轮 daemon 激活以 `REGDB_E_CLASSNOTREG` 失败，未进入共享建模；安装结束时的注册
校验通过不代表之后能完成 COM 激活。后续 CI 在夹具及启动准备后收集 64 位 ProgID/CLSID
查询，并在 daemon 日志保留 Wine OLE 错误/警告、异常、模块加载及时间戳，避免仅凭 HRESULT 猜原因。

[run 37697068522](https://github.com/YJBeetle/MacSW/actions/runs/37697068522)
再次完成真实安装、v2 官方基底保存和夹具准备，但首次 COM 激活失败，未进入建模。
64 位 ProgID/CLSID 校验成功；模块加载证据显示 `SLDWORKS.exe` 已启动，激活调用
约 30 秒后失败时它仍在初始化，没有证据支持“注册表丢失”或“程序已崩溃”的归因。
本轮移植 DockerSW 的公开 Wine `0007-combase-wait-solidworks-registration.patch`，
从同版 Wine 11.16 源码构建 x64 `combase.dll`，包内清单校验补丁和模块 SHA-256。
补丁仅针对 SOLIDWORKS CLSID：默认等待 300 秒，可经 `WINE_SOLIDWORKS_STARTUP_TIMEOUT`
设置 1–3600 秒（小数向上取整），无效值退回原有 30 秒；其他 CLSID 不变。
首次接线时 CI 设置 150 秒，低于当时的 daemon 180 秒及外层 210 秒期限；
当前低性能机器预算分别为 240／300／330 秒，见“托管机器的时间预算”。
这是同一次激活内等待类工厂，不是重新启动、附着既有实例或重试 CAD 原生操作。
同时移除海量 OLE trace，保留错误/警告和其他诊断，降低诊断自身对启动耗时的影响。
延长等待能否解决实际启动、夹具校验及新基底恢复是否通过，仍需后续云端证据；
不能将这个 HRESULT 的所有原因一概视为超时。

[run 37700624906](https://github.com/YJBeetle/MacSW/actions/runs/37700624906)
通过新增 Wine 模块的编译/打包校验、全新安装、新基底保存和全部 5 个程序夹具文件的
逐字节校验（25,598,208 字节）。daemon 在约 64 秒后获得自有 COM 主机 PID 472，
证明首次激活已超过原有 30 秒上限并成功；但未到就绪阶段，最终报 `WorkerStartupTimeout`，
没有进入共享建模。日志中空地址崩溃属于 `sldProcMon.exe`，不能当作 SOLIDWORKS 主进程
崩溃或断言它就是就绪阻塞的原因。下一轮在隔离容器复用已有禁用监视器设置，并补充
VC++ 文件诊断；不禁用 CAD 功能、不重试实例、也不更改 `StartupProcessCompleted` 就绪要求。
`runtime.json` 的 `host_acquisitions` 仅证明获得 COM 实例，`hosts` 才记录通过就绪检查的宿主。

[run 37704206894](https://github.com/YJBeetle/MacSW/actions/runs/37704206894)
通过新增运行准备入口的测试、编译和签名，并命中同一官方基底缓存；但随后校验/复制
失败，夹具和 daemon 都未执行。这轮原有错误屏障没有提供具体原因，因此尚不能归因于
缓存损坏、文件权限或磁盘空间。下一轮保留相同快照和校验，增加失败诊断后再判断。
[run 37705488521](https://github.com/YJBeetle/MacSW/actions/runs/37705488521)
收集到缓存恢复失败的具体证据：25,032 个条目没有缺失、新增、内容哈希或链接变更，
仅 648 个文件的权限不同，样例由 `0666` 变为 `0644`；未创建活动容器，仍有
27,296,321,536 字节空闲。GNU tar 的非 root 默认解包会应用 umask，与该变化吻合。
修正仅限解包时保留归档权限，复用相同缓存；实际恢复与启动是否通过仍待云端验证。

[run 37706684327](https://github.com/YJBeetle/MacSW/actions/runs/37706684327)
通过云端测试/构建、同一 v2 基底的完整校验及隔离复制、全部程序夹具校验和运行准备。
可见模式获得并通过就绪检查的自有宿主 PID 为 488，版本 `33.5.0`，简体中文，
`shared_interactive=false`；没有附着外部实例。Mono 绑定到实际 M: 路径，监视器状态为
`disabled`。宿主准备前后 VC++ 文件没有变化，但 `msvcp140`、`msvcp140_2`、
`vcruntime140_1` 仍带 Wine builtin 标记；不能仅凭这一现象将后续超时归因于 VC++。

共享建模在同一实例中通过文档创建、租约/版本冲突拒绝、front 矩形、拉伸及原生测量、
圆草图观察、切除和重复使用已吸收草图的 `SketchUnavailable` 预期拒绝。
紧接着的 top 矩形创建超过 120,000 ms，返回 `WorkerTimeout`，SWCLI 终止 worker 和
自有宿主。该原生调用具体阻塞在哪个 COM 方法，目前证据不足，不能宣称是状态污染
或宿主库导致。失败后的共享清理又收到 `WorkerStartupError`，这是后续清理错误，
不能取代首个超时；没有通过重启继续测试。尺寸入口和隐藏模式没有执行，完整运行仍失败。
隔离资源清理和脱敏证据上传均成功。

后续需要 SWCLI 原生操作阶段/调用级超时证据以定位阻塞；不修改共享断言、不调大
操作超时或重跑同一原生失败制造通过。当时因授权边界暂停了上游调查，现已按维护者
授权继续统一排查，见上面的诊断版本与调查记录。缓存恢复和可见启动已获得实际证据，但最新宿主准备
下的全新安装运行、连续建模/尺寸以及隐藏模式仍未完成证明。

现按维护者要求从 `64e97eb` 同步到上游 main 的 `86c52f2`，包括 `e8f78a5` 的协议
续租上下文修复，以及 `e164b50` 在原生 `FeatureCut4` 失败时用 `SetPickMode` 结束
未完成命令的清理修复。后者不重试切除，也保留原始失败。MacSW 上述失败序列中的
重复切除被 `SketchUnavailable` 前置拒绝，尚未调用 `FeatureCut4`，因此不能仅凭
更新就宣称该超时已解决。上游 Windows/隐藏 Wine 的成功也不等于 MacSW 通过。
该次同步由 master push 的现有 CI 验证。由于版本配置进入安装缓存身份，
此更新会使用新 key 并走全新安装链，不额外发起重复运行。
工作流接线与离线测试不能证明实际安装、COM 激活或连续建模已通过。

## Toolbox 重装卡顿诊断

每轮安装单独生成 `toolbox-<engine>-<operation>.log`。进入本轮 Toolbox 阶段后，
约每 15 秒记录更新器 CPU、RSS、数据库和索引状态、已观察到的匿名零件编号及
`updates/UpdateLog.txt` 的固定阶段标记。短时间内完成时可能没有采样记录。
仅将持有本容器安装日志的安装器直属 Wine 子进程视为更新器。
约 3、6、15 分钟仍未完成时，对更新器采样，尚未定位它时采样安装助手。
只保留白名单调用栈摘要，不上传路径、命令行、原始调用栈或更新器的内部日志。
采样失败不改变安装结果，安装外层时限仍为 6,900 秒。
