import AppKit
import PDFKit
import WebKit
import UniformTypeIdentifiers

enum AttachmentRequest {
    // The page names the attachment and the server's address for it; nothing else may come through this way.
    static func files(_ value: Any?) -> [(url: String, name: String)]? {
        guard let list = value as? [[String: Any]], !list.isEmpty else { return nil }
        let files = list.compactMap { item -> (url: String, name: String)? in
            guard let url = item["url"] as? String, let name = item["name"] as? String,
                  url.range(of: #"^/(?:attachment|container-file)\?s=[A-Za-z0-9_-]+&i=[0-9]+\z"#, options: .regularExpression) != nil,
                  isPlainFileName(name) else { return nil }
            return (url, name)
        }
        return files.count == list.count ? files : nil
    }

    static func isPlainFileName(_ name: String) -> Bool {
        !["", ".", ".."].contains(name) && !name.contains("/") && !name.contains("\\") && !name.contains(":") && !name.contains("\0")
    }

    static func freeTarget(in folder: URL, name: String) -> URL {
        let stem = (name as NSString).deletingPathExtension, suffix = (name as NSString).pathExtension
        var candidate = folder.appendingPathComponent(name), copyNumber = 2
        while FileManager.default.fileExists(atPath: candidate.path) {
            candidate = folder.appendingPathComponent("\(stem) (\(copyNumber))" + (suffix.isEmpty ? "" : ".\(suffix)"))
            copyNumber += 1
        }
        return candidate
    }
}

enum ErrorReport {
    static let address = "podpora@blanketa.cz"
    private static let unreserved = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")

    static func mailLink(subject: String, body: String) -> URL? {
        guard let subject = subject.addingPercentEncoding(withAllowedCharacters: unreserved),
              let body = body.addingPercentEncoding(withAllowedCharacters: unreserved) else { return nil }
        return URL(string: "mailto:\(address)?subject=\(subject)&body=\(body)")
    }
}

enum ConfigFolder {
    static var url: URL {
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Blanketa")
    }

    static func appendingHandle(to name: String) -> FileHandle? {
        let file = url.appendingPathComponent(name)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        if !FileManager.default.fileExists(atPath: file.path) {
            FileManager.default.createFile(atPath: file.path, contents: nil)
        }
        guard let handle = try? FileHandle(forWritingTo: file) else { return nil }
        handle.seekToEndOfFile()
        return handle
    }
}

enum CrashReport {
    private static var settings: URL { ConfigFolder.url.appendingPathComponent("crash-report.json") }

    static func recordServerExit(code: Int32) {
        var stored = (try? Data(contentsOf: settings))
            .flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
        guard stored["disabled"] as? Bool != true else { return }
        let today = ISO8601DateFormatter.string(from: Date(), timeZone: .current, formatOptions: .withFullDate)
        stored["pending"] = ["kind": "server-exit", "exit_code": Int(code), "date": today]
        guard let data = try? JSONSerialization.data(withJSONObject: stored) else { return }
        try? FileManager.default.createDirectory(at: settings.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: settings, options: .atomic)
    }
}

final class FormWindow: NSObject, NSWindowDelegate, WKScriptMessageHandler, WKUIDelegate, WKNavigationDelegate {
    enum WindowKind { case document, settings }

    let window: NSWindow
    let webView: WKWebView
    let server = Process()
    private let serverInput = Pipe()
    private(set) var file: URL?
    let kind: WindowKind
    var onClose: (() -> Void)?
    var onOpen: ((URL?) -> Void)?
    var onBecomeKey: (() -> Void)?
    var onInstallUpdate: (() -> Void)?
    var formServerPort: Int?
    var pendingAction: String?
    private var serverStopRequested = false
    private var pdfBeingSaved: URL?
    private var isSavingPdf = false
    private var submissionFolder: URL?

    init(file: URL?, kind: WindowKind = .document) {
        self.file = file
        self.kind = kind
        let size = kind == .settings ? NSSize(width: 520, height: 460) : NSSize(width: 1280, height: 900)
        let style: NSWindow.StyleMask = kind == .settings ? [.titled, .closable, .miniaturizable] : [.titled, .closable, .miniaturizable, .resizable]
        window = NSWindow(contentRect: NSRect(origin: .zero, size: size), styleMask: style, backing: .buffered, defer: false)
        let config = WKWebViewConfiguration()
        webView = WKWebView(frame: .zero, configuration: config)
        super.init()
        config.userContentController.add(self, name: "app")
        webView.uiDelegate = self
        webView.navigationDelegate = self
        // Swift owns the window; AppKit's own release on close would free it a second time.
        window.isReleasedWhenClosed = false
        window.title = kind == .settings ? "Nastavení" : file?.lastPathComponent ?? "Blanketa"
        window.representedURL = file
        window.contentView = webView
        window.delegate = self
        window.center()
        window.setFrameAutosaveName(kind == .settings ? "SettingsWindow" : "FormWindow")
        if file != nil {
            webView.loadHTMLString("<p style='font:14px -apple-system;padding:24px'>Otevírám formulář…</p>", baseURL: nil)
        }
        window.makeKeyAndOrderFront(nil)
        startFormServer()
    }

    private func serverArguments() -> [String] {
        if kind == .settings { return ["--settings", "0"] }
        return file.map { ["--file", $0.path, "0"] } ?? ["--empty", "0"]
    }

    private func startFormServer() {
        let resources = Bundle.main.resourceURL!
        server.executableURL = resources.appendingPathComponent("zfo-server/zfo-server")
        server.arguments = serverArguments()
        var env = ProcessInfo.processInfo.environment
        env["ZFO_MACSIGN"] = resources.appendingPathComponent("macsign").path
        server.environment = env
        server.standardInput = serverInput
        if let log = ConfigFolder.appendingHandle(to: "server.log") {
            server.standardError = log
        }
        let output = Pipe()
        server.standardOutput = output
        output.fileHandleForReading.readabilityHandler = { [weak self] handle in
            guard let line = String(data: handle.availableData, encoding: .utf8),
                  let port = line.split(separator: "\n").first(where: { $0.hasPrefix("PORT ") })?.dropFirst(5) else { return }
            handle.readabilityHandler = nil
            DispatchQueue.main.async {
                self?.formServerPort = Int(port)
                self?.webView.load(URLRequest(url: URL(string: "http://127.0.0.1:\(port)/")!))
            }
        }
        server.terminationHandler = { [weak self] process in
            DispatchQueue.main.async {
                if self?.serverStopRequested == false { CrashReport.recordServerExit(code: process.terminationStatus) }
            }
        }
        do {
            try server.run()
        } catch {
            webView.loadHTMLString("<p style='font:14px -apple-system;padding:24px'>Nelze spustit: \(error)</p>", baseURL: nil)
        }
    }

    private func isFormServerPage(_ url: URL?) -> Bool {
        url?.scheme == "http" && url?.host == "127.0.0.1" && url?.port == formServerPort && formServerPort != nil
    }

    // A link or script must not take the window to another site: that page would reach the app through "app".
    // Web addresses open in the browser instead; the placeholder pages are about:blank.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        if isFormServerPage(url) || url?.absoluteString == "about:blank" {
            return decisionHandler(.allow)
        }
        if let url, ["http", "https"].contains(url.scheme), action.navigationType == .linkActivated {
            NSWorkspace.shared.open(url)
        }
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard isFormServerPage(webView.url), let action = pendingAction else { return }
        pendingAction = nil
        sendActionToPage(action)
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        let origin = message.frameInfo.securityOrigin
        guard message.frameInfo.isMainFrame, origin.protocol == "http", origin.host == "127.0.0.1", origin.port == formServerPort,
              let body = message.body as? [String: Any] else { return }
        switch body["action"] as? String {
        case "open": onOpen?(nil)
        case "openFile":
            if let path = body["path"] as? String { onOpen?(URL(fileURLWithPath: path)) }
        case "recent":
            let paths = RecentFiles.urls.map(\.path)
            let json = String(data: try! JSONEncoder().encode(paths), encoding: .utf8)!
            webView.evaluateJavaScript("window.zfoRecent && zfoRecent(\(json))")
        case "print": printPage()
        case "installUpdate": onInstallUpdate?()
        case "close":
            // A form's own button asks; the window closes once this call has returned.
            DispatchQueue.main.async { [weak self] in self?.window.performClose(nil) }
        case "printPdf":
            if let path = body["path"] as? String { printPdfFile(URL(fileURLWithPath: path)) }
        case "reveal":
            if let path = body["path"] as? String {
                NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
            }
        case "openUrl":
            if let link = body["url"] as? String, let url = URL(string: link), ["http", "https"].contains(url.scheme) {
                NSWorkspace.shared.open(url)
            }
        case "reportError":
            if let subject = body["subject"] as? String, let text = body["body"] as? String,
               let url = ErrorReport.mailLink(subject: subject, body: text) {
                NSWorkspace.shared.open(url)
            }
        case "saveFile":
            if let name = body["name"] as? String, let content = body["content"] as? String {
                saveFile(name: name, folder: body["folder"] as? String, content: content,
                         contentsByExtension: body["contents"] as? [String: String] ?? [:])
            }
        case "savePdf":
            if let name = body["name"] as? String { savePdf(name: name, folder: body["folder"] as? String) }
        case "chooseSubmissionFolder":
            chooseSubmissionFolder(startingIn: body["folder"] as? String)
        case "writeSubmissionPdf":
            if let target = newFileInSubmissionFolder(body["path"], withExtensions: ["pdf"]),
               !FileManager.default.fileExists(atPath: target.path) || isPdfOfTheOpenForm(target), !isSavingPdf {
                isSavingPdf = true
                writePagePdf(to: target)
            } else {
                webView.evaluateJavaScript("window.zfoPdfFailed && zfoPdfFailed()")
            }
        case "formSavedAs":
            if let saved = newFileInSubmissionFolder(body["path"], withExtensions: ["zfo", "fo"]),
               FileManager.default.fileExists(atPath: saved.path) {
                file = saved
                window.title = saved.lastPathComponent
                window.representedURL = saved
                RecentFiles.remember(saved)
            }
        case "saveAttachment":
            if let files = AttachmentRequest.files(body["files"]) {
                let intoFolder = body["folder"] as? Bool ?? false
                let openSaved = body["open"] as? Bool == true
                if openSaved && (intoFolder || files.count != 1) { break }
                saveAttachments(files, intoFolder: intoFolder, thenOpen: openSaved)
            }
        default: break
        }
    }

    func hasUnsavedChanges(_ answer: @escaping (Bool) -> Void) {
        webView.evaluateJavaScript("window.zfoHasUnsavedChanges?.() === true") { result, error in
            answer(error != nil || result as? Bool != false)
        }
    }

    func refuseRestart(_ reason: String) {
        webView.evaluateJavaScript("window.zfoUpdateOffer && zfoUpdateOffer.restartRefused('\(reason)')")
    }

    func sendActionToPage(_ action: String) {
        webView.evaluateJavaScript("window.zfoAction && zfoAction('\(action)')")
    }

    private func saveFile(name: String, folder: String?, content: String, contentsByExtension: [String: String]) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = name
        let defaultExtension = URL(fileURLWithPath: name).pathExtension.lowercased()
        let extensions = [defaultExtension] + contentsByExtension.keys.sorted().filter { $0 != defaultExtension }
        panel.allowedContentTypes = contentsByExtension.isEmpty ? [.xml] : extensions.compactMap { UTType(filenameExtension: $0) }
        if let folder { panel.directoryURL = URL(fileURLWithPath: folder, isDirectory: true) }
        panel.beginSheetModal(for: window) { [weak self] response in
            guard response == .OK, let url = panel.url, let self else { return }
            do {
                let chosen = contentsByExtension[url.pathExtension.lowercased()] ?? content
                try chosen.write(to: url, atomically: true, encoding: .utf8)
                let path = String(data: try JSONEncoder().encode(url.path), encoding: .utf8)!
                self.webView.evaluateJavaScript("window.zfoDataSaved && zfoDataSaved(\(path))")
            } catch {
                let alert = NSAlert(error: error)
                alert.beginSheetModal(for: self.window)
            }
        }
    }

    private func saveAttachments(_ files: [(url: String, name: String)], intoFolder: Bool, thenOpen: Bool) {
        guard let port = formServerPort else { return }
        let download = { (file: (url: String, name: String), target: URL) throws in
            let source = URL(string: "http://127.0.0.1:\(port)\(file.url)")!
            let partial = target.appendingPathExtension("part")
            defer { try? FileManager.default.removeItem(at: partial) }
            try Data(contentsOf: source).write(to: partial)
            if FileManager.default.fileExists(atPath: target.path) {
                _ = try FileManager.default.replaceItemAt(target, withItemAt: partial)
            } else {
                try FileManager.default.moveItem(at: partial, to: target)
            }
        }
        let finish = { [weak self] (saved: URL, work: @escaping () throws -> Void) in
            DispatchQueue.global(qos: .userInitiated).async {
                do {
                    try work()
                    let path = String(data: try JSONEncoder().encode(saved.path), encoding: .utf8)!
                    DispatchQueue.main.async {
                        self?.webView.evaluateJavaScript("window.zfoAttachmentSaved && zfoAttachmentSaved(\(path))")
                        if thenOpen { self?.onOpen?(saved) }
                    }
                } catch {
                    DispatchQueue.main.async {
                        guard let self else { return }
                        NSAlert(error: error).beginSheetModal(for: self.window)
                    }
                }
            }
        }
        if intoFolder {
            let panel = NSOpenPanel()
            panel.canChooseDirectories = true
            panel.canChooseFiles = false
            panel.canCreateDirectories = true
            panel.prompt = "Uložit sem"
            panel.beginSheetModal(for: window) { response in
                guard response == .OK, let folder = panel.url else { return }
                finish(folder) { for file in files { try download(file, AttachmentRequest.freeTarget(in: folder, name: file.name)) } }
            }
        } else {
            let panel = NSSavePanel()
            panel.nameFieldStringValue = files[0].name
            panel.beginSheetModal(for: window) { response in
                guard response == .OK, let target = panel.url else { return }
                finish(target) { try download(files[0], target) }
            }
        }
    }

    private func printPage() {
        let info = NSPrintInfo.shared.copy() as! NSPrintInfo
        info.topMargin = 0; info.bottomMargin = 0; info.leftMargin = 0; info.rightMargin = 0
        info.horizontalPagination = .fit
        info.isVerticallyCentered = false
        info.jobDisposition = .spool
        let operation = webView.printOperation(with: info)
        operation.view?.frame = webView.bounds
        operation.jobTitle = window.title
        operation.runModal(for: window, delegate: self, didRun: #selector(pagePrintDidFinish(_:success:contextInfo:)), contextInfo: nil)
    }

    private func tellServer(_ message: String) {
        guard server.isRunning else { return }
        try? serverInput.fileHandleForWriting.write(contentsOf: Data((message + "\n").utf8))
    }

    private func chooseSubmissionFolder(startingIn folder: String?) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.prompt = "Uložit sem"
        if let folder { panel.directoryURL = URL(fileURLWithPath: folder, isDirectory: true) }
        panel.beginSheetModal(for: window) { [weak self] response in
            guard let self else { return }
            self.submissionFolder = response == .OK ? panel.url?.standardizedFileURL : nil
            let chosen = self.submissionFolder.map { String(data: try! JSONEncoder().encode($0.path), encoding: .utf8)! } ?? "null"
            self.tellServer("{\"submissionFolder\": \(chosen)}")
            self.webView.evaluateJavaScript("window.zfoSubmissionFolderChosen && zfoSubmissionFolderChosen(\(chosen))")
        }
    }

    private func isPdfOfTheOpenForm(_ pdf: URL) -> Bool {
        guard let file else { return false }
        return pdf.path == file.deletingPathExtension().appendingPathExtension("pdf").path
    }

    private func newFileInSubmissionFolder(_ path: Any?, withExtensions pathExtensions: Set<String>) -> URL? {
        guard let folder = submissionFolder, let path = path as? String, path.hasPrefix("/") else { return nil }
        let target = URL(fileURLWithPath: path)
        guard target.deletingLastPathComponent().path == folder.path,
              AttachmentRequest.isPlainFileName(target.lastPathComponent),
              pathExtensions.contains(target.pathExtension.lowercased()) else { return nil }
        return target
    }

    private func savePdf(name: String, folder: String?) {
        guard !isSavingPdf else { return }
        isSavingPdf = true
        let panel = NSSavePanel()
        panel.nameFieldStringValue = name
        panel.allowedContentTypes = [.pdf]
        if let folder { panel.directoryURL = URL(fileURLWithPath: folder, isDirectory: true) }
        panel.beginSheetModal(for: window) { [weak self] response in
            guard let self else { return }
            guard response == .OK, let url = panel.url else { self.isSavingPdf = false; return }
            self.writePagePdf(to: url)
        }
    }

    private func writePagePdf(to url: URL) {
        let info = NSPrintInfo.shared.copy() as! NSPrintInfo
        info.paperSize = NSSize(width: 595.28, height: 841.89)
        info.topMargin = 0; info.bottomMargin = 0; info.leftMargin = 0; info.rightMargin = 0
        info.horizontalPagination = .fit
        info.isVerticallyCentered = false
        info.jobDisposition = .save
        info.dictionary()[NSPrintInfo.AttributeKey.jobSavingURL] = url
        let operation = webView.printOperation(with: info)
        operation.showsPrintPanel = false
        operation.showsProgressPanel = false
        operation.view?.frame = webView.bounds
        operation.jobTitle = window.title
        pdfBeingSaved = url
        operation.runModal(for: window, delegate: self, didRun: #selector(pdfSaveDidFinish(_:success:contextInfo:)), contextInfo: nil)
    }

    @objc private func pdfSaveDidFinish(_ operation: NSPrintOperation, success: Bool, contextInfo: UnsafeMutableRawPointer?) {
        // Without a print panel AppKit finishes the operation on its own thread; WebKit kills the app when called from there.
        DispatchQueue.main.async { self.reportPdfSave(success: success) }
    }

    private func reportPdfSave(success: Bool) {
        isSavingPdf = false
        guard let url = pdfBeingSaved else { return }
        pdfBeingSaved = nil
        let saved = success && FileManager.default.fileExists(atPath: url.path)
        guard saved else {
            webView.evaluateJavaScript("window.zfoPdfFailed && zfoPdfFailed()")
            return
        }
        let path = String(data: try! JSONEncoder().encode(url.path), encoding: .utf8)!
        webView.evaluateJavaScript("window.zfoPdfSaved && zfoPdfSaved(\(path))")
    }

    private func printPdfFile(_ url: URL) {
        guard let document = PDFDocument(url: url) else { return }
        let info = NSPrintInfo.shared.copy() as! NSPrintInfo
        info.jobDisposition = .spool
        guard let operation = document.printOperation(for: info, scalingMode: .pageScaleToFit, autoRotate: true) else { return }
        operation.jobTitle = window.title
        operation.runModal(for: window, delegate: nil, didRun: nil, contextInfo: nil)
    }

    @objc private func pagePrintDidFinish(_ operation: NSPrintOperation, success: Bool, contextInfo: UnsafeMutableRawPointer?) {
        webView.evaluateJavaScript("window.zfoPrinted && zfoPrinted()")
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "Pokračovat")
        alert.addButton(withTitle: "Zrušit")
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    // prompt() in the page asks for secrets only (the password of a certificate file), so the field is masked.
    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let alert = NSAlert()
        alert.messageText = prompt
        let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 260, height: 24))
        alert.accessoryView = field
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Zrušit")
        alert.window.initialFirstResponder = field
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    func stopServer() {
        serverStopRequested = true
        if server.isRunning { server.terminate() }
    }

    func windowDidBecomeKey(_ notification: Notification) {
        onBecomeKey?()
    }

    func windowWillClose(_ notification: Notification) {
        webView.configuration.userContentController.removeScriptMessageHandler(forName: "app")
        stopServer()
        onClose?()
    }
}

enum RecentFiles {
    private static let key = "recentFiles"
    static var urls: [URL] {
        (UserDefaults.standard.stringArray(forKey: key) ?? [])
            .filter { FileManager.default.fileExists(atPath: $0) }.map { URL(fileURLWithPath: $0) }
    }
    static func remember(_ url: URL) {
        let url = url.resolvingSymlinksInPath()
        let paths = [url.path] + (UserDefaults.standard.stringArray(forKey: key) ?? []).filter { $0 != url.path }
        UserDefaults.standard.set(Array(paths.prefix(10)), forKey: key)
        NSDocumentController.shared.noteNewRecentDocumentURL(url)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    private static let appActions: Set<String> = ["about", "check-updates", "report-error", "support"]
    var windows: [FormWindow] = []
    var settingsWindow: FormWindow?
    var openedFile = false
    var relaunchFiles: [String]?

    func application(_ application: NSApplication, open urls: [URL]) {
        openedFile = true
        urls.forEach(open)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        DispatchQueue.main.async { if !self.openedFile { self.openEmptyWindow() } }
    }

    func applicationShouldOpenUntitledFile(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { openEmptyWindow() }
        return true
    }

    @discardableResult
    func openEmptyWindow() -> FormWindow {
        let form = FormWindow(file: nil)
        track(form)
        return form
    }

    @objc func openSettings(_ sender: Any?) {
        if let settingsWindow {
            settingsWindow.window.makeKeyAndOrderFront(nil)
        } else {
            let form = FormWindow(file: nil, kind: .settings)
            form.onClose = { [weak self] in self?.settingsWindow = nil }
            settingsWindow = form
        }
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        windows.forEach { $0.stopServer() }
        settingsWindow?.stopServer()
        startPendingInstall()
    }

    private func startPendingInstall() {
        let installer = Process()
        installer.executableURL = Bundle.main.resourceURL!.appendingPathComponent("zfo-server/zfo-server")
        installer.arguments = ["--install-update", String(getpid())] + (relaunchFiles.map { ["--relaunch"] + $0 } ?? [])
        installer.standardInput = FileHandle.nullDevice
        installer.standardOutput = FileHandle.nullDevice
        installer.standardError = FileHandle.nullDevice
        try? installer.run()
    }

    func installUpdate(requestedBy requesting: FormWindow) {
        let documents = windows
        var unsaved: [FormWindow] = []
        let answers = DispatchGroup()
        for form in documents {
            answers.enter()
            form.hasUnsavedChanges { isUnsaved in
                if isUnsaved { unsaved.append(form) }
                answers.leave()
            }
        }
        answers.notify(queue: .main) { [weak self] in
            if let first = documents.first(where: { form in unsaved.contains { $0 === form } }) {
                if first.window.isMiniaturized { first.window.deminiaturize(nil) }
                first.window.makeKeyAndOrderFront(nil)
                requesting.refuseRestart("unsaved")
                return
            }
            self?.relaunchFiles = documents.compactMap { $0.file?.path }
            NSApp.terminate(nil)
        }
    }

    func open(_ url: URL) {
        let emptyWindows = windows.filter { $0.file == nil }
        track(FormWindow(file: url))
        RecentFiles.remember(url)
        // The request may come from the empty window's own page, so it closes once that call has returned.
        DispatchQueue.main.async { emptyWindows.forEach { $0.window.close() } }
    }

    private func track(_ form: FormWindow) {
        form.onClose = { [weak self, weak form] in self?.windows.removeAll { $0 === form } }
        form.onBecomeKey = { [weak self, weak form] in
            guard let self, let form, let index = self.windows.firstIndex(where: { $0 === form }) else { return }
            self.windows.append(self.windows.remove(at: index))
        }
        form.onOpen = { [weak self] url in
            if let url { self?.open(url) } else { self?.openDocument(nil) }
        }
        form.onInstallUpdate = { [weak self, weak form] in
            guard let self, let form else { return }
            self.installUpdate(requestedBy: form)
        }
        windows.append(form)
    }

    @objc func openDocument(_ sender: Any?) {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [UTType(filenameExtension: "zfo") ?? .data, UTType(filenameExtension: "fo") ?? .data, .pdf, .xml]
            + ["asice", "sce", "asics", "scs"].compactMap { UTType(filenameExtension: $0) }
        panel.allowsMultipleSelection = true
        if panel.runModal() == .OK {
            panel.urls.forEach(open)
        }
    }

    @objc func formAction(_ sender: NSMenuItem) {
        guard let action = sender.representedObject as? String else { return }
        guard runsWhileSettingsIsKey(action) else { return }
        if let form = windows.first(where: { $0.window.isKeyWindow }) ?? windows.last {
            if !form.window.isKeyWindow { form.window.makeKeyAndOrderFront(nil) }
            form.sendActionToPage(action)
        } else if Self.appActions.contains(action) {
            openEmptyWindow().pendingAction = action
        }
    }

    private func runsWhileSettingsIsKey(_ action: String) -> Bool {
        settingsWindow?.window.isKeyWindow != true || Self.appActions.contains(action)
    }

    private func formItem(_ title: String, _ action: String, _ key: String = "", _ modifiers: NSEvent.ModifierFlags = .command) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: #selector(formAction(_:)), keyEquivalent: key)
        item.keyEquivalentModifierMask = modifiers
        item.representedObject = action
        return item
    }

    private func submenuItem(title: String = "", _ entries: [NSMenuItem]) -> NSMenuItem {
        let item = NSMenuItem()
        item.submenu = NSMenu(title: title)
        entries.forEach(item.submenu!.addItem)
        return item
    }

    private func applicationMenu() -> NSMenuItem {
        submenuItem([
            formItem("O aplikaci Blanketa", "about"),
            formItem("Zkontrolovat aktualizace…", "check-updates"),
            .separator(),
            NSMenuItem(title: "Nastavení…", action: #selector(openSettings(_:)), keyEquivalent: ","),
            .separator(),
            formItem("Podpořit Blanketu…", "support"),
            formItem("Nahlásit chybu…", "report-error"),
            .separator(),
            NSMenuItem(title: "Ukončit Blanketu", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"),
        ])
    }

    private func fileMenu() -> NSMenuItem {
        submenuItem(title: "Soubor", [
            NSMenuItem(title: "Otevřít…", action: #selector(openDocument(_:)), keyEquivalent: "o"),
            .separator(),
            formItem("Uložit bez podpisu", "save-plain", "s"),
            formItem("Podepsat a uložit…", "save", "s", [.command, .shift]),
            .separator(),
            formItem("Tisk…", "print", "p"),
            formItem("Uložit jako PDF…", "save-pdf"),
            formItem("Připravit k odeslání…", "prepare-submission"),
            .separator(),
            NSMenuItem(title: "Zavřít", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"),
        ])
    }

    private func editMenu() -> NSMenuItem {
        submenuItem(title: "Úpravy", [
            NSMenuItem(title: "Zpět", action: Selector(("undo:")), keyEquivalent: "z"),
            NSMenuItem(title: "Vyjmout", action: #selector(NSText.cut(_:)), keyEquivalent: "x"),
            NSMenuItem(title: "Kopírovat", action: #selector(NSText.copy(_:)), keyEquivalent: "c"),
            NSMenuItem(title: "Vložit", action: #selector(NSText.paste(_:)), keyEquivalent: "v"),
            NSMenuItem(title: "Vybrat vše", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"),
            .separator(),
            formItem("Najít…", "find", "f"),
            formItem("Najít další", "find-next", "g"),
            formItem("Najít předchozí", "find-previous", "g", [.command, .shift]),
        ])
    }

    private func formMenu() -> NSMenuItem {
        let f9Key = String(Character(UnicodeScalar(NSF9FunctionKey)!))
        let backspaceKey = String(Character(UnicodeScalar(NSBackspaceCharacter)!))
        return submenuItem(title: "Formulář", [
            formItem("Přepočítat hodnoty", "recalc", f9Key, []),
            formItem("Zkontrolovat formulář", "check", f9Key, .shift),
            .separator(),
            formItem("Obnovit výchozí hodnotu pole", "reset-field", backspaceKey, [.command, .shift]),
            formItem("Obnovit výchozí hodnoty v celém formuláři…", "reset"),
            .separator(),
            formItem("Import dat do formuláře…", "import-data"),
            formItem("Uložit data do souboru…", "export-data"),
        ])
    }

    private func viewMenu() -> NSMenuItem {
        submenuItem(title: "Zobrazení", [
            formItem("Zvětšit", "zoom-in", "+"),
            formItem("Zmenšit", "zoom-out", "-"),
            formItem("Přizpůsobit šířce okna", "zoom-fit"),
            .separator(),
            formItem("Nápověda k poli", "help", "1", [.command, .option]),
            formItem("Informace o formuláři a certifikátech", "panel", "2", [.command, .option]),
        ])
    }

    private func buildMenu() {
        let main = NSMenu()
        [applicationMenu(), fileMenu(), editMenu(), formMenu(), viewMenu()].forEach(main.addItem)
        NSApp.mainMenu = main
    }
}

extension AppDelegate: NSMenuItemValidation {
    func validateMenuItem(_ menuItem: NSMenuItem) -> Bool {
        guard menuItem.action == #selector(formAction(_:)), let action = menuItem.representedObject as? String else { return true }
        return runsWhileSettingsIsKey(action)
    }
}

// AppKit shows its own open panel at launch for apps with document types; the empty window replaces it.
UserDefaults.standard.register(defaults: ["NSShowAppCentricOpenPanelInsteadOfUntitledFile": false])
let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
