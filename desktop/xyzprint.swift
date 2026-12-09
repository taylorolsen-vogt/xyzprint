// xyzprint as a Mac app (built like Clien's): one window on the local xyzprint server. Opening the app starts the
// server if it is not already running and stops it again on quit, so there is no terminal to keep open. The
// server runs from a login shell so it sees the same PATH as a terminal (python3, PrusaSlicer).
import Cocoa
import WebKit

let appURL = URL(string: "http://127.0.0.1:8772/")!
let projectPath = Bundle.main.object(forInfoDictionaryKey: "XYZPrintProjectPath") as? String
  ?? (NSHomeDirectory() as NSString).appendingPathComponent("xyzprint")
let logPath = (NSHomeDirectory() as NSString).appendingPathComponent("Library/Logs/xyzprint/server.log")

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
  var window: NSWindow!
  var webView: WKWebView!
  var server: Process?

  func applicationDidFinishLaunching(_ notification: Notification) {
    buildMenu()
    let configuration = WKWebViewConfiguration()
    configuration.preferences.setValue(true, forKey: "developerExtrasEnabled")
    webView = WKWebView(frame: .zero, configuration: configuration)
    webView.navigationDelegate = self
    webView.uiDelegate = self
    window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1440, height: 900),
                      styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
    window.title = "xyzprint"
    window.contentView = webView
    window.center()
    window.setFrameAutosaveName("XYZPrintMain")
    window.makeKeyAndOrderFront(nil)
    showMessage("Starting xyzprint…")
    NSApp.activate(ignoringOtherApps: true)
    ensureServer { [weak self] ready in
      guard let self else { return }
      if ready { self.webView.load(URLRequest(url: appURL)) }
      else { self.showMessage("xyzprint's server did not start.", detail: "See \(logPath)") }
    }
  }

  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
  func applicationWillTerminate(_ notification: Notification) { stopServer() }

  // MARK: Server

  func isUp(_ done: @escaping (Bool) -> Void) {
    var request = URLRequest(url: appURL.appendingPathComponent("api/files"))
    request.timeoutInterval = 1.5
    URLSession.shared.dataTask(with: request) { _, response, _ in
      done((response as? HTTPURLResponse)?.statusCode == 200)
    }.resume()
  }

  func ensureServer(_ done: @escaping (Bool) -> Void) {
    isUp { up in
      if up { return DispatchQueue.main.async { done(true) } }
      DispatchQueue.main.async {
        self.startServer()
        self.waitForServer(attempts: 60, done)
      }
    }
  }

  func waitForServer(attempts: Int, _ done: @escaping (Bool) -> Void) {
    isUp { up in
      DispatchQueue.main.async {
        if up { return done(true) }
        if attempts <= 0 || self.server?.isRunning == false { return done(false) }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.waitForServer(attempts: attempts - 1, done) }
      }
    }
  }

  func startServer() {
    try? FileManager.default.createDirectory(atPath: (logPath as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
    if !FileManager.default.fileExists(atPath: logPath) { FileManager.default.createFile(atPath: logPath, contents: nil) }
    let log = FileHandle(forWritingAtPath: logPath)
    log?.seekToEndOfFile()
    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/bin/zsh")
    process.arguments = ["-lc", "cd \"$XYZPRINT_DIR\" && exec python3 -m xyzprint ui"]
    var environment = ProcessInfo.processInfo.environment
    environment["XYZPRINT_DIR"] = projectPath
    process.environment = environment
    process.standardOutput = log
    process.standardError = log
    process.standardInput = FileHandle.nullDevice
    do {
      try process.run()
      server = process
    } catch {
      showMessage("Could not start xyzprint's server.", detail: error.localizedDescription)
    }
  }

  func stopServer() {
    guard let process = server, process.isRunning else { return }
    process.terminate()
    process.waitUntilExit()
    server = nil
  }

  @objc func restartServer(_ sender: Any?) {
    showMessage("Restarting xyzprint…")
    stopServer()
    let finder = Process()
    finder.executableURL = URL(fileURLWithPath: "/usr/sbin/lsof")
    finder.arguments = ["-ti", "tcp:8772", "-sTCP:LISTEN"]
    let pipe = Pipe()
    finder.standardOutput = pipe
    try? finder.run()
    finder.waitUntilExit()
    let pids = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
    for pid in pids.split(separator: "\n").compactMap({ Int32($0) }) { kill(pid, SIGTERM) }
    DispatchQueue.main.asyncAfter(deadline: .now() + 1.0) {
      self.ensureServer { ready in
        if ready { self.webView.load(URLRequest(url: appURL)) }
        else { self.showMessage("xyzprint's server did not start.", detail: "See \(logPath)") }
      }
    }
  }

  @objc func showLog(_ sender: Any?) { NSWorkspace.shared.open(URL(fileURLWithPath: logPath)) }
  @objc func showPrintFolder(_ sender: Any?) {
    // the server knows which folder it lists (config.json, $XYZPRINT_FOLDER or ~/xyzprint/models)
    URLSession.shared.dataTask(with: appURL.appendingPathComponent("api/files")) { data, _, _ in
      guard let data, let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
            let folder = json["folder"] as? String else { return }
      DispatchQueue.main.async { NSWorkspace.shared.open(URL(fileURLWithPath: folder)) }
    }.resume()
  }
  @objc func openInBrowser(_ sender: Any?) { NSWorkspace.shared.open(webView.url ?? appURL) }

  func showMessage(_ text: String, detail: String = "") {
    let html = """
    <html><body style="margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;font:600 18px -apple-system;background:#f4f5f7;color:#1d2330">
    <div style="font:700 44px -apple-system;margin-bottom:14px">xyz<span style="color:#1f6fd1">print</span></div>
    <div>\(text)</div><div style="font-weight:400;font-size:13px;color:#6b7380;margin-top:8px">\(detail)</div></body></html>
    """
    webView.loadHTMLString(html, baseURL: nil)
  }

  // MARK: Web view

  func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
    if (error as NSError).code == NSURLErrorCancelled { return }
    showMessage("xyzprint's server is not answering.", detail: "Choose xyzprint › Restart Server to start it again.")
  }

  func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
               decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
    // a file dropped outside the drop handler must not replace the app with the file
    if let url = navigationAction.request.url, url.isFileURL { return decisionHandler(.cancel) }
    decisionHandler(.allow)
  }

  func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
               completionHandler: @escaping ([URL]?) -> Void) {
    let panel = NSOpenPanel()
    panel.allowsMultipleSelection = parameters.allowsMultipleSelection
    panel.canChooseDirectories = false
    panel.allowedContentTypes = []
    panel.begin { result in completionHandler(result == .OK ? panel.urls : nil) }
  }

  func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
               completionHandler: @escaping () -> Void) {
    let alert = NSAlert()
    alert.messageText = message
    alert.runModal()
    completionHandler()
  }

  func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
               completionHandler: @escaping (Bool) -> Void) {
    let alert = NSAlert()
    let parts = message.components(separatedBy: "\n\n")
    alert.messageText = parts[0]
    if parts.count > 1 { alert.informativeText = parts.dropFirst().joined(separator: "\n\n") }
    alert.addButton(withTitle: "OK")
    alert.addButton(withTitle: "Cancel")
    completionHandler(alert.runModal() == .alertFirstButtonReturn)
  }

  // MARK: Menus

  func buildMenu() {
    let main = NSMenu()
    func add(_ title: String, _ build: (NSMenu) -> Void) {
      let item = NSMenuItem()
      let menu = NSMenu(title: title)
      build(menu)
      item.submenu = menu
      main.addItem(item)
    }
    add("xyzprint") { menu in
      menu.addItem(withTitle: "About xyzprint", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
      menu.addItem(.separator())
      menu.addItem(withTitle: "Show Print Folder", action: #selector(showPrintFolder(_:)), keyEquivalent: "")
      menu.addItem(withTitle: "Restart Server", action: #selector(restartServer(_:)), keyEquivalent: "R").keyEquivalentModifierMask = [.command, .shift]
      menu.addItem(withTitle: "Show Server Log", action: #selector(showLog(_:)), keyEquivalent: "")
      menu.addItem(.separator())
      menu.addItem(withTitle: "Hide xyzprint", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
      menu.addItem(withTitle: "Quit xyzprint", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
    }
    add("Edit") { menu in
      menu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
      menu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
      menu.addItem(.separator())
      menu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
      menu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
      menu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
      menu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
    }
    add("View") { menu in
      menu.addItem(withTitle: "Reload", action: #selector(WKWebView.reload(_:)), keyEquivalent: "r")
      menu.addItem(withTitle: "Open in Browser", action: #selector(openInBrowser(_:)), keyEquivalent: "o").keyEquivalentModifierMask = [.command, .shift]
    }
    add("Window") { menu in
      menu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
      menu.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
      NSApp.windowsMenu = menu
    }
    NSApp.mainMenu = main
  }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
