# SOLIDWORKS 空窗口的 WMI 网卡查询循环

在 M2 Max、macOS 27.2.1、SOLIDWORKS 2025 SP5.0 上，打开主窗口后无需操作，进程会持续占用一个核心，每分钟多占用约 1.4 GiB 内存。采样期间没有打开文档、启动 SWCLI 客户端或连接 COM。最小化和关闭详细渲染日志都未消除现象。实测机器同时存在有硬件地址的网卡和没有六字节硬件地址的隧道接口。

## 如何定位

1. 用同一份正式 0.2.7 容器启动 SOLIDWORKS，主窗口出现约 10 秒后按 PID 每两秒采集一次 CPU 和 macOS 的 `proc_pid_rusage` 中的 `ri_phys_footprint`。同时观察 RSS，后者在内存压缩和换出时可以下降，不能单独拿它判断是否回收。计时结束后才连接 COM，检查零文档并正常退出。
2. 单独诊断时，线程采样在字符串比较和堆操作上出现热点。以 `WINEDEBUG=-all,+wbemprox` 启动，流式统计方法名、对象和字段名。不要把大量调用写进文件，也不要记录机器的真实地址。详细跟踪会显著降低循环速度，不能用来计量常规增速。
3. 该进程执行 `SELECT * FROM Win32_NetworkAdapterConfiguration WHERE IPEnabled=TRUE`。第一次 `Next` 后，它对同一对象交替 `Get("MACAddress")` 和 `Get("Description")`，不再取下一行。跟踪时约每秒 39 万次 Get。Wine 在缺少六字节地址时返回 `VT_NULL`。仅让有单播地址的网卡通过 IPEnabled 筛选，循环会从无 IP 的 gif0 转移到有 IP、无 MAC 的 utun0。
4. 仅把无六字节地址的 MACAddress 返回为长度为零的 `VT_BSTR` 后，可观察到连续的 Next 及后续其他查询，空闲增长消失。证据能确认触发条件和进程内行为，不能确定具体 SOLIDWORKS 子组件或每次分配的归属。

## 无详细跟踪的对照结果

| 正式容器使用的模块 | 采样秒数 | 首末 footprint（MiB） | 增长（MiB/s） | CPU 中位数 |
| --- | ---: | ---: | ---: | ---: |
| 0.2.7 自带 Wine 11.23 | 64.39 | 1788.00 → 3322.57 | 23.83 | 99.6% |
| 单独回换 Wine 11.21 的 wbemprox.dll | 28.21 | 1751.76 → 2376.85 | 22.16 | 98.6% |
| 11.23 加补丁 0031 | 64.47 | 1594.58 → 1594.31 | −0.004 | 0.1% |

旧版只替换了诊断运行时的 WMI 模块，其他模块仍用 11.23。11.16、11.21 和 11.23 的 `fill_networkadapterconfig` 源码一致。没有降级运行完整旧版。空闲结果也不能说明绘制、建模或长期使用下没有其他增长。

## 修复和复测

[0031](../patches/wine-crossover/0031-wbemprox-sw-empty-mac-address.patch) 限定进程文件名为 `SLDWORKS.exe` 和类 `Win32_NetworkAdapterConfiguration`。不改 IPEnabled、网卡数量、顺序、真实地址或其他类。非六字节地址在原实现中没有可用字符串，只在该进程返回空字符串。正常六字节地址继续走原代码。

编译 [WMI 探针](../native/wbem_network_adapter_probe.c)，在单独测试目录中用两个文件名分别运行。运行前确认 SOLIDWORKS 已退出。不要覆盖安装目录。下面的 `WINELOADER` 和 `WINEPREFIX` 应指向待验证运行时与已初始化的测试环境。

```sh
set -eu
test -n "$WINEPREFIX"
test -x "$WINELOADER"
work=$(mktemp -d)
x86_64-w64-mingw32-gcc -Wall -O2 native/wbem_network_adapter_probe.c \
  -o "$work/probe.exe" -lwbemuuid -lole32 -loleaut32 -liphlpapi
cp "$work/probe.exe" "$work/SLDWORKS.exe"
"$WINELOADER" "$work/probe.exe" null
"$WINELOADER" "$work/SLDWORKS.exe" empty
```

探针按接口索引对照 GetAdaptersAddresses 的真实值，要求同时覆盖正常地址和缺失地址。没有两类接口时不能视为通过。旧版使用第二个文件名和 empty 预期会失败。测试后清理该临时目录。最后用真实 SOLIDWORKS 复查空窗口时的 CPU、footprint 和正常退出。

本机对照同时覆盖了 20 条有六字节地址的记录和 11 条缺失记录。用正式构建脚本编译的 wbemprox.dll 运行两个文件名均通过。对照组加载原版模块，以同名探针要求 empty 时在空字符串断言处失败。探针只检验 WMI 返回值，不代替实际应用的空闲采样。
