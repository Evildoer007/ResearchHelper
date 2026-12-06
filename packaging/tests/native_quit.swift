import AppKit

private final class NativeQuitProbe: NSObject, NSApplicationDelegate {
    let owner: ResearchHelperApp
    let observeBackendExit: Bool
    let exportDirectory: URL?
    let writer = DispatchQueue(label: "researchhelper.quit-test-writer")
    let reportBytes = [
        Data("<html><body>标准报告</body></html>".utf8),
        Data("<html><body>详细报告</body></html>".utf8)
    ]
    var startedAt = 0.0
    var watchdogUsed = false
    var quitReplies: [NSApplication.TerminateReply] = []
    var waitedForFileWrite = false

    init(observeBackendExit: Bool, exportDirectory: URL?) {
        self.observeBackendExit = observeBackendExit
        self.exportDirectory = exportDirectory
        self.owner = ResearchHelperApp(artifactWriter: writer)
    }

    var reportFiles: [URL] {
        guard let exportDirectory else { return [] }
        return ["standard.html", "detailed.html"].map { exportDirectory.appendingPathComponent($0) }
    }

    func quitDuringExport() {
        let letWriterProceed = DispatchSemaphore(value: 0)
        writer.async { letWriterProceed.wait() }
        for (file, data) in zip(reportFiles, reportBytes) {
            owner.writeSelectedArtifact(operationID: nil, name: file.lastPathComponent,
                data: data, destination: file, generation: 0)
        }
        NSApp.terminate(nil)
        NSApp.terminate(nil)
        waitedForFileWrite = quitReplies == [.terminateCancel, .terminateCancel]
            && owner.backend?.isRunning == true
            && reportFiles.allSatisfy { !FileManager.default.fileExists(atPath: $0.path) }
        letWriterProceed.signal()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let lifetime = Pipe()
        let child = Process()
        child.executableURL = URL(fileURLWithPath: "/bin/cat")
        child.standardInput = lifetime
        child.standardOutput = FileHandle.nullDevice
        child.standardError = FileHandle.nullDevice
        owner.backend = child
        owner.backendLifetime = lifetime.fileHandleForWriting
        if observeBackendExit {
            child.terminationHandler = { [weak owner] process in owner?.backendDidTerminate(process) }
        }
        do { try child.run() }
        catch { fatalError("Test backend startup failed: \(error)") }

        let watchdog = Timer(timeInterval: 8, repeats: false) { [weak self] _ in
            self?.watchdogUsed = true
            NSApp.reply(toApplicationShouldTerminate: true)
        }
        RunLoop.main.add(watchdog, forMode: .default)
        RunLoop.main.add(watchdog, forMode: .modalPanel)
        DispatchQueue.main.async {
            self.startedAt = ProcessInfo.processInfo.systemUptime
            if self.exportDirectory == nil {
                NSApp.terminate(nil)
            } else {
                self.quitDuringExport()
            }
        }
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        let reply = owner.applicationShouldTerminate(sender)
        quitReplies.append(reply)
        return reply
    }

    func applicationWillTerminate(_ notification: Notification) {
        owner.applicationWillTerminate(notification)
        let elapsed = ProcessInfo.processInfo.systemUptime - startedAt
        var passed = !watchdogUsed && startedAt > 0 && owner.backend?.isRunning == false
            && (observeBackendExit ? elapsed < 5 : elapsed >= 4.9)
        var result: [String: Any] = [
            "status": passed ? "passed" : "failed",
            "path": observeBackendExit ? "backend-exit" : "deadline",
            "seconds": elapsed,
            "watchdog_used": watchdogUsed
        ]
        if exportDirectory != nil {
            let filesVerified = reportFiles.count == reportBytes.count
                && zip(reportFiles, reportBytes).allSatisfy { (try? Data(contentsOf: $0.0)) == $0.1 }
            passed = passed && waitedForFileWrite && filesVerified
                && quitReplies == [.terminateCancel, .terminateCancel, .terminateLater]
            result["status"] = passed ? "passed" : "failed"
            result["path"] = "confirmed-export-then-quit"
            result["waiting_observed"] = waitedForFileWrite
            result["exports_verified"] = filesVerified
        }
        let json = try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
        print(String(decoding: json, as: UTF8.self))
    }
}

@main
struct NativeQuit {
    static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        let exportDirectory = CommandLine.arguments.dropFirst().first(where: { $0 != "deadline" })
            .map { URL(fileURLWithPath: $0, isDirectory: true) }
        let probe = NativeQuitProbe(observeBackendExit: !CommandLine.arguments.contains("deadline"),
                                   exportDirectory: exportDirectory)
        app.delegate = probe
        withExtendedLifetime(probe) { app.run() }
    }
}
