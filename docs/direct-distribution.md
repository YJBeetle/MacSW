# Developer ID Direct Distribution

0.4.0 起按[独立包发行顺序](#独立包发行顺序)操作。安装和回迁请看[下载与迁移指引](releases/v0.4.0.md)。

## GitHub 自动更新

MacSW 使用固定校验和的 Sparkle 2.10.0 官方 SPM 二进制框架。菜单栏和设置页
提供“检查更新”，默认定期检查、允许用户关闭；不启用无人值守安装或系统画像
上传。稳定入口为 `https://github.com/YJBeetle/MacSW/releases/latest/download/appcast.xml`。
从 0.4.0 起，该入口保留 0.3.3 过渡版，两个独立包分别使用同一目录下的
`appcast-rosetta.xml` 和 `appcast-fex.xml`。草稿、预发布版不应设为 latest。

第一次接入需手动安装含更新器的版本；已发布的 0.1.2 不会自动获得更新器。
`CFBundleVersion` 必须逐次递增，不用公开版本字符串代替构建序号比较。

### 一次性更新密钥

更新 EdDSA 密钥与 Apple Developer ID 证书／公证凭据不同，不能互相替代。
使用依赖解析后的官方工具生成专用密钥（会保存到本机登录钥匙串）：

```sh
build/swift/artifacts/bootstrap/Sparkle/bin/generate_keys --account MacSW
build/swift/artifacts/bootstrap/Sparkle/bin/generate_keys --account MacSW -p
```

将输出的公开 Base64 公钥填入 `config/sparkle-public-key.txt` 并随源码提交。
用同一工具 `--account MacSW -x <私有文件路径>` 导出私钥，仅将文件中的 Base64
内容设置为 `macsw-release` Environment Secret `SPARKLE_PRIVATE_KEY`，然后安全
保管或移除导出文件。不要再对导出的 Base64 文本进行一次 Base64 编码。
CI 仅接受新格式的 32 字节 seed，旧密钥不可不经转换直接复用。不得把私钥
贴到聊天、写入仓库、公开产物或日志；本机钥匙串保留恢复副本。

空公钥仅供开发构建使用，更新器不启动；正式签名验证拒绝空公钥、未知 feed
或无人值守安装策略。不能用占位公钥先发版，否则已安装版本无法验证将来的包。

### 发布顺序及校验

`sign-app.yml` 在生成最终签名、Accepted 公证并 staple 的 ZIP 后，执行
`scripts/ci/update-feed.py`：从密封 App 读取公钥，用 CryptoKit 核对私钥对应的
公钥，再使用校验和固定的 Sparkle `sign_update` 对最终 ZIP 签名。私钥通过
stdin 传递，不在命令参数或临时文件中保存。更新 feed 记录构建号、展示版本、
最低 macOS 版本、完整包长度、EdDSA 签名和不可变的 GitHub 标签下载地址。
源包、公钥或构建配置变化都必须重新构建／公证，不能修改已密封的 App。

更新窗口的正文来自签发源码中 `docs/releases/v<版本>.md`，按密封 App 的
展示版本选择；缺少或空白说明会阻止生成 feed。使用 Sparkle 2.10.0 的原生 Markdown
说明格式（`description sparkle:format="markdown"`），保留正文中的标题、列表、
粗体、行内代码与链接，末尾补充对应 GitHub Release 的链接，避免只显示裸链接。
更新窗口无需另行加载 GitHub 页面。此处只生成 feed，不改动最终签名 ZIP。
参见 [Sparkle 内嵌发布说明](https://sparkle-project.org/documentation/publishing/#embedded-release-notes)。

旧版标准包的候选 artifact 增加 `appcast.xml`。签发和 macOS 15 初始化两个 job 都成功后，
才能将 App ZIP、`appcast.xml`、`release-info.zip`、Wine/Mono 源码及包含这些
附件的 `SHA256SUMS` 上传到 Release 草稿；核验齐备后才公开并设为 latest。
不单独覆盖当前 latest 的 feed 指向尚未公开或尚未通过签发的新版。
CI 四份原始 JSON 和 ZIP `.sha256` 仍保留，仅公开 Release 的 JSON 合并显示。

### CI 发布与原包校验

以下自动发布仅适用于旧版布局。独立包须手动补测并提交发布。

`publish-release.yml` 在签名工作流成功结束后自动运行，也支持手动传入
`signing_run_id` 补发已有候选。发布在 Ubuntu runner 中完成，本机无需下载、
解包或上传大文件；不需要 Apple／Sparkle 私钥，只有此发布 job 使用
`contents: write` 创建标签和 Release，其他工作流权限不变。

发布脚本检查签名、公证、macOS 15 初始化、原始构建运行及其来源。tag 自动链路
还要求成功的无秘密 verify-source job 和两档真实 runtime 证明。两种入口均核对
GitHub artifact 摘要、最终包 SHA-256、版本和 Ed25519 更新签名。手动签发后仅允许
新增发布脚本／工作流／对应测试／发布说明；tag 链路始终读取已验证 tag 本身的
配置、公钥、说明和固定 SWCLI 计划，master 之后推进不会把旧原包标为新版本。
因此接入发布自动化时可以使用已验收的原包，而不能拿旧包发布新功能。

先创建草稿并上传六个附件，核对 GitHub 返回的附件大小和摘要，再公开但
暂不设 latest。CI 匿名流式下载核对所有公开附件后才设为 latest，并上传
精简的 `MacSW-publication-receipt`；不会重新打包 App ZIP。相同标签必须指向
同一提交；重跑可补齐同一草稿缺少的附件，拒绝覆盖不匹配附件或移动标签。
`release-info.zip` 固定时间戳与成员顺序，保证同一候选重跑时内容一致。

### 安装前保护与验证边界

更新替换整个 App（含 Wine／Mono），不删除外部 bottle 或文档。安装／迁移／
服务操作进行时不开始检查更新；更新触发退出时重新读取真实进程清单，清单
读取失败也拒绝继续。若 SW、CLI 或任何非已知基础服务仍在运行，提示先保存
并正常退出，不为了更新强杀。只剩 wineserver 与托管 FlexNet 时才沿用已有
收尾流程停止服务并确认容器退出。安装后启动仍走既有 Wine 身份和迁移检查，
不绕过原地升级风险确认。保护覆盖立即安装和安装后退出的路径。

本地验证：Swift 206 项、Python 310 项（跳过 1）通过；真实 Sparkle 框架打包／
五个原生组件清单核验通过；测试密钥的实际签名、验签及篡改拒绝通过。
这些不代表生产密钥已配置，也不代表两版正式签名 App 之间的下载、退出、替换、
重启及迁移端到端验收通过。发布前仍需该项验证，不以单测或公证替代。

目标是 Mac App Store 之外的直接分发，而非 App Store 沙盒或商店上传。
`sign-app.yml` 可手动签发，或在版本 tag 构建通过后与运行时实测并行签发；它本身
生成 CI candidate，由后续发布工作流消费。不修改本机主 App 或主容器。

## 签发前的保护

先创建 GitHub Environment `macsw-release`，配置 required reviewers，且只
允许 `master` 部署。以下 Secrets 应放在该 Environment，不能提交到仓库、
贴到聊天、放入缓存或 artifact：

| Secret | 内容 |
| --- | --- |
| `SIGNING_CERTIFICATE_P12_BASE64` | 包含 Developer ID Application 证书和私钥的 P12，Base64 |
| `SIGNING_CERTIFICATE_PASSWORD` | P12 导出密码 |
| `NOTARY_API_KEY_BASE64` | 可选；App Store Connect **Team** API Key 的 P8，Base64，优先使用 |
| `NOTARY_APP_PASSWORD` | 未配置 API Key 时使用的 Apple Account App 专用密码，不是账户主密码 |

Environment Variables：`SIGNING_TEAM_ID`、`SIGNING_IDENTITY`（完整的
Developer ID Application 身份名）。使用 API Key 时另需 `NOTARY_KEY_ID`、
`NOTARY_ISSUER_ID`；只使用账户方式时不需要它们。
账户方式另需 `NOTARY_APPLE_ID`，可放 Secret 或 Variable（Secret 优先）；
Variable 不会自动掩码，介意邮箱出现在日志中就保留 Secret。
API Key 未配置时才使用账户方式；已配置但字段不完整或认证失败时直接报错，
不自动降级到其他账户。两种方式先验证并存入临时钥匙串，后续提交和查询
只引用该钥匙串内的 profile。Apple 账户需有对应开发者团队的公证权限；
Developer 角色即可，账户需开启双重认证后生成 App 专用密码。
参考 [Apple 公证认证](https://developer.apple.com/documentation/technotes/tn3147-migrating-to-the-latest-notarization-tool)。
登录 Xcode 账户不等于这些 CI 凭据已配置；证书不能替代公证凭据。
配置 Environment 保护后再存入 Secrets，导出私钥须由账号持有人确认。
参考 [GitHub 临时钥匙串流程](https://docs.github.com/en/actions/how-tos/deploy/deploy-to-third-party-platforms/sign-xcode-applications)。

旧版单运行时手动签发：同一个 master 提交先手动选择 `verify_solidworks=true`、
`runtime_stage=full`、`runtime_profile=visible-smoke` 完成 Build & Package。
普通 master push 不生成签名输入。必须通过 runtime job 的
`Lightweight visible SOLIDWORKS smoke` 步骤；缺失、失败、跳过或重复的 job／步骤
均拒绝。只构建或只安装成功不算通过。旧的单一可见 job 与新的命名 matrix job
都可被显式选作签名输入。手动 `hidden-full` 子集诊断不能代替可见签名前置条件。
可见冒烟保持 600 秒单请求、900 秒整轮保护和原始断言；隐藏全量保留为单独诊断。
再手动运行 Developer ID Direct Distribution，传入该 build run ID。
v0.2.3 起，自动 tag 发布要求同次构建通过可见冒烟和软件 OpenGL 的隐藏建模、保存、重开冒烟。
隐藏全量不再是新标签门槛，旧标签不会改写，也不能用诊断子集替代新门槛。
不接受其他提交、fork、PR、失败构建、仅安装验证或过期产物；核对服务端
artifact SHA-256 后才解开 App ZIP。仍未配置凭据时流程应失败，不退化为
ad-hoc 签名，不跳过公证。

用户明确授权快速发布时，可在手动签发中设 `skip_runtime_check=true`。
该选项默认关闭，只跳过安装／可见冒烟及整轮 run 成功的等待，仍要求唯一的
`Build & package` job 成功、可信 master 来源、同一提交及产物哈希。来源记录
中的 `runtime_verification.result` 标为 `skipped-by-manual-override`，不能据此
宣称运行冒烟通过；Release 说明也应披露此边界。正式签名、公证、票据和签名包
的原语／跨系统初始化校验不受此选项影响，后台安装测试可独立继续。
该 override 不能用于版本 tag 自动签发，也不能通过自动发布器的必须验收门禁。

## 版本 tag 自动发布

独立包布局禁止直接推标签发布。以下为旧版流程。先将 `APP_VERSION`、递增的 `APP_BUILD` 和对应源码合入 master，再推送
`v<APP_VERSION>`（例如 `v0.1.11`）。该 tag 表示发布意图，自动顺序为：

1. 无秘密政策 job 从可信 master 运行，检查仓库、tag／源码版本、精确 SHA 和
   master 可达祖先；未经验证的任意 tag 不得读取安装凭据。
2. 保留日常单元测试与 Build & package，并使用同轮原始 App，在独立 runner 上
   跑可见建模和样例打开验证，按 [运行时策略](runtime-ci.md) 加跑隐藏测试。
3. 首次请求标签构建时触发签发工作流。无签名凭据的 `verify-source` 等待 tag
   政策和构建通过，核对精确 tag SHA、App 身份及原 artifact 摘要。日常 master
   构建不触发签发。tag 路径禁止 `skip_runtime_check`。
4. 在 `macsw-release` 环境中复核 live tag，执行 Developer ID 签名、公证、staple
   和 Sparkle 签名。可从 Actions 下载 `MacSW-Developer-ID-candidate-preview`。
   此时验收可能失败，预览包不进入 Releases 或自动更新。macOS 15 新容器验证
   通过后，`accept-candidate` 等待同一次构建成功，复核该版本要求的全部测试步骤和报告，
   补全 provenance.json，保留已公证 ZIP 的原始字节。
5. 原发布器消费此签名 run 的原包，分别绑定 workflow 自身 SHA 与 payload 源 SHA，
   再核各项原始证据、tag 和 artifact 摘要。tag 路径读取源 tag 的配置、公钥、说明
   和 SWCLI gitlink 对应计划，允许 master 在耗时验收期间继续推进；不会读取
   最新 master 的版本标记旧包。手动入口仍保留原来的纯发布变更白名单。
6. 草稿补缺、冲突拒绝、Apple Accepted、公证票据、原始六资产及匿名下载验哈希
   仍按原流程执行，公开下载验证后才设置 latest。失败不重签、不覆盖资产或回滚。

`workflow_run` 后续流程只在默认分支存在这些工作流后生效；由另一个工作流的
`GITHUB_TOKEN` 创建的 tag 不会再触发 push 流程，自动创建 tag 的发布机器人需使用
合适的 GitHub App 身份。参见 [GitHub 触发规则](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)。
签发只监听 `workflow_run.requested`。v0.2.9 的一次构建触发了三次 `in_progress`，
其中两次完成签名，晚到的发布因更新源摘要不一致被拒绝。
[GitHub 不会为重跑发送 requested](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)。
如果原标签构建重跑通过，先核对该版本尚未发布且没有进行中的签发，再手动运行
Developer ID Direct Distribution，填写原 `build_run_id`、启用 `recover_tag`，
并保持 `skip_runtime_check=false`。不要移动或重推标签。

## 嵌套代码和签名顺序

`scripts/sign_app.py inventory --app <staging/MacSW.app>` 只读取包。
按实际 Mach-O 头识别 Wine `.so`、Python 扩展、dylib 和通用二进制；Windows
PE、脚本、普通资源由外层签名封装，不做苹果代码签名。内部相对符号链接
不会重复签；外部、绝对、损坏的链接以及未知可执行文件/嵌套代码包会拒绝。
`swcli` 脚本存放在 `Contents/Resources/SWCLI/bin/swcli`，原命令入口
`Contents/MacOS/swcli` 是指向它的包内相对符号链接。两处入口的运行时路径
解析保持一致；不单独给脚本签名或依赖扩展属性保存其签名。签名前 inventory
拒绝 MacOS 代码目录里的普通非 Mach-O 文件，新增本机可执行程序仍须审查策略。

Wine 混合运行时存放在 `Contents/Resources/Wine`，`Contents/Frameworks/wine`
保留为指向它的包内相对链接。Wine 内部目录、Mono/Gecko 版本名及 Vulkan
配置文件的相对位置不变，App、CLI、模块哈希和容器升级仍可使用原入口。
这避免 `icd.d` 等带点的数据目录在 Frameworks 中被误当作代码包。
inventory 扫描真实 Resources 目录，逐个签名并验证其中的 Mach-O；不跟随
目录链接重复签名，不放宽未知本机代码或库的允许范围。资源封装也覆盖
Windows PE 与数据；外层 `--deep` 校验不能替代上述逐个原生签名检查。

1. 所有原生库和 Python 扩展先签名，再签辅助可执行程序。
2. 更新 BuildManifest 的 `WineMacModuleSHA256`、`WineInputModuleSHA256`、
   `WineNtdllModuleSHA256`、`WineLoaderSHA256` 四个签名后实际文件哈希。
   不更改 PE/Mono/source 下载哈希，不放宽模块或 Windows Python 清单校验。
3. 最后签外层 App，严格核对 Developer ID、Team、时间戳、Hardened Runtime
   和精确的 entitlement 策略。签名不用 `--deep`，仅外层校验使用它。

Wine 两个 loader 需要运行未签名的 Windows PE / Mono JIT 机器码，因此候选
策略仅给这两个进程 `allow-unsigned-executable-memory`；不关闭 library
validation，也不给所有程序套同一份宽松权限。MacSW 主程序只保留启动终端
所需的 Apple Events 权限。wineserver、7zz、原生 Python 默认无例外权限。
具体适配仍以正式签名后的实测为准，不能把候选策略当成已验证结论。

macOS 15 上，允许匿名可执行内存不代表允许直接把未签名 PE 文件页设为
可执行。v0.1.0 初始正式包（build 1）可在全新容器中复现 `wineboot` 返回 53；详细日志是
`wineboot.exe` / `ntdll.dll` 的 `.text` 页执行权限设置失败，而非缺少目录。
`0015-ntdll-probe-executable-file-mappings.patch` 在 macOS 映射可执行 PE
节时提前请求执行权限，使 `mmap` 的 EACCES/EPERM 进入既有读取回退；私有
代码页改用匿名内存，保留最终节权限及共享可写映射语义。无需新增 JIT、
关闭代码页保护或关闭库验证权限。补丁、重编译的 `ntdll.so` 均纳入构建缓存、
打包及 BuildManifest 校验，不能只修改开发机上的运行时。

## 公证与最终 ZIP

使用临时钥匙串与 0600 的凭据文件，错误输出不打印密码或私钥。显式限定
`codesign` 可访问私钥；`finally` 清理，并有 `always()` 步骤兜底。任务取消
或主机被终止时仍依赖 GitHub hosted runner 的销毁，不使用自托管机器。
创建钥匙串前保存原用户搜索列表，将临时钥匙串加入列表但保留原有条目；
不改变默认钥匙串、信任设置或使用 `security import -A`。即使指定
`codesign --keychain`，证书链构建仍会查用户搜索列表。清理时先恢复并核验
原列表，再删除临时钥匙串；0600 的恢复记录仅留在私有凭据目录，支持
独立的 `always()` 清理重试，绝不上传。

签发先在指定临时钥匙串中匹配配置的 Developer ID 身份，要求唯一有效证书，
再以该证书指纹传给 `codesign`，避免名称查找差异；正式签名后仍严格核对 Team、
Developer ID、时间戳、Hardened Runtime 与 entitlement。
改动 App 前先编译一个最小原生可执行文件，用同一钥匙串和证书签名，
验证上述签名属性（无例外 entitlement）并执行。失败立即停止，不签 App、
不提交公证；日志区分编译、签名、验证和执行阶段，探针文件自动清理。
签发诊断只输出指定身份是否存在、有效签名身份数量，以及 `codesign` 的阶段、
包内相对目标、退出码和固定错误分类。原始 stderr、命令参数、证书／私钥及
密码不进入日志；未识别的签名错误明确记为 `unclassified`，不据此猜测原因。
清理额外文件时记录受限钥匙串文件名和不跟随链接的文件类型；未知文件名隐藏，
只额外允许由本次钥匙串 basename 精确推导的原生 `.fl…` 锁文件，
不允许任意 `.fl*`／sidecar 或符号链接，仍拒绝删除其他白名单外文件。
锁文件规则来自 [Apple Security 实现](https://github.com/apple-oss-distributions/Security/blob/main/OSX/libsecurity_filedb/lib/AtomicFile.cpp)。
Base64 继续要求单行，不增加多行兼容。

签名后验证 native Python 导入/libffi callback、7zz、隔离 Wine prefix 中
CCW、MSXML 和 x64 BTLS 原语。原语沿用现有测试，不包含延后的 x86 BTLS 调查。
Wine 初始化使用与安装器一致的 `interp` 环境及绝对路径
`C:\windows\system32\wineboot.exe -u`，要求全新容器中部署有效的系统 PE
文件，再实际执行 x64 / x86 `cmd.exe` 并匹配完成标记。初始化单项限时 240 秒，
其他原语仍是 120 秒；不能用裸命令经 Shell 回退的零退出码代替初始化成功。
再次验签，确认测试没有改动密封 App。公证只接受 `Accepted`，保存公证结果
和日志，给 App staple 票据、validate、验签、Gatekeeper assess，再重新打
最终 ZIP 和 SHA-256。ZIP 本身不 staple。
参考 [Apple 自定义公证流程](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow)。

Developer ID 签发和独立 SWCLI 更新使用 `macos-26` 镜像默认工具链。
签发后另在 `macos-15` runner 下载同一工作流产生的最终签名 ZIP，校验
SHA-256、Developer ID / Team / 权限及公证票据，执行上述 `--bootstrap-only`
回归后再验签。该 job 不接触签名或公证凭据，不安装 SOLIDWORKS，不修改密封包；
失败将使整个签发工作流失败。签发 runner 上的原语通过不替代跨系统初始化验证。

## 验证边界与后续

离线单测和只读 inventory 不证明正式签名可运行；原语测试也不等于完整
SOLIDWORKS GUI/CAD 门禁。独立包验收在带公证票据的签名 App 上运行真实
SOLIDWORKS 和 Toolbox，CI 辅助程序放在 App 外。隐藏建模补测使用对应的原始构建和
同轮辅助程序。两项都要通过才可发布，不能用未签名构建的测试结果代替签后验收。

`build-app.yml` 的版本 tag 入口只生产待验证原包和测试证据，不直接发布
未公证 ZIP。普通 build artifact 不能称作正式签名包；发布仅消费签发工作流全部
成功后的最终原始 ZIP。不覆盖已有版本的不匹配资产，不移动已存在的版本 tag。
公开发布时还要同时保留对应 Wine/Mono source archives，不能因为换了签名
ZIP 就丢掉现有开源运行时的源码分发。

## Native Python 与签名资源

内置 native Python 的所有运行入口必须显式传入 `-B`，避免导入时在 App 内生成
`__pycache__/*.pyc`，破坏资源签名。只设置 `PYTHONDONTWRITEBYTECODE` 不够：
隔离模式 `-I` 会忽略该环境变量，应使用 `-I -B`。

容器升级在调用当前 App 的 wineserver 和 Wine 前验证已有资源签名；不再归档
或执行旧 App。验证失败会停止，不应以清除隔离标志或关闭 Gatekeeper 绕过。
模块哈希检查与整包签名检查保持独立，以支持先签内层、更新清单、最后签外层的打包顺序。

## 原地升级策略（2026-10-26）

按用户选择，升级不再备份 App 或容器，也不提供自动回退。首次记录版本只写
小型身份记录；已有 format 1 记录仍可升级，旧 `app` 归档路径不再参与执行。
停机使用当前已验签 App 的 `wineserver -k/-w`：Wine 11.16 此路径仅对选定前缀
的 server 锁发信号／等待，不启动新 server 或运行 wineboot。

修改容器前持久化 format 2 原地升级记录；失败或中断后阻止普通启动。用户明确
确认后可重试同一版本／前缀的升级，或选择重装。不把部分更新说成已恢复旧版。
旧版遗留的备份和迁移记录不自动删除，也不自动执行其旧 App。

## 独立发布 SWCLI 更新

MacSW 的「设置 → 自动化 → SWCLI 独立更新」从 SWCLI 的公开正式 Release 下载纯 Python
wheel。独立更新沿用 App 内置的两个 Python 和已锁定的依赖。更新必须兼容当前
SWCLI 小版本系列、Python、pywin32 和 MCP 依赖。依赖或协议变化需要新的 MacSW 版本。

先核对 SWCLI 的客户端、Windows daemon 和 MCP 在目标 MacSW 上的兼容性。
随后从 MacSW 的 master 运行 **Publish independent SWCLI update**，输入已经公开的
SWCLI 版本号。工作流检查 tag、原始 wheel 的 SHA-256、发布 provenance 和两个平台的
依赖约束，再用现有更新密钥签名，发布到 MacSW 的 `swcli-updates` 分支。
这个分支提供签名清单，普通 MacSW Release 和 Sparkle appcast 仍用原有发布流程。

安装和恢复只在 SWCLI 命令、MCP 会话和容器后端停止时切换。设置页的「恢复内置版本」
使用同一套事务换回 App 随包版本。选择的版本记录在该 Wine 容器的托管运行时内，
同一个安装包同时供 macOS 客户端和容器 daemon 使用。

## 恢复未启动的标签签发（仅旧版布局）

若已成功的版本构建错过签发触发事件，可在 master 手动运行 sign-app.yml，
填写原标签构建的 build_run_id 并选择 recover_tag。只接受成功的标签 push，
禁止跳过运行时验证。当前策略复核原构建和报告，签名和公证使用原标签源码。
执行前先检查没有同版签发在运行，也没有已公开的同版 Release。

## 双架构运行时验收

`MACSW_RELEASE_WINE_FEX="true"` 由待验提交的 `config/versions.env` 决定。要先验证
master 候选，在 **Build & Package MacSW.app** 手动选 `include_wine_fex=true`。
仅准备完整签名预览时可同时选择 `signed_preview_build=true`，保持
`verify_solidworks=false` 和 `force_fresh_install=false`，只生成原包与 CI 工具。
构建成功仅代表可以签名。签后必须验证双运行时及回切，才能将待验记录替换为签后通过。
标签构建和已选择真实验收的手动构建保留安装检查。两种预览构建都保留
`runtime_stage=full` 和 `runtime_profile=visible-smoke`。用通过的构建运行 ID 启动
**Developer ID Direct Distribution**，选择 `preview_only=true` 并保持
`skip_runtime_check=false`。独立包另选 `standalone_preview=true`，两包分别保存在
`MacSW-Developer-ID-candidate-preview` 和 `MacSW-standalone-fex-preview`，验收记录在
`MacSW-signed-dual-runtime-evidence`。旧版双运行时包通过后生成
`MacSW-verified-distribution-preview`。两种预览都不会自动发布。

仓库变量 `MACSW_FEX_RUNNER` 应指向受信的 Apple 芯片 macOS 27 或更高版本 runner。
该 runner 需要可供可见 SOLIDWORKS 使用的登录桌面、Xcode 27 或更新的 macOS SDK、
Homebrew、可用的 Rosetta，以及至少 32 GiB 可用磁盘空间。它会使用现有私有运行时
测试数据并在 runner 临时目录安装 SOLIDWORKS。签发仍经 `macsw-release`，由其提供
`MACSW_FEX_PROFILE_BASE64`，内容为与 FEX loader 标识匹配的 Developer ID 描述文件。

旧版双运行时包的签后验收对同一份带公证票据的 ZIP 用 Rosetta 和 ARM64 Wine + FEX 各运行一轮真实
SOLIDWORKS。两轮都检查进程加载的模块、样件打开、建模、保存重开、STEP/STL
输出、关档和退出。随后切回 Rosetta，再验证启动、样件打开与退出。CI helper 放在
签名 App 外，最后再验签并核对原 ZIP 摘要。发布门禁要求这些报告与原签名 ZIP
的 SHA-256 一致。双架构候选可来自受信标签构建，或下文经过补测的预览。两条路径均要求 macOS 15 签后初始化通过。

## 复用已验收的双运行时预览

适用于本次版本策略要求 `visible-release` 和 `hidden-release` 的双运行时版本及独立包。
使用上文的双运行时和可见冒烟选项。默认的宿主测试即可用于发布，`full_swcli_tests` 仅供手动排查。发布器核对构建单测步骤和 SWCLI 正式版的标签、提交、发布凭据摘要及原生验收结果。
构建和签名预览都必须在同一 master 提交手动触发。构建、来源检查、签名与公证必须首轮成功。独立包仅允许下文规定的签后检查补跑。若构建失败，重新发起构建。若仅签名失败，可复用符合条件的首次构建，重新发起签名预览。保留原包、原构建、CI 辅助程序、
单测结果与签名验收记录，等全部验收通过后再操作。此路径不要手动推标签。

1. 在 master 运行 **Verify MacSW preview**，填写签名预览的 `signing_run_id`。
   只读预检验证签名、公证和实际双架构验收记录，使用签名包的可见测试覆盖可见建模。
   在隔离的 macOS runner 上使用该签名对应的原始构建与同轮辅助程序补跑软件 OpenGL
   隐藏建模、保存重开与清场。与标签路径相同，辅助程序仅部署到临时测试副本。
2. 补测工作流成功后，在同一 master 上运行 **Publish verified MacSW Release**。
   填写原签名预览 ID 和补测的 `preview_check_run_id`。仅填写预览 ID 会被拒绝。
   发布器重新核对原始提交、构建、测试、签名 ZIP、更新源和补测记录。只允许签名后变更
   发布器、发布工作流、补测工作流、发布器单测及本说明。版本、发布说明和 SWCLI 指针必须一致。
3. 没有标签时，发布器用工作流自带令牌创建指向签名源码的版本标签。已有轻量或附注标签时，
   预检要求它最终指向同一提交且没有同名 Release 或草稿。补测记录绑定原标签对象，
   发布时复核，拒绝移动或替换标签。发布器保留原始签名 ZIP 和 appcast，
   将补测来源写入 release-info.zip 和发布回执。标准版有六个附件，过渡版增加两个更新地址。每个附件均须通过匿名下载校验，再更新 latest。

独立包预览若缺少有效证据，请在 master 重新手动构建和签名，按上述步骤补测。只有仍支持标签发布的旧版布局可改用标签流程。
若标签或 Release 已存在，先核对其归属和状态，不要移动标签或覆盖附件。


### 签名前首个检查未分配到 runner

候选构建必须是首次运行。若首个轻量检查因 GitHub 无法分配 hosted runner 而取消，可以使用原始构建 URL 中的数字 ID 检查。只在已获授权的候选上执行第二条命令。

```sh
python3 scripts/ci/preview_build_recovery.py "$BUILD_RUN_ID"
python3 scripts/ci/preview_build_recovery.py "$BUILD_RUN_ID" --apply
```

- 标准预览使用 `include_wine_fex=true`、`signed_preview_build=true`，其余输入保持默认。工作流会标记为 `MacSW standalone preview build v1`。未标记的旧构建只能诊断。
- 轻量检查必须没有 runner 和执行步骤，其余四项必须全部跳过。只接受 GitHub 明确记录的容量错误。已有成功、排队、运行中或更新的同提交手动构建，已有签名请求，或者 master 已变化时，脚本拒绝派发。
- 使用一个调度端，每 16 分钟最多检查一次。执行后使用新的构建 ID 跟进签名。不要点击 Re-run，也不要对同一旧 ID 反复提交。脚本在本地 Git 公共目录写入 `macsw-preview-replacement-<ID>`，即使请求超时也保留。遇到网络错误先检查远端是否已收到请求。
- 若已有任何构建步骤执行，或签名阶段已开始，停止此流程。签后检查按下节处理。

### 独立包签后检查未分配到 runner

先使用本地已登录的 GitHub CLI 检查原签名预览。传入 Actions 地址中 `/runs/` 后的数字，不能传构建 ID 或界面上的序号。

```sh
python3 scripts/ci/preview_recovery.py "$SIGNING_RUN_ID"
# 核对缺项后，只请求一次补跑
python3 scripts/ci/preview_recovery.py "$SIGNING_RUN_ID" --apply
```

首条命令只读。第二条要求原工作流已经包含恢复检查且仍在 master 当前提交。仅缺一项时使用 GitHub 的[单项补跑接口](https://docs.github.com/en/rest/actions/workflow-runs#re-run-a-job-from-a-workflow-run)，两项都缺时使用同轮失败任务补跑。保留原签名运行 ID，等待任务完成后再执行隐藏验收。不要重跑所有任务。旧工作流不能通过新脚本追溯补跑。

- 仅接受启动检查或双运行时 CAD 检查已取消、无 runner、无已执行步骤，且 GitHub 注释明确指出未分配 hosted runner。人工取消、已开始后超时、测试失败都应先排查。
- 补跑前和发布前都检查历次任务。GitHub 会为复用记录分配新 ID，已成功任务的执行时间、runner、步骤和结果必须保持一致。签名产物必须来自同一提交、同一运行的首次签名时间段。历史不完整或产物过期时拒绝复用。
- 两个 ZIP 仍逐一校验摘要、签名及公证。CAD 和 Toolbox 证据、隐藏模式检查与发布前校验仍绑定原包。脚本不派发签名、隐藏验收或发布。

## 独立包发行顺序

1. 先以 `MACSW_RELEASE_LAYOUT="bridge"` 和 `MACSW_RELEASE_WINE_FEX="true"` 发布一个新版本和递增构建号的双运行时 App。沿用双运行时验收。发布目录中的 `appcast.xml`、`appcast-rosetta.xml`、`appcast-fex.xml` 此时内容相同。旧客户端升级到过渡版后，Sparkle 根据已完成的容器记录选择后续地址。空白容器默认 Rosetta，记录缺失或损坏、FEX 安装或迁移未完成或系统不支持所选 FEX 时沿用旧地址。
2. 实测升级后，在下一个版本的 `config/versions.env` 设置 `MACSW_RELEASE_LAYOUT="split"`、`MACSW_BRIDGE_VERSION`（不带 v）和 `MACSW_BRIDGE_FEED_SHA256`（已公开过渡版 appcast.xml 的 SHA-256）。保留双运行时构建和 desktop-auto。发布检查要求过渡版是已发布的祖先版本，公钥一致，过渡版三个更新文件的 GitHub 资产摘要均与固定值一致，且旧入口的下载地址和字节数与过渡包匹配。后续独立版仍保留这个旧地址和过渡包。
3. 在 master 手动构建，启用 `include_wine_fex`、`signed_preview_build`。签名时启用 `preview_only` 和 `standalone_preview`。两个 ZIP 必须来自同一次构建并分别通过公证。macOS 27 上验证 Rosetta → FEX → Rosetta，回切后也要完成建模、保存重开及导出。再执行 FEX 冷装及原容器重装，每次安装后都要复测真实 CAD。首次拆包的五个阶段都要有可校验的 SOLIDWORKS 和 Toolbox 记录。
4. 使用上文的 Verify MacSW preview 和 Publish verified MacSW Release 两次手动操作。预检会核对原始签名 ZIP、两份签名清单、运行时证据及过渡版。隐藏验收绑定两份原包及证据摘要。实际执行过的检查必须首次通过。独立包模式禁止直接推标签发布。
5. 发布目录含两个原始 ZIP、两个独立更新文件、旧版入口、源码、双份签名及公证记录和 SHA256SUMS。检查两个独立更新文件的版本和构建号均递增，分别使用对应的 App 验证更新。切换独立包仍需用户主动迁移。

### 拆包后的验收分级

首次拆包及补丁号为 3 的倍数的版本一律完整验收。其余补丁版与同一主次版本最近的完整基准比较，例如 0.4.1、0.4.2 都与 0.4.0 比较，0.4.3 再跑完整验收。基准必须是已公开的独立版祖先，两个包的发布记录都要证明五轮通过。

只有累计差异限于文档、README、运行时设置视图 WineEngineSection.swift 和版本号、构建号时，才省去 FEX 冷装及原容器重装两轮。仍执行 Rosetta 安装、两个签名包的真实 CAD、Toolbox、macOS 27 双向迁移及回切、清场与隐藏验收。其余变更或无法确认基准时执行全部五轮。

发布器按签名提交重新判断范围。若仅部分安装步骤跳过、所需报告缺失或复核时无法证明精简条件，停止发布。release-info.zip 内两份 provenance.json 的 preview_promotion.verified_profiles 记录实际完成的阶段。
