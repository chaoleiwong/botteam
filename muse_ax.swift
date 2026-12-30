import AppKit
import ApplicationServices
import Foundation

let museBundleID = "com.meta.endo"
let museAppPath = "/Applications/Muse.app"

struct CheckResult: Codable {
    let ax_trusted: Bool
    let muse_installed: Bool
    let muse_running: Bool
    let pid: Int32?
    let window_count: Int
    let composer_found: Bool
    let message: String
}

struct SendResult: Codable {
    let ok: Bool
    let pid: Int32?
    let method: String
    let reply: String
    let elapsed_ms: Int
    let error: String?
}

func jsonOut<T: Encodable>(_ val: T) {
    let enc = JSONEncoder()
    enc.outputFormatting = [.prettyPrinted, .sortedKeys]
    if let data = try? enc.encode(val), let s = String(data: data, encoding: .utf8) {
        print(s)
    }
}

func checkAXTrusted(prompt: Bool) -> Bool {
    if prompt {
        let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
        let opts = [key: true] as CFDictionary
        return AXIsProcessTrustedWithOptions(opts)
    }
    return AXIsProcessTrusted()
}

func axAttr(_ elem: AXUIElement, _ attr: String) -> CFTypeRef? {
    var val: CFTypeRef?
    let err = AXUIElementCopyAttributeValue(elem, attr as CFString, &val)
    return err == .success ? val : nil
}

func axString(_ elem: AXUIElement, _ attr: String) -> String {
    guard let val = axAttr(elem, attr) else { return "" }
    if let s = val as? String { return s }
    if let n = val as? NSNumber { return n.stringValue }
    if CFGetTypeID(val) == AXValueGetTypeID() {
        return ""
    }
    return String(describing: val)
}

func axBool(_ elem: AXUIElement, _ attr: String) -> Bool? {
    guard let val = axAttr(elem, attr) else { return nil }
    if let b = val as? Bool { return b }
    if let n = val as? NSNumber { return n.boolValue }
    return nil
}

func axChildren(_ elem: AXUIElement, _ attr: String = kAXChildrenAttribute as String) -> [AXUIElement] {
    guard let val = axAttr(elem, attr) else { return [] }
    if let arr = val as? [AXUIElement] { return arr }
    return []
}

func axFrame(_ elem: AXUIElement) -> CGRect {
    var pt = CGPoint.zero
    var sz = CGSize.zero
    if let pVal = axAttr(elem, kAXPositionAttribute as String),
       CFGetTypeID(pVal) == AXValueGetTypeID() {
        AXValueGetValue(pVal as! AXValue, .cgPoint, &pt)
    }
    if let sVal = axAttr(elem, kAXSizeAttribute as String),
       CFGetTypeID(sVal) == AXValueGetTypeID() {
        AXValueGetValue(sVal as! AXValue, .cgSize, &sz)
    }
    return CGRect(origin: pt, size: sz)
}

func enableWebAccessibility(_ appElem: AXUIElement) {
    AXUIElementSetAttributeValue(appElem, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
    AXUIElementSetAttributeValue(appElem, "AXManualAccessibility" as CFString, kCFBooleanTrue)
}

func findOrLaunchMuse(launchIfNeeded: Bool) -> NSRunningApplication? {
    let running = NSRunningApplication.runningApplications(withBundleIdentifier: museBundleID)
    if let app = running.first {
        return app
    }
    guard launchIfNeeded, FileManager.default.fileExists(atPath: museAppPath) else {
        return nil
    }
    let url = URL(fileURLWithPath: museAppPath)
    let cfg = NSWorkspace.OpenConfiguration()
    cfg.activates = true
    let sem = DispatchSemaphore(value: 0)
    var launchedApp: NSRunningApplication?
    NSWorkspace.shared.openApplication(at: url, configuration: cfg) { app, _ in
        launchedApp = app
        sem.signal()
    }
    _ = sem.wait(timeout: .now() + 10.0)
    Thread.sleep(forTimeInterval: 2.0)
    return launchedApp ?? NSRunningApplication.runningApplications(withBundleIdentifier: museBundleID).first
}

struct NodeInfo {
    let elem: AXUIElement
    let depth: Int
    let index: Int
    let role: String
    let subrole: String
    let title: String
    let desc: String
    let placeholder: String
    let value: String
    let domId: String
    let enabled: Bool
    let editable: Bool
    let frame: CGRect
}

func walkTree(_ root: AXUIElement, maxDepth: Int = 18, maxNodes: Int = 4000) -> [NodeInfo] {
    var results: [NodeInfo] = []
    var visited = Set<CFHashCode>()
    var counter = 0

    func dfs(_ el: AXUIElement, _ depth: Int) {
        if depth > maxDepth || counter >= maxNodes { return }
        let h = CFHash(el)
        // Note: CFHash on AXUIElement can collide only for identical elements; guard depth cycles
        if visited.contains(h) && depth > 1 { return }
        visited.insert(h)

        let role = axString(el, kAXRoleAttribute as String)
        let subrole = axString(el, kAXSubroleAttribute as String)
        let title = axString(el, kAXTitleAttribute as String)
        let desc = axString(el, kAXDescriptionAttribute as String)
        let placeholder = axString(el, kAXPlaceholderValueAttribute as String)
        let value = axString(el, kAXValueAttribute as String)
        let domId = axString(el, "AXDOMIdentifier")
        let enabled = axBool(el, kAXEnabledAttribute as String) ?? true
        let editable = axBool(el, "AXEditable") ?? (role == "AXTextArea" || role == "AXTextField")
        let frame = axFrame(el)

        counter += 1
        results.append(NodeInfo(
            elem: el, depth: depth, index: counter,
            role: role, subrole: subrole, title: title, desc: desc,
            placeholder: placeholder, value: value, domId: domId,
            enabled: enabled, editable: editable, frame: frame
        ))

        var kids = axChildren(el, kAXChildrenAttribute as String)
        if role == "AXApplication" && kids.isEmpty {
            kids = axChildren(el, kAXWindowsAttribute as String)
        } else if role == "AXApplication" {
            let wins = axChildren(el, kAXWindowsAttribute as String)
            for w in wins where !kids.contains(where: { CFEqual($0, w) }) {
                kids.insert(w, at: 0)
            }
        }
        let visibleKids = axChildren(el, "AXVisibleChildren")
        for vk in visibleKids where !kids.contains(where: { CFEqual($0, vk) }) {
            kids.append(vk)
        }
        let contents = axChildren(el, kAXContentsAttribute as String)
        for ck in contents where !kids.contains(where: { CFEqual($0, ck) }) {
            kids.append(ck)
        }

        for child in kids {
            dfs(child, depth + 1)
        }
    }

    dfs(root, 0)
    return results
}

func findComposer(_ nodes: [NodeInfo]) -> NodeInfo? {
    let composerLabels = ["消息", "输入消息", "询问", "发送消息", "message", "ask muse", "ask anything", "type a message", "prompt"]
    let candidates = nodes.filter { n in
        guard n.enabled else { return false }
        if n.role == "AXWebArea" || n.role == "AXWindow" || n.role == "AXApplication" { return false }
        let l = labelText(n).lowercased()
        let hasComposerLabel = composerLabels.contains(where: { kw in
            n.title.lowercased() == kw || n.desc.lowercased() == kw || n.placeholder.lowercased().contains(kw) || (kw.count >= 4 && l.contains(kw))
        })
        let isInputRole = (n.role == "AXTextArea" || n.role == "AXTextField" || n.role == "AXComboBox" || n.editable || (hasComposerLabel && n.role == "AXGroup"))
        if !isInputRole { return false }
        if n.frame.width < 50 || n.frame.height < 10 { return false }
        return true
    }
    return candidates.sorted { a, b in
        let aScore = (a.role == "AXTextArea" ? 4 : 0) + (a.role == "AXTextField" ? 3 : 0) + (a.editable ? 2 : 0)
        let bScore = (b.role == "AXTextArea" ? 4 : 0) + (b.role == "AXTextField" ? 3 : 0) + (b.editable ? 2 : 0)
        if aScore != bScore { return aScore > bScore }
        return (a.frame.origin.y + a.frame.width * 0.1) > (b.frame.origin.y + b.frame.width * 0.1)
    }.first
}

func labelText(_ n: NodeInfo) -> String {
    return [n.title, n.desc, n.value, n.placeholder].joined(separator: " ").trimmingCharacters(in: .whitespacesAndNewlines)
}

func findSendButton(_ nodes: [NodeInfo], composer: NodeInfo?) -> NodeInfo? {
    let sendKeywords = ["发送消息", "发送给 muse", "不带附件发送", "发送", "send message", "send"]
    let excludeKeywords = ["发送报告", "发送反馈", "send report", "send feedback", "share", "分享"]
    let buttons = nodes.filter { $0.role == "AXButton" && $0.enabled }
    for b in buttons {
        let l = labelText(b).lowercased()
        if excludeKeywords.contains(where: { l.contains($0) }) { continue }
        if sendKeywords.contains(where: { l == $0 || l.contains($0) }) {
            return b
        }
    }
    // Geometric fallback: enabled button close to composer's right/bottom edge
    if let comp = composer {
        let nearby = buttons.filter { b in
            let dy = abs(b.frame.midY - comp.frame.midY)
            let dx = b.frame.midX - comp.frame.midX
            return dy < max(comp.frame.height * 1.5, 90) && dx > 0 && b.frame.width > 12 && b.frame.width < 140
        }
        return nearby.sorted { $0.frame.maxX > $1.frame.maxX }.first
    }
    return nil
}

func isGenerating(_ nodes: [NodeInfo]) -> Bool {
    let stopKeywords = ["停止生成", "停止回复", "仍在发送中", "stop generating", "stop response"]
    for n in nodes where n.role == "AXButton" || n.role == "AXStaticText" {
        let l = labelText(n).lowercased()
        if stopKeywords.contains(where: { l.contains($0) }) {
            return true
        }
        if n.role == "AXButton" && (l == "stop" || l == "停止") {
            return true
        }
    }
    return false
}

func clickPoint(_ pt: CGPoint) {
    let src = CGEventSource(stateID: .hidSystemState)
    if let down = CGEvent(mouseEventSource: src, mouseType: .leftMouseDown, mouseCursorPosition: pt, mouseButton: .left),
       let up = CGEvent(mouseEventSource: src, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left) {
        down.post(tap: .cghidEventTap)
        Thread.sleep(forTimeInterval: 0.04)
        up.post(tap: .cghidEventTap)
    }
}

func sendKey(_ keyCode: CGKeyCode, flags: CGEventFlags = []) {
    let src = CGEventSource(stateID: .hidSystemState)
    if let down = CGEvent(keyboardEventSource: src, virtualKey: keyCode, keyDown: true),
       let up = CGEvent(keyboardEventSource: src, virtualKey: keyCode, keyDown: false) {
        down.flags = flags
        up.flags = flags
        down.post(tap: .cghidEventTap)
        Thread.sleep(forTimeInterval: 0.04)
        up.post(tap: .cghidEventTap)
    }
}

func pasteTextViaClipboard(_ text: String, composer: NodeInfo, app: NSRunningApplication) {
    let pb = NSPasteboard.general
    let backupString = pb.string(forType: .string)

    app.activate()
    Thread.sleep(forTimeInterval: 0.25)

    AXUIElementSetAttributeValue(composer.elem, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    if composer.frame.width > 10 && composer.frame.height > 10 {
        let center = CGPoint(x: composer.frame.midX, y: composer.frame.midY)
        clickPoint(center)
        Thread.sleep(forTimeInterval: 0.15)
    }

    pb.clearContents()
    pb.setString(text, forType: .string)
    Thread.sleep(forTimeInterval: 0.08)

    // Cmd+A then Cmd+V
    sendKey(0, flags: .maskCommand)  // 'a'
    Thread.sleep(forTimeInterval: 0.06)
    sendKey(9, flags: .maskCommand)  // 'v'
    Thread.sleep(forTimeInterval: 0.25)

    // Restore original clipboard string if there was one
    pb.clearContents()
    if let old = backupString {
        pb.setString(old, forType: .string)
    }
}

func extractTextBlocks(_ nodes: [NodeInfo], composer: NodeInfo?) -> [String] {
    let ignoreExact: Set<String> = [
        "Muse", "You", "你", "发送", "发送消息", "新对话", "新建对话", "New chat", "Send",
        "Ask Muse privately", "Send messages"
    ]
    let compX = composer?.frame.minX ?? 200.0
    var blocks: [String] = []
    for n in nodes {
        if let comp = composer, CFEqual(n.elem, comp.elem) { continue }
        if n.role == "AXStaticText" || (n.role == "AXHeading" && !n.title.isEmpty) {
            // Skip narrow left sidebar items if main composer is shifted right
            if compX > 220 && n.frame.maxX > 0 && n.frame.maxX < compX - 30 {
                continue
            }
            let raw = (!n.value.isEmpty ? n.value : (!n.title.isEmpty ? n.title : n.desc))
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if raw.isEmpty { continue }
            if ignoreExact.contains(raw) { continue }
            // Filter short timestamps like "7:28 PM" or "19:28"
            if raw.count <= 10 && raw.range(of: #"^\d{1,2}:\d{2}(\s*[AP]M)?$"#, options: .regularExpression) != nil {
                continue
            }
            if blocks.last != raw {
                blocks.append(raw)
            }
        }
    }
    return blocks
}

func ensureWindowReady(_ app: NSRunningApplication, appElem: AXUIElement) {
    enableWebAccessibility(appElem)
    var wins = axChildren(appElem, kAXWindowsAttribute as String)
    if wins.isEmpty {
        app.activate()
        if let url = URL(string: "hatch://") {
            NSWorkspace.shared.open(url)
        }
        Thread.sleep(forTimeInterval: 1.5)
        enableWebAccessibility(appElem)
        wins = axChildren(appElem, kAXWindowsAttribute as String)
    }
    if let w = wins.first {
        if axBool(w, kAXMinimizedAttribute as String) == true {
            AXUIElementSetAttributeValue(w, kAXMinimizedAttribute as CFString, kCFBooleanFalse)
            Thread.sleep(forTimeInterval: 0.4)
        }
    }
}

let args = CommandLine.arguments
let cmd = args.count > 1 ? args[1] : "check"

if cmd == "check" {
    let prompt = args.contains("--prompt")
    let trusted = checkAXTrusted(prompt: prompt)
    let installed = FileManager.default.fileExists(atPath: museAppPath)
    let runningApp = NSRunningApplication.runningApplications(withBundleIdentifier: museBundleID).first
    var winCount = 0
    var compFound = false
    if trusted, let app = runningApp {
        let appElem = AXUIElementCreateApplication(app.processIdentifier)
        enableWebAccessibility(appElem)
        Thread.sleep(forTimeInterval: 0.3)
        winCount = axChildren(appElem, kAXWindowsAttribute as String).count
        let nodes = walkTree(appElem, maxDepth: 16)
        compFound = (findComposer(nodes) != nil)
    }
    let msg: String
    if !trusted {
        msg = "当前终端/宿主进程未获得 macOS 辅助功能（Accessibility）授权。请在「系统设置 → 隐私与安全性 → 系统与 App 保护覆盖（或辅助功能）」中勾选当前终端（如 Terminal / iTerm / Antigravity），或运行 `botteam doctor --prompt-ax` 触发系统授权弹窗。"
    } else if !installed {
        msg = "未找到 /Applications/Muse.app"
    } else if runningApp == nil {
        msg = "辅助功能已就绪；Muse.app 当前未启动（执行任务时将自动唤醒）。"
    } else {
        msg = "辅助功能与 Muse.app 均已就绪（窗口数: \(winCount), 输入框识别: \(compFound)）。"
    }
    jsonOut(CheckResult(
        ax_trusted: trusted,
        muse_installed: installed,
        muse_running: runningApp != nil,
        pid: runningApp?.processIdentifier,
        window_count: winCount,
        composer_found: compFound,
        message: msg
    ))
    exit(trusted && installed ? 0 : 2)
} else if cmd == "dump" {
    if !checkAXTrusted(prompt: args.contains("--prompt")) {
        fputs("ERROR: macOS Accessibility permission not granted (-25211).\n", stderr)
        exit(2)
    }
    guard let app = findOrLaunchMuse(launchIfNeeded: true) else {
        fputs("ERROR: Muse.app not found or failed to launch.\n", stderr)
        exit(3)
    }
    let appElem = AXUIElementCreateApplication(app.processIdentifier)
    ensureWindowReady(app, appElem: appElem)
    Thread.sleep(forTimeInterval: 0.6)
    let nodes = walkTree(appElem, maxDepth: 18)
    for n in nodes {
        let indent = String(repeating: "  ", count: n.depth)
        let f = "(\(Int(n.frame.origin.x)),\(Int(n.frame.origin.y)) \(Int(n.frame.width))x\(Int(n.frame.height)))"
        var parts: [String] = ["\(n.index)", "\(indent)\(n.role)"]
        if !n.subrole.isEmpty { parts.append("[\(n.subrole)]") }
        if !n.title.isEmpty { parts.append("title=\(n.title.debugDescription)") }
        if !n.desc.isEmpty { parts.append("desc=\(n.desc.debugDescription)") }
        if !n.placeholder.isEmpty { parts.append("ph=\(n.placeholder.debugDescription)") }
        if !n.value.isEmpty {
            let v = n.value.count > 120 ? String(n.value.prefix(120)) + "..." : n.value
            parts.append("val=\(v.debugDescription)")
        }
        parts.append(f)
        print(parts.joined(separator: " | "))
    }
    exit(0)
} else if cmd == "send" {
    let start = Date()
    if !checkAXTrusted(prompt: false) {
        jsonOut(SendResult(
            ok: false, pid: nil, method: "ax", reply: "",
            elapsed_ms: 0,
            error: "未获得 macOS 辅助功能（Accessibility）权限。请在「系统设置 → 隐私与安全性 → 系统与 App 保护覆盖（或辅助功能）」中允许当前终端/应用控制电脑，或先执行 `botteam doctor --prompt-ax`。"
        ))
        exit(2)
    }
    var promptFile = ""
    var timeoutSec = 120.0
    var newChat = false
    var i = 2
    while i < args.count {
        if args[i] == "--prompt-file" && i + 1 < args.count {
            promptFile = args[i + 1]; i += 2
        } else if args[i] == "--timeout" && i + 1 < args.count {
            timeoutSec = Double(args[i + 1]) ?? 120.0; i += 2
        } else if args[i] == "--new-chat" {
            newChat = true; i += 1
        } else {
            i += 1
        }
    }
    guard !promptFile.isEmpty,
          let promptText = try? String(contentsOfFile: promptFile, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
          !promptText.isEmpty else {
        jsonOut(SendResult(ok: false, pid: nil, method: "ax", reply: "", elapsed_ms: 0, error: "缺少有效的 --prompt-file 内容"))
        exit(1)
    }
    guard let app = findOrLaunchMuse(launchIfNeeded: true) else {
        jsonOut(SendResult(ok: false, pid: nil, method: "ax", reply: "", elapsed_ms: 0, error: "无法启动 /Applications/Muse.app"))
        exit(3)
    }
    let appElem = AXUIElementCreateApplication(app.processIdentifier)
    ensureWindowReady(app, appElem: appElem)
    Thread.sleep(forTimeInterval: 0.8)

    var nodes = walkTree(appElem, maxDepth: 18)
    if newChat {
        let newChatKeywords = ["新对话", "新建对话", "新建聊天", "new chat", "new conversation"]
        if let btn = nodes.first(where: { node in
            node.role == "AXButton" && node.enabled && newChatKeywords.contains(where: { kw in labelText(node).lowercased().contains(kw) })
        }) {
            AXUIElementPerformAction(btn.elem, kAXPressAction as CFString)
            Thread.sleep(forTimeInterval: 0.8)
            nodes = walkTree(appElem, maxDepth: 18)
        }
    }

    // Retry once with window activation if WebArea hasn't exposed composer yet
    if findComposer(nodes) == nil {
        app.activate()
        enableWebAccessibility(appElem)
        Thread.sleep(forTimeInterval: 1.2)
        nodes = walkTree(appElem, maxDepth: 18)
    }

    guard let composer = findComposer(nodes) else {
        jsonOut(SendResult(
            ok: false, pid: app.processIdentifier, method: "ax", reply: "",
            elapsed_ms: Int(Date().timeIntervalSince(start) * 1000),
            error: "在 Muse.app 窗口中未识别到输入框（可能尚未登录 Muse 或停留在引导页，请先检查 Muse.app 窗口状态，或运行 `botteam muse-ax dump` 查看节点）。"
        ))
        exit(4)
    }

    let beforeBlocks = extractTextBlocks(nodes, composer: composer)
    let beforeCountMap = beforeBlocks.reduce(into: [String: Int]()) { $0[$1, default: 0] += 1 }

    // Try pure AX value injection first; fall back to clipboard paste if value doesn't stick
    var usedMethod = "ax_value"
    AXUIElementSetAttributeValue(composer.elem, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    let setErr = AXUIElementSetAttributeValue(composer.elem, kAXValueAttribute as CFString, promptText as CFTypeRef)
    Thread.sleep(forTimeInterval: 0.25)
    let readBack = axString(composer.elem, kAXValueAttribute as String)
    if setErr != .success || readBack.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        usedMethod = "ax_clipboard_paste"
        pasteTextViaClipboard(promptText, composer: composer, app: app)
    }

    // Refresh nodes to find newly enabled Send button
    let postInputNodes = walkTree(appElem, maxDepth: 18)
    if let sendBtn = findSendButton(postInputNodes, composer: findComposer(postInputNodes) ?? composer) {
        let pressErr = AXUIElementPerformAction(sendBtn.elem, kAXPressAction as CFString)
        if pressErr != .success {
            app.activate()
            Thread.sleep(forTimeInterval: 0.1)
            sendKey(36) // Return
        } else {
            usedMethod += "+ax_press"
        }
    } else {
        app.activate()
        Thread.sleep(forTimeInterval: 0.1)
        sendKey(36) // Return
        usedMethod += "+return_key"
    }

    // If composer still contains the exact prompt after 0.6s, press Return once more
    Thread.sleep(forTimeInterval: 0.6)
    let checkNodes = walkTree(appElem, maxDepth: 18)
    if let compNow = findComposer(checkNodes) {
        let curVal = axString(compNow.elem, kAXValueAttribute as String).trimmingCharacters(in: .whitespacesAndNewlines)
        if !curVal.isEmpty && curVal == promptText {
            app.activate()
            Thread.sleep(forTimeInterval: 0.1)
            sendKey(36)
        }
    }

    // Poll until new response blocks appear and stabilize
    let deadline = Date().addingTimeInterval(timeoutSec)
    var lastCandidate = ""
    var stableTicks = 0
    let promptLines = Set(promptText.components(separatedBy: .newlines).map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty })

    while Date() < deadline {
        Thread.sleep(forTimeInterval: 0.7)
        let curNodes = walkTree(appElem, maxDepth: 18)
        let curComp = findComposer(curNodes)
        let curBlocks = extractTextBlocks(curNodes, composer: curComp)
        let generating = isGenerating(curNodes)

        // Compute blocks added beyond beforeBlocks multiset, excluding the user's own prompt text
        var rem = beforeCountMap
        var added: [String] = []
        for b in curBlocks {
            if let c = rem[b], c > 0 {
                rem[b] = c - 1
                continue
            }
            if b == promptText || promptLines.contains(b) || promptText.contains(b) && b.count > 12 {
                continue
            }
            added.append(b)
        }

        let candidate = added.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
        if !candidate.isEmpty && !generating {
            if candidate == lastCandidate {
                stableTicks += 1
                if stableTicks >= 3 {
                    jsonOut(SendResult(
                        ok: true,
                        pid: app.processIdentifier,
                        method: usedMethod,
                        reply: candidate,
                        elapsed_ms: Int(Date().timeIntervalSince(start) * 1000),
                        error: nil
                    ))
                    exit(0)
                }
            } else {
                lastCandidate = candidate
                stableTicks = 1
            }
        } else {
            if !candidate.isEmpty {
                lastCandidate = candidate
            }
            stableTicks = 0
        }
    }

    let elapsed = Int(Date().timeIntervalSince(start) * 1000)
    if !lastCandidate.isEmpty {
        jsonOut(SendResult(
            ok: true, pid: app.processIdentifier, method: usedMethod + "+timeout_partial",
            reply: lastCandidate, elapsed_ms: elapsed,
            error: "达到等待上限，返回已捕获的最新回复文本"
        ))
        exit(0)
    } else {
        jsonOut(SendResult(
            ok: false, pid: app.processIdentifier, method: usedMethod,
            reply: "", elapsed_ms: elapsed,
            error: "等待 Muse 回复超时（\(Int(timeoutSec))s），未检测到新增回复文本。"
        ))
        exit(5)
    }
} else {
    fputs("Usage: muse-ax [check [--prompt] | dump [--prompt] | send --prompt-file <path> [--new-chat] [--timeout <sec>]]\n", stderr)
    exit(1)
}
