# MacSW 本机只读诊断

使用 MacSW 自带的启动器，按当前的 `MACSW_WINEPREFIX` 和 `SWCLI_ENDPOINT` 查询。

```sh
/Applications/MacSW.app/Contents/MacOS/swcli macsw status --json
```

命令不会启动 Wine、SOLIDWORKS 或守护进程，不会创建容器、锁文件或安装更新。
它用内置 Python 客户端向配置的端点发出一次 `daemon.capabilities` 只读请求，
沿用 SWCLI 的 TLS 配置。所有版本和状态都是瞬时观测。
`success: true` 表示已返回诊断结果。请分别检查 `result` 中的以下字段。

| 字段 | 含义 |
| --- | --- |
| `app_version`、`app_build`、`app_variant` | 当前 App 版本、构建号和发行包类型 |
| `bundled_version` | App 内置的 SWCLI 版本 |
| `container.prefix`、`container.runtime` | 实际容器路径和已记录的运行时。未初始化、记录损坏或无法稳定读取时，运行时为 null |
| `container.state` | 容器状态，独立于服务状态 |
| `container.client_state`、`container.client_version` | SWCLI 客户端的选择状态和实际版本，包括有效的独立更新。更新占用时为 busy，损坏时为 invalid |
| `daemon.endpoint`、`daemon.state` | 被查询的服务和状态。自定义端点可指向其他机器或容器 |
| `daemon.server_version`、`daemon.host_revision` | 在线服务版本及 SOLIDWORKS 修订号 |
| `daemon.worker_alive`、`daemon.host_connected`、`daemon.recovery_required` | worker、宿主连接和恢复状态 |
| `daemon.operation_count` | 该端点当前公布的操作总数。未取得时为 null |

容器 `upgrade` 表示待升级。独占维护锁期间，有迁移日志时为 `upgrading`，否则为
`maintenance`。锁已释放但仍有未完成的迁移日志时为 `recovery`。请在「MacSW 设置 → 维护」
处理升级或恢复，等容器回到 `ready`。该命令也会保留 `baseline`、`requires-fex-migration`
等具体维护状态。

服务明确拒绝连接时为 `stopped`，已绑定端点但 worker 尚未就绪时为 `starting`，
宿主或 worker 异常时为 `degraded`，连接和 worker 正常且无恢复要求时为 `ready`。
超时、TLS 失败或应答无法验证时为 `unknown`，不要据此重复启动服务。

输出不包含许可内容、认证材料、文档列表或服务原始错误。外发前请遮盖
`container.prefix` 中的用户名及 `daemon.endpoint` 等环境信息。
