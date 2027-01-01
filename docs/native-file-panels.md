# macOS 原生打开与保存面板

Wine 补丁 `0017-comdlg32-native-file-panels.patch` 将文件选择交给临时 AppKit
助手 `MacSWFilePanel.app`。每次面板启动一个子进程，结束后退出，无常驻守护程序，
也不依赖 MacSW 主程序转发请求。Wine 继续负责 Windows 路径转换、对话框返回值、
SOLIDWORKS 事件回调和实际文件读写。

`MACSW_NATIVE_FILE_PANEL` 指向包内助手。两端通过带版本和序号的临时二进制文件
交换路径、格式与控件状态，不执行 shell 或 AppleScript。Wine DLL 变化需要重启
SOLIDWORKS；助手可在下一次面板启动时使用更新后的二进制。

## SOLIDWORKS 专用控件

桥接读取实际的 `IFileDialogCustomize` 控件和状态，原生面板显示格式、按钮、
单选框、复选框、文本及下拉选项。用户操作送回原始回调后，再刷新控件。
“选项…”等按钮临时隐藏面板，待 SOLIDWORKS 子窗口结束后恢复。
普通文件选择没有时限。仅发出控件回调后，助手最多等 5 分钟，包含操作“选项…”的时间。
若应答文件写入失败、调用方退出或等待超时，本次选择按取消处理。

打开按钮的“以只读打开”等选项保留原始项目 ID，由 SOLIDWORKS 执行实际操作。
文件格式来自应用提供的过滤器，不另设 CAD 扩展名白名单。打开面板按大小写不敏感
的文件名模式筛选，支持分号列表、`*`、`?`、CATIA 的 `.CATProduct` 和 Creo 的
`*.prt.*`。保存面板保留格式回调，仅使用具体扩展名补全文件名，不把通配符写进文件名。

文件格式下拉框不等同于 Windows 窗口中额外的“快速过滤器”图标；后者尚未实现。

## 自动检查与真实验收

- `scripts/test_native_file_panel_filters.sh` 直接测试过滤、扩展名解析、回调序号、超时和取消。
- `scripts/diagnostics/verify_native_file_panels.py` 使用 x64 / x86 Wine 探针和捕获的
  面板响应验证 ABI、返回路径及回调，包括应答写入失败和 ANSI 缓冲区按返回字节数重试。
  这类响应不证明 AppKit 的可见交互。
- 构建 CI 归档 `MacSW-native-file-panels` 证据，正式签名仍由独立签发工作流执行。

2026-10-30 在本机临时运行时、实际 SOLIDWORKS 2025 中完成以下验收：

1. 用户从原生打开面板选择“以只读打开”；COM 读回 `IsOpenedReadOnly = true`。
2. 原生面板另存为 `原生保存验收.SLDPRT`，关闭后重开成功，错误与警告均为 0。
3. 同名覆盖成功，文件大小及修改时间更新。
4. 原生面板导出 STEP AP214；文件头为 AP214，用户从界面重开后可显示模型。
   自动 `OpenDoc6` / `LoadFile4` 导入在这次实例中失败，未据此宣称 API 导入通过。
5. 在临时零件中建立 `MacSW_Export_Coord`，用户在面板选择此输出坐标系并导出。
   原点为 `(5.45, 0, -7.349668926783947) mm`；与默认坐标系导出对比，127 个
   STEP 点全部符合预期反向平移，最大最近点误差约 `9e-15 mm`。

这些结果针对临时构建与该验收零件；不替代正式签名包验收，也不表示所有导入格式、
装配体引用或保存版本组合均已验证。临时文件位于 `/private/tmp/MacSW 原生保存验证`。

## Wine 11.21 正式容器复测（2026-11-06）

在 `/Applications/MacSW.app` 的本地测试构建和默认正式容器中，x64/x86 ABI 24/24 通过后，用户另行完成真实交互：原生面板只读打开（COM 读回 true）、中文文件名保存及同名覆盖、重开错误/警告0、STEP AP214 格式与“选项…”按钮及实际导出。导出文件检查为 `AUTOMOTIVE_DESIGN`、含1个实体 BREP。

这轮没有重测指定坐标系导出的数值偏移；此前 2026-10-30 的结果不冒充新 Wine 的这一项验收。完整版本、临时签名和发布边界见 [Wine 11.21 集成记录](wine-11.21-experiment.md)。

## Wine 11.23 打开面板前误报文件不存在

MacSW 0.4.1 FEX 上，SOLIDWORKS 通过「文件 → 打开」进入的隐藏 Wine
打开对话框，在原生助手显示前弹出 `File does not exist`。现场读取到文件名框为
`*.*`，类型为「所有文件」。线程栈显示文件夹切换通知期间再次提交了 IDOK，
`on_default_action` 校验的路径为
`::{20d04fe0-3aea-1069-a2d8-08002b30309d}\*.*.SLDPRT`。
“此电脑”是虚拟文件夹，Wine 把筛选符当成文件名并追加了默认扩展名。

共享补丁 0017 在原生打开对话框中先识别单项、不带路径的通配筛选符，
更新筛选并保持对话框打开。保存、显式路径、多文件、指定 FOS_NOVALIDATE
及普通文件名沿用原流程。

用 `make virtual-filter-probe` 构建，在独立 Wine 前缀中运行
`build/native/wine_virtual_filter_probe.exe`。探针在 OnFolderChange 中模拟提交，
只处理自身线程的提示框，随后主动取消，不打开文档。英文消息环境下应依次看到
`*.*`、`*.SLDPRT`、`missing-file.SLDPRT` 的 errors 为 0、0、1，
三个 submitted 均为 1，返回 800704c7 表示按计划取消。非预期提示或进入
OnFileOk 均判失败。此测试覆盖原生助手启动前的事件处理，未覆盖实际选件和读取。

本机 x64 探针实测，0.4.1 FEX 原 DLL 为 1、1、1，修复后 FEX 和 Rosetta
分别为 0、0、1。两组修复版使用临时构建和独立前缀，仍需新包重启 SW 后验证
实际菜单、选择零件和取消操作。
