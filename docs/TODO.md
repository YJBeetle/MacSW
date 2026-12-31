# 项目待办

## v0.4.1 稳定性维护

- [x] 合入签名验收精准补跑和 SOLIDWORKS 协调退出。
- [x] Rosetta 升级前识别旧版 ARM64 Mono。隔离副本使用 0.3.2 真实引擎、新版升级脚本和 0.4.0 签名运行时验证，SW 33.5.0 只读开件、关闭均成功。
- [x] 保留 SWCLI 启动准备阶段错误，避免 Wine 日志混入注册表值和启动响应。
- [ ] 使用 0.4.1 build 29 独立签名包跑五轮验收及隐藏模式，验证升级、退出与启动错误提示。

## v0.3.3 双运行时过渡版

- [x] 准备[发行说明](releases/v0.3.3.md)和构建 27。继续提供一个双运行时 App，默认 Rosetta。
- [x] 接入 FEX 原容器重装、Mono 释放保护、文档窗口按钮悬停和资源监视器启用偏好。
- [x] 内置 SWCLI 0.5.0，默认仅跑宿主集成测试。发布时校验 SWCLI 上游凭据，保留 MacSW 真实 CAD 验收。
- [x] [独立预览 #61](https://github.com/YJBeetle/MacSW/actions/runs/50675694714)通过 FEX 原容器重装及重装后真实 CAD、导出、Toolbox 和退出。
- [x] [构建 #342](https://github.com/YJBeetle/MacSW/actions/runs/50672346237)、[双运行时签名 #62](https://github.com/YJBeetle/MacSW/actions/runs/50740715490)、[隐藏验收 #3](https://github.com/YJBeetle/MacSW/actions/runs/50764511115) 和[发布 #63](https://github.com/YJBeetle/MacSW/actions/runs/50773742067)通过。公开 ZIP 与签名包摘要相同，三个更新文件逐字节一致。
- [x] 用隔离副本验证 v0.3.2 → v0.3.3，分别检查 Rosetta、FEX 容器升级后的运行时、SWCLI 客户端和后端版本、启动及开档。过渡版三个更新地址应提供同一份签名更新。

## v0.4.0 首次拆包

- [x] 两份独立包的 SWCLI 依赖锁定至 0.6.1。

- [x] 接入两个 Sparkle 更新地址、独立包手动发布检查和双向容器迁移。见[发行顺序](direct-distribution.md#独立包发行顺序)。
- [x] 固定 [v0.3.3](https://github.com/YJBeetle/MacSW/releases/tag/v0.3.3) 和公开更新文件摘要，核验过渡包地址、大小和两个渠道的构建号。
- [x] 使用签名包验证旧版经由过渡版分别升级至 Rosetta 和 FEX 独立包，迁移未完成时不得选错包。
- [x] 首次拆包完整验收两份独立签名包的真实 CAD、Toolbox、FEX 冷装和保留数据重装、双向迁移及隐藏模式。交叉切换限定在 macOS 27。

[签名 #87](https://github.com/YJBeetle/MacSW/actions/runs/52641538195)、[隐藏验收 #6](https://github.com/YJBeetle/MacSW/actions/runs/52868813174) 和[发布 #89](https://github.com/YJBeetle/MacSW/actions/runs/52961449455) 均通过。本机按更新源校验签名并替换 ZIP 中的 App，在两种隔离容器中验证升级、开件和关闭。未操作 Sparkle 图形界面。

## 拆包后的验收优化

- [x] 设置页区分安装包和容器运行时，引导双向迁移及中断恢复。已准备[下载与迁移指引](releases/v0.4.0.md)。
- [x] 签名工作流和发布器共用[分级策略](direct-distribution.md#拆包后的验收分级)，保留双向迁移。已离线验证拒绝缺失、部分跳过及跨提交的记录。
- [ ] 首次拆包公开后，用真实发布凭据验证后续低风险补丁版的三轮路径，并核对发布记录中的 verified_profiles。

## 后续诊断与兼容性

历史记录见[原生建模 CI 调查](native-modeling-investigation.md)。诊断套件与正式发行验收分开。

- [ ] 定位隐藏 CAD 诊断中的原生超时/关闭异常与软件渲染内存问题；不作为签名／公证门禁。
- [x] v0.2.4 的全新安装和官方基底缓存恢复都通过了可见和隐藏软件 OpenGL 冒烟。候选 CI 从安装介质全新安装，标签 CI 校验缓存并复制到隔离容器。见 [候选 CI](https://github.com/YJBeetle/MacSW/actions/runs/46870468387) 和 [标签 CI](https://github.com/YJBeetle/MacSW/actions/runs/46890620528)。
- [x] App 升级时同步既有 bottle 中的 Windows SWCLI backend：App 启动及 Windows CLI 入口共用清单校验、占用保护和可恢复的整体替换；验证不只检查 macOS client 版本。见 [升级记录](native-modeling-investigation.md#既有容器的-swcli-backend-升级2026-10-10)。
- [x] 独立实现 Wine 运行时升级与既有容器迁移：文件身份预检、用户确认、停容器、旧 App 与完整容器备份、wineboot、Mono/RegAsm 重新绑定、依赖回归、失败恢复及主动回退；不与 SWCLI backend 同步混为一项。见 [升级与恢复](app-wine11-migration.md#既有容器的运行时升级与恢复2026-10-10)。
- [ ] 使用下一次真实 Wine / Mono 版本升级验证完整安装、COM 激活、连续建模、保存与重开；当前跨补丁和 App 位置迁移验证不替代这一项。

## 官方安装后的待核查项

- [x] 移除旧安装向导中“选择路径但未明确执行”的组件/许可维护入口。App 不再提供替换 SOLIDWORKS 官方文件的能力；托管 FlexNet 改为设置页显式安装，并复制到固定的 `C:\\opt\\FlexNet` 后运行。
- [x] 处理官方安装末尾的 32 位托管注册路径。修复 Wine-Mono x86 native thunk，并在安装阶段使用解释器模式后，官方安装向导已正常完成。见 [验证记录](regasm-validation.md)。
- [x] 核查正式单容器的许可证服务。`lmgrd`、`SW_D` 日志及 25734 监听均已确认，SOLIDWORKS 主界面可启动。
- [x] 进程清单按实际 `WINEPREFIX` 区分主容器与隔离实例，不再仅凭同名 SOLIDWORKS 或共享 Wine 路径认定归属。兼容参数区的 NUL 填充及路径别名；环境不可读时仍保守阻止删除。双进程实测不创建 Wine 容器。
- [ ] 完成剩余 GUI 验证。
  - [x] 新建 Part 后 FeatureManager 避让：已由 `winemac.drv` 原生图层裁剪修复。
  - [x] 清除 Login Manager 隐藏模态循环：安装 Login Manager 并完成托管 COM 注册后，缺失提示不再创建，一级/二级菜单和轮盘不再被 `TaskDialogIndirect` 消息循环整体阻塞。
  - [x] 修复 SOLIDWORKS 的同窗口鼠标捕获重入：`win32u` 在显式启用 `WINE_NOCAPTURERESEND` 时不再向重复取得自身捕获的窗口发送 `WM_CAPTURECHANGED`。同一二进制开关前后 A/B 验证表明，PropertyManager 左上角确认按钮由释放后仍捕获、状态 `0x0c`，恢复为释放捕获、状态 `0x00` 并执行命令。见 [调查记录](login-manager-ui.md)。
  - [x] 修复硬件加速视口的前缓冲刷新：`winemac.drv` 不再把前缓冲 `glFlush`/`glFinish` 当作双缓冲交换。补丁版已验证空白画布连续点击和窗口失焦不再使模型消失，边线橙色预选可持续显示。见 [调查记录](opengl-front-buffer.md)。
  - [x] 修复中文输入状态下模型视图空格快捷键失效：`winemac.drv` 仅在 SOLIDWORKS 图形视图空闲且无组合文字时保留原始 `VK_SPACE`，文字框选词仍走输入法。见 [调查记录](solidworks-space-ime.md)。
  - [ ] 继续覆盖 PropertyManager、草图、拉伸、旋转、保存和重开；创建/编辑拉伸的左上角确认按钮及模型保存已经通过本轮回归。
  - [x] 修复鼠标手势轮盘的黑色背景。SW 实际通过屏幕 `BitBlt` 保存背景，而不是分层透明窗口；补齐 Mac 驱动的桌面取图后，隔离实例的圆环外侧与中心已正常。见 [调查与验证](mouse-gesture-background.md)。
  - [x] 统一 Part 文档窗口的五个标题按钮风格：新容器启用 Wine 主题，文档标题按钮使用统一宽度、渐变和命中范围。见 [调查记录](caption-button-theme.md)。
  - [ ] 其他字体兼容性。
  - [x] 修复 Toolbox 标准件部署不完整：MSI 忽略更新工具的 WPF 启动失败；在主题库补齐后独立运行默认 Mono 模式的官方工具，验证索引及所选标准模型。主容器已补齐 19 套标准、1,818 个零件，插件加载与 GB 螺栓实体打开通过。见 [调查记录](toolbox-deployment.md)。
  - [x] Toolbox GUI 配置／保存验收：正式 BTLS-enabled Mono 与 MSXML 已构建、打包并通过全新独立容器三个原生探针，主 App／容器已更新。用户确认正式主实例新规格绿色对勾正常；随后五个组件保存／重开、配置及实体几何核验通过（只读警告码 2），主 Toolbox 路径恢复，原始标准件全库哈希不变。见 [GUI 证据与边界](toolbox-deployment.md#gui-配置确认与-ccw-原型2026-10-10)。
  - [x] 关闭 Toolbox 连续插入时 Esc 无效的调查：2026-10-11 用户实测插入螺栓时 Esc 已有效，并决定将此前现象视为偶发、不再继续调查；未确定原因，不归因于 CCW 修复。
- [x] 修复 macOS 显示器热插拔的 Wine 显示变更通知和 Cocoa 坐标缓存刷新。
  - 真实三屏拔下/接回中，候选诊断窗口收到通知，用户确认位置与最大化正常。见 [验证记录](display-hotplug.md)。
- [ ] 验收显示器主屏切换、缩放切换及 SOLIDWORKS 专用模态窗口的重新定位。
- [x] 解耦 MacSW Builder 和正式运行路径与固定的 SOLIDWORKS 大版本。
  - App 版本和 Wine 运行时版本独立管理；SOLIDWORKS 版本不参与 Builder 配置，验证结果统一记录在 [兼容性报告](compatibility.md)。
  - 面向特定版本的诊断脚本和历史验证文档继续保留，但不进入正式运行路径。
- [x] 将 SOLIDWORKS Login Manager 安装与托管 COM 注册修复接入 App。
  - Builder 从固定版本、固定校验值的微软 NuGet 包提取 `stdole.dll`，并从固定 Wine-Mono prerelease 获取匹配的 `mscorlib.dll` 与 x86/x64 托管 RegAsm；App 在共享组件目录放置依赖并安装已校验的注册入口。
  - App 在 SOLIDWORKS 主 MSI 前静默安装 `swloginmgr/SOLIDWORKS Login Manager.msi`，保留独立详细日志；修复后的 Wine-Mono 完成 `sldLoginManager.dll` 托管 COM 注册。
  - 2026-09-13 使用重新打包的 App 清理旧 bottle 并执行干净安装端到端回归：新 bottle 生成了 Login Manager 的 CLSID、`mscoree.dll` 承载项与真实 CodeBase，SOLIDWORKS 启动时不再出现 Login Manager 缺失弹窗，可排除此前手工注册残留。
  - `EnableSldLoginManager=0` 和 `SW_Login_Disable=True` 均不能绕过组件检查。旧 UI 守护程序曾隐藏致命对话框，造成模态循环持续阻塞；现已移除该程序。见 [调查记录](login-manager-ui.md)。

## 构建系统迁移

- [x] 使用 SwiftPM 管理 Swift 模块、启动程序和 XCTest。
- [x] 使用顶层 Makefile 统一编排依赖获取、构建、打包、校验和 CI 归档。
- [x] 将 App、Wine、Wine-Mono、7-Zip 版本及依赖校验值集中到单一配置文件。
- [x] 保留小型 Shell 脚本负责 Wine/7zz 下载、校验、缓存与嵌入，避免每次修改 UI 都重新编译 Wine。
- [x] 将官方 `stdole` NuGet 包作为构建时依赖下载、校验并嵌入 App，不在仓库提交 DLL。
- [x] 将 SwiftUI 重构为菜单栏启动器、独立 Bootstrap 窗口和设置窗口；Core 服务与视图分 target，增加标准本地 Run 动作。
- [ ] 使用全新容器回归新的可取消 Bootstrap、文本/.reg 序列号预载、安装完成后自动启动，以及托管 FlexNet 的安装/卸载与多服务器合并。
- [x] Developer ID 签名、Apple 公证和签名包在 macOS 15 上初始化全新容器均已通过。见 [v0.2.4 签发 CI](https://github.com/YJBeetle/MacSW/actions/runs/46908433589)。
- [x] GitHub Actions 已验证缓存命中和构建归档。v0.2.4 发布时已完成 latest 切换，六个附件均通过匿名下载校验。见 [标签 CI](https://github.com/YJBeetle/MacSW/actions/runs/46890620528) 和 [发布 CI](https://github.com/YJBeetle/MacSW/actions/runs/46916129936)。

最终仍只交付独立 `MacSW.app`，固定使用单容器，不引入用户运行时对源码目录或外部脚本的依赖。
