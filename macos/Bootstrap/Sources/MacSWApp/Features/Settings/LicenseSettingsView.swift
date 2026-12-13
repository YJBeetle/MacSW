import AppKit
import MacSWCore
import SwiftUI

struct LicenseSettingsView: View {
    @ObservedObject var runtime: RuntimeStore
    @ObservedObject var licenseServer: LicenseServerStore
    let isSelected: Bool
    let mutationsBlocked: Bool

    @State private var selectedMode: BootstrapLicenseMode?
    @State private var addressDraft: String?
    @State private var validationMessage: String?
    @State private var confirmUninstall = false

    private var canRead: Bool {
        isSelected && !mutationsBlocked && runtime.wineRuntimeState.allowsLaunch
    }

    var body: some View {
        Form {
            if runtime.isMigratingWine || !runtime.wineRuntimeState.allowsLaunch {
                Section("SOLIDWORKS 许可") {
                    if runtime.isMigratingWine {
                        Label("容器维护完成后将重新读取许可。", systemImage: "clock")
                    } else {
                        Text(runtime.wineRuntimeState.message)
                        Button("前往维护…") { SettingsNavigation.shared.select(.maintenance) }
                    }
                }
            } else if licenseServer.appliedAddress == nil || licenseServer.readFailure != nil {
                Section("SOLIDWORKS 许可") {
                    if let error = licenseServer.readFailure {
                        Text(error).textSelection(.enabled)
                        Button("重新读取") { Task { await reload() } }
                            .disabled(!canRead || licenseServer.isOperating)
                    } else if mutationsBlocked {
                        Text("当前操作完成后将读取许可。")
                    } else {
                        HStack {
                            ProgressView().controlSize(.small)
                            Text("正在读取许可配置…")
                        }
                    }
                }
            } else {
                configuration
            }
        }
        .formStyle(.grouped)
        .frame(maxHeight: 600)
        .task(id: isSelected) {
            if isSelected { runtime.refreshWineRuntime() }
        }
        .task(id: canRead) {
            guard canRead else { return }
            // 快速切回许可页时，上一次被取消的注册表查询可能还持有操作锁。
            while licenseServer.isOperating && !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 100_000_000)
            }
            guard !Task.isCancelled else { return }
            runtime.refreshWineRuntime()
            await licenseServer.syncFromContainer()
        }
        .task(id: isSelected) {
            guard isSelected else { return }
            while !Task.isCancelled {
                if NSApp.isActive { await licenseServer.refreshRunningState() }
                try? await Task.sleep(nanoseconds: 2_000_000_000)
            }
        }
        .onChange(of: licenseServer.appliedAddress) { _ in resetDraft() }
        .alert("卸载托管 FlexNet？", isPresented: $confirmUninstall) {
            Button("取消", role: .cancel) { }
            Button("停止并卸载", role: .destructive) {
                if !mutationsBlocked { licenseServer.uninstall() }
            }
        } message: {
            Text("会停止 FlexNet、删除托管文件并清空许可服务器地址。")
        }
        .alert("无法安装 FlexNet 服务器", isPresented: installProblemShown) {
            Button("好", role: .cancel) { licenseServer.dismissInstallProblem() }
        } message: {
            Text(licenseServer.installProblem ?? "")
        }
    }

    @ViewBuilder
    private var configuration: some View {
        Section("SOLIDWORKS 许可") {
            LabeledContent("当前地址", value: currentAddressLabel)
            Picker("许可来源", selection: modeSelection) {
                Text("不配置").tag(BootstrapLicenseMode.unconfigured)
                Text("指定服务器").tag(BootstrapLicenseMode.remoteServer)
                Text("托管 FlexNet").tag(BootstrapLicenseMode.managedFlexNet)
            }
            if mode == .remoteServer {
                TextField("服务器地址", text: address, prompt: Text("25734@license.example.com"))
                    .onSubmit(apply)
                Text("请输入端口@主机。多个地址用分号分隔。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            HStack {
                Button("重新读取") { Task { await reload() } }
                    .help("从 Wine 容器读取当前许可地址")
                    .disabled(mutationsBlocked)
                Spacer()
                if licenseServer.isOperating { ProgressView().controlSize(.small) }
                Button("应用") { apply() }
                    .disabled(mutationsBlocked || (mode == .managedFlexNet && !licenseServer.isInstalled))
            }
            Text("应用后，下次启动 SOLIDWORKS 时生效。")
                .font(.caption).foregroundStyle(.secondary)
            if let validationMessage {
                Text(validationMessage).font(.caption).foregroundStyle(.red)
            }
        }
        .disabled(licenseServer.isOperating)

        if mode == .managedFlexNet {
            Section("托管 FlexNet") {
                LabeledContent("状态", value: flexNetStatus)
                if licenseServer.isInstalled {
                    HStack {
                        Button("启动") { licenseServer.start() }
                            .disabled(licenseServer.isRunning)
                        Button("停止") { licenseServer.stop() }
                            .disabled(!licenseServer.isRunning)
                        Button("卸载…", role: .destructive) { confirmUninstall = true }
                    }
                } else {
                    Button("安装目录或压缩包…") {
                        if let url = OpenPanelService.chooseFlexNetPackage() {
                            licenseServer.install(from: url)
                        }
                    }
                    Text("安装后会配置本机许可地址并启动 FlexNet。")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .disabled(licenseServer.isOperating || mutationsBlocked)
        }
        if !licenseServer.statusMessage.isEmpty {
            Text(licenseServer.statusMessage).font(.caption).foregroundStyle(.secondary)
        }
    }

    private var currentAddressLabel: String {
        guard let current = licenseServer.appliedAddress else { return "等待读取" }
        return current.isEmpty ? "未配置" : current
    }

    private var appliedMode: BootstrapLicenseMode {
        guard let current = licenseServer.appliedAddress, !current.isEmpty else { return .unconfigured }
        return current == licenseServer.installation?.managedAddress ? .managedFlexNet : .remoteServer
    }

    private var mode: BootstrapLicenseMode { selectedMode ?? appliedMode }

    private var modeSelection: Binding<BootstrapLicenseMode> {
        Binding(get: { mode }, set: {
            selectedMode = $0
            validationMessage = nil
        })
    }

    private var address: Binding<String> {
        Binding(
            get: { addressDraft ?? (appliedMode == .remoteServer ? licenseServer.appliedAddress ?? "" : "") },
            set: {
                addressDraft = $0
                validationMessage = nil
            }
        )
    }

    private func apply() {
        guard !mutationsBlocked, !licenseServer.isOperating else { return }
        do {
            let remoteServers = mode == .remoteServer ? try LicenseServerAddressService.parse(address.wrappedValue) : nil
            validationMessage = nil
            licenseServer.apply(mode: mode, remoteServers: remoteServers)
        } catch {
            validationMessage = error.localizedDescription
        }
    }

    private func reload() async {
        guard !mutationsBlocked else { return }
        if await licenseServer.syncFromContainer(force: true) { resetDraft() }
    }

    private func resetDraft() {
        selectedMode = nil
        addressDraft = nil
        validationMessage = nil
    }

    private var installProblemShown: Binding<Bool> {
        Binding(
            get: { licenseServer.installProblem != nil },
            set: { if !$0 { licenseServer.dismissInstallProblem() } }
        )
    }

    private var flexNetStatus: String {
        switch licenseServer.state {
        case .notInstalled: return "未安装"
        case .stopped: return "已停止"
        case .starting: return "正在启动…"
        case let .running(port): return "运行中 · 端口 \(port)"
        case .stopping: return "正在停止…"
        case .failed: return "运行异常"
        }
    }
}
