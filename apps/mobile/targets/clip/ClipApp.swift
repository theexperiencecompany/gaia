import Security
import SwiftUI
import UIKit

/// GAIA's App Clip: a sign-in link from a chat, opened on an iPhone without the app. The real
/// site to sign in on, then back to the chat. A phone with the app opens the link there instead.
@main struct ClipApp: App {
  @StateObject private var flow = Flow()
  var body: some Scene {
    WindowGroup {
      Status(flow: flow)
        .onContinueUserActivity(NSUserActivityTypeBrowsingWeb) { flow.open($0.webpageURL) }
        .onOpenURL { flow.open($0) }
        .task {
          #if DEBUG
            // How Xcode hands a clip its link: no page on the web is set up for a build of one's own.
            let given = ProcessInfo.processInfo.environment["_XCAppClipURL"].flatMap(URL.init)
            if flow.step == .waiting, let given { flow.open(given) }
          #endif
        }
    }
  }
}

struct SignIn: Decodable { let url: URL; let sites: [String] }
struct Answer: Decodable { let status: String?; let confirm_number: String? }

/// The secret this phone names itself to GAIA by, made once and kept in its keychain.
enum Phone {
  private static let query: [CFString: Any] = [
    kSecClass: kSecClassGenericPassword, kSecAttrService: "io.heygaia.phone", kSecAttrAccount: "secret",
  ]
  static func secret() throws -> String {
    var found: CFTypeRef?
    let asked = query.merging([kSecReturnData: true]) { $1 }
    if SecItemCopyMatching(asked as CFDictionary, &found) == errSecSuccess, let kept = found as? Data {
      return String(decoding: kept, as: UTF8.self)
    }
    var bytes = [UInt8](repeating: 0, count: 32)
    guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else { throw URLError(.unknown) }
    let made = bytes.map { String(format: "%02x", $0) }.joined()
    let added = query.merging([
      kSecValueData: Data(made.utf8), kSecAttrAccessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
    ]) { $1 }
    guard SecItemAdd(added as CFDictionary, nil) == errSecSuccess else { throw URLError(.unknown) }
    return made
  }
}

@MainActor final class Flow: ObservableObject {
  enum Step: Equatable { case waiting, loading, signingIn(String), sending, confirm(String), done, closed, failed(String) }
  @Published var step = Step.waiting
  private var link: URL?
  private let api: URL = {
    #if DEBUG
      if let own = ProcessInfo.processInfo.environment["GAIA_API_URL"].flatMap(URL.init) { return own }
    #endif
    return URL(string: "https://api.heygaia.io/api/v1")!
  }()

  func open(_ url: URL?) {
    guard let url, url.lastPathComponent.count > 5 else { return }
    link = url
    Task { await start() }
  }

  private var base: URL { api.appendingPathComponent("browser/live/\(link?.lastPathComponent ?? "")") }

  func start() async {
    step = .loading
    do {
      let (data, response) = try await URLSession.shared.data(from: base.appendingPathComponent("sign-in"))
      guard (response as? HTTPURLResponse)?.statusCode == 200 else {
        step = .failed("This link has expired. Ask GAIA for a new one."); return
      }
      present(try JSONDecoder().decode(SignIn.self, from: data))
    } catch { step = .failed("GAIA could not be reached. Check your internet and try again.") }
  }

  private func present(_ page: SignIn) {
    step = .signingIn(page.sites.first ?? "the site")
    let screen = SignInViewController(url: page.url, sites: page.sites) { [weak self] login in
      guard let self else { return }
      guard var login else { self.step = .closed; return }
      login["cookies"] = (login["cookies"] as? [[String: Any]] ?? []).filter { cookie in
        let host = (cookie["domain"] as? String ?? "").lowercased().trimmingCharacters(in: ["."])
        return page.sites.contains { host == $0 || host.hasSuffix(".\($0)") }
      }
      Task { await self.send(login) }
    }
    let sheet = UINavigationController(rootViewController: screen)
    sheet.modalPresentationStyle = .fullScreen
    let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
    let root = scene?.keyWindow?.rootViewController
    // A newer link takes the place of one never finished.
    if let unfinished = (root?.presentedViewController as? UINavigationController)?.viewControllers.first
      as? SignInViewController {
      unfinished.giveUp { $0?.present(sheet, animated: false) }
    } else {
      root?.present(sheet, animated: false)
    }
  }

  private func send(_ login: [String: Any]) async {
    step = .sending
    let kept = (try? JSONSerialization.jsonObject(with: Data((login["localStorage"] as? String ?? "[]").utf8))) as? [[String]] ?? []
    let body: [String: Any] = [
      "url": login["url"] ?? "", "cookies": login["cookies"] ?? [],
      "origins": kept.isEmpty ? [] : [[
        "origin": login["origin"] ?? "", "localStorage": kept.map { ["name": $0[0], "value": $0[1]] },
      ]],
    ]
    var request = URLRequest(url: base.appendingPathComponent("login"))
    request.httpMethod = "POST"
    request.setValue("application/json", forHTTPHeaderField: "content-type")
    do {
      request.setValue(try Phone.secret(), forHTTPHeaderField: "X-GAIA-Phone")
      request.httpBody = try JSONSerialization.data(withJSONObject: body)
      let (data, response) = try await URLSession.shared.data(for: request)
      if (response as? HTTPURLResponse)?.statusCode == 200 {
        let answer = try JSONDecoder().decode(Answer.self, from: data)
        step = answer.confirm_number.map(Step.confirm) ?? .done; return
      }
      let said = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
      step = .failed(said?["detail"] as? String ?? said?["message"] as? String ?? "GAIA could not use this sign-in.")
    } catch { step = .failed("GAIA could not be reached. Check your internet and try again.") }
  }
}

struct Status: View {
  @ObservedObject var flow: Flow
  var body: some View {
    VStack(spacing: 14) {
      switch flow.step {
      case .waiting, .loading, .signingIn, .sending:
        ProgressView().controlSize(.large)
        Text(flow.step == .sending ? "Handing it to GAIA" : "Opening the site").foregroundStyle(.secondary)
      case .confirm(let number):
        let shown = "\(number.prefix(3)) \(number.suffix(3))"
        Text("One last step").font(.title2.bold())
        Text("Send this number to GAIA in your chat, so it knows this phone is yours. You only do this once.")
          .foregroundStyle(.secondary)
        Text(shown).font(.system(size: 44, weight: .semibold, design: .rounded)).monospacedDigit().padding(.vertical, 8)
          .accessibilityLabel(number.map(String.init).joined(separator: " "))
        Button("Copy it") { UIPasteboard.general.string = "My phone shows \(shown)" }.buttonStyle(.borderedProminent)
        Text("Only send it to GAIA. Never give it to a person.").font(.footnote).foregroundStyle(.secondary)
      case .done:
        Image(systemName: "checkmark.circle.fill").font(.system(size: 60)).foregroundStyle(.green)
        Text("You're signed in").font(.title2.bold())
        Text("Go back to your chat. GAIA is carrying on.").foregroundStyle(.secondary)
      case .closed:
        Text("Not signed in yet").font(.title2.bold())
        Button("Open the site again") { Task { await flow.start() } }.buttonStyle(.borderedProminent)
      case .failed(let why):
        Text("That didn't work").font(.title2.bold())
        Text(why).foregroundStyle(.secondary)
        Button("Try again") { Task { await flow.start() } }.buttonStyle(.borderedProminent)
      }
    }.multilineTextAlignment(.center).padding(32)
  }
}
