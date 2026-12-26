import AppKit
import Darwin
import MacSWCore
import SwiftUI

final class AppDelegate: NSObject, NSApplicationDelegate {
    var statusController: MenuBarController?
    static weak var updater: AppUpdater?
    static weak var fileOpener: FileOpenController?
    func applicationDidFinishLaunching(_ notification: Notification) {
        statusController?.install()
        Self.updater?.start()
        let shell = AppShell.shared
        NSApp.setActivationPolicy(shell.activationPolicyAtLaunch)
        // 未安装时引导安装是唯一入口；已安装时只保留菜单栏，需要时由菜单或设置打开。
        if shell.needsBootstrapAtLaunch {
            shell.showBootstrapWindow()
        }
        Self.fileOpener?.start()
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        Self.fileOpener?.open(urls)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        Self.updater?.shouldTerminate(sender) ?? .terminateNow
    }
}

@main
enum MacSWEntryPoint {
    @MainActor
    static func main() async {
        let arguments = Array(CommandLine.arguments.dropFirst())
        if arguments.first == SWCLIDaemonPreparation.argument {
            do {
                try await SWCLIDaemonPreparation.run(arguments: arguments)
                exit(EXIT_SUCCESS)
            } catch {
                let message = "MacSW daemon preparation failed: \(error.localizedDescription)\n"
                FileHandle.standardError.write(Data(message.utf8))
                exit(EXIT_FAILURE)
            }
        }
        MacSWApplication.main()
    }
}

struct MacSWApplication: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var bootstrap: BootstrapStore
    @StateObject private var licenseServer: LicenseServerStore
    @StateObject private var resourceMonitor: SolidWorksResourceMonitorStore
    @StateObject private var keyboardShortcuts: WineKeyboardShortcutStore
    @StateObject private var runtime: RuntimeStore
    @StateObject private var updater: AppUpdater
    @StateObject private var fileOpener: FileOpenController

    init() {
        let paths = AppPaths.live()
        let licenseServer = LicenseServerStore(paths: paths)
        let runtime = RuntimeStore(paths: paths, licenseServer: licenseServer)
        let bootstrap = BootstrapStore(paths: paths, licensing: licenseServer, runtime: runtime)
        let resourceMonitor = SolidWorksResourceMonitorStore(paths: paths)
        let keyboardShortcuts = WineKeyboardShortcutStore(paths: paths)
        _bootstrap = StateObject(wrappedValue: bootstrap)
        _licenseServer = StateObject(wrappedValue: licenseServer)
        _resourceMonitor = StateObject(wrappedValue: resourceMonitor)
        _keyboardShortcuts = StateObject(wrappedValue: keyboardShortcuts)
        _runtime = StateObject(wrappedValue: runtime)
        let updater = AppUpdater(runtime: runtime, bootstrap: bootstrap, licensing: licenseServer)
        _updater = StateObject(wrappedValue: updater)
        AppDelegate.updater = updater
        let fileOpener = FileOpenController(runtime: runtime, bootstrap: bootstrap, updater: updater)
        _fileOpener = StateObject(wrappedValue: fileOpener)
        AppDelegate.fileOpener = fileOpener
        appDelegate.statusController = MenuBarController(runtime: runtime, licenseServer: licenseServer, updater: updater)
        AppShell.shared.configure {
            AnyView(UpdateGuardedBootstrap(store: bootstrap, runtime: runtime, updater: updater))
        }
        let autoLaunch = AppPreferences.autoLaunchSolidWorks()
        runtime.prepareFontLinkAtAppLaunch()
        Task { @MainActor in
            await licenseServer.refreshInstallation()
            await runtime.startup(autoLaunch: autoLaunch)
        }
    }

    var body: some Scene {
        // Keep Settings from becoming the launch scene on macOS 13 and 14.
        // MenuBarController owns the only visible status item.
        MenuBarExtra("MacSW", systemImage: "cube.fill", isInserted: .constant(false)) {
            EmptyView()
        }

        Settings {
            SettingsView(
                bootstrap: bootstrap,
                runtime: runtime,
                licenseServer: licenseServer,
                resourceMonitor: resourceMonitor,
                keyboardShortcuts: keyboardShortcuts
            )
            .environmentObject(updater)
        }
    }
}

private struct UpdateGuardedBootstrap: View {
    @ObservedObject var store: BootstrapStore
    @ObservedObject var runtime: RuntimeStore
    @ObservedObject var updater: AppUpdater

    var body: some View {
        BootstrapSceneRoot(store: store, runtime: runtime)
            .disabled(updater.preparingTermination || runtime.isOpeningDocument)
    }
}
