import UIKit
import WebKit

/// The real site in a sheet: its address on top and X to leave. It closes by itself once the
/// user is in (LoginWatch); the checkmark says so for a site where that goes unnoticed.
/// Its cookies live only as long as the sheet, so nothing stays signed in on the phone.
final class SignInViewController: UIViewController, WKNavigationDelegate, WKUIDelegate,
  WKScriptMessageHandler
{
  typealias Login = [String: Any]

  /// iOS refuses passkeys for other sites in an app's web view, but still tells the page they
  /// exist. Without the API a site offers its password form instead of a button that fails.
  private static let withoutPasskeys = WKUserScript(
    source: "delete window.PublicKeyCredential;",
    injectionTime: .atDocumentStart, forMainFrameOnly: false)

  private let startURL: URL
  private let sites: [String]
  private let finish: (Login?) -> Void
  private let progress = UIProgressView(progressViewStyle: .bar)
  private var webView: WKWebView!
  /// Windows the site opened over itself (Continue with Google), newest last.
  private var popups: [WKWebView] = []
  private var observations: [NSKeyValueObservation] = []
  /// The http links already asked for over https.
  private var askedSecurely: Set<URL> = []
  private var watch: LoginWatch
  private var looking: Timer?
  /// The page's localStorage at the last look, as its keys and sizes.
  private var kept = ""
  /// Being handed over, so it is not handed over twice.
  private var leaving = false

  init(url: URL, sites: [String], finish: @escaping (Login?) -> Void) {
    self.startURL = url
    self.sites = sites
    self.watch = LoginWatch(sites: sites)
    self.finish = finish
    super.init(nibName: nil, bundle: nil)
  }

  @available(*, unavailable)
  required init?(coder _: NSCoder) { fatalError("built in code only") }

  override func viewDidLoad() {
    super.viewDidLoad()
    view.backgroundColor = .systemBackground
    navigationItem.leftBarButtonItem = UIBarButtonItem(
      systemItem: .close, primaryAction: UIAction { [weak self] _ in self?.close(with: nil) })
    let done = UIBarButtonItem(
      image: UIImage(systemName: "checkmark"),
      primaryAction: UIAction { [weak self] _ in self?.handBack() })
    done.accessibilityLabel = "I'm signed in"
    done.style = .done
    done.isEnabled = false
    navigationItem.rightBarButtonItem = done

    let configuration = WKWebViewConfiguration()
    configuration.websiteDataStore = .nonPersistent()
    configuration.preferences.javaScriptCanOpenWindowsAutomatically = true
    configuration.userContentController.addUserScript(Self.withoutPasskeys)
    let ours = WKContentWorld.defaultClient
    configuration.userContentController.addUserScript(
      WKUserScript(
        source: LoginWatch.listenScript, injectionTime: .atDocumentStart, forMainFrameOnly: false,
        in: ours))
    configuration.userContentController.add(WeakListener(self), contentWorld: ours, name: "typedSecret")
    webView = show(WKWebView(frame: .zero, configuration: configuration))
    progress.translatesAutoresizingMaskIntoConstraints = false
    view.addSubview(progress)
    NSLayoutConstraint.activate([
      progress.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor),
      progress.leadingAnchor.constraint(equalTo: view.leadingAnchor),
      progress.trailingAnchor.constraint(equalTo: view.trailingAnchor),
    ])
    observe(webView)
    webView.load(URLRequest(url: startURL))
    looking = .scheduledTimer(withTimeInterval: LoginWatch.interval, repeats: true) { [weak self] _ in
      Task { @MainActor in await self?.look() }
    }
  }

  // MARK: Noticing the sign-in

  func userContentController(_: WKUserContentController, didReceive _: WKScriptMessage) {
    watch.typedSecret()
  }

  private func look() async {
    guard popups.isEmpty, !leaving, presentedViewController == nil, let url = webView.url,
      let seen = try? await webView.evaluateJavaScript(
        LoginWatch.lookScript, in: nil, contentWorld: .defaultClient) as? [String: Any]
    else { return }
    kept = seen["kept"] as? String ?? ""
    let page = LoginWatch.Page(
      url: url, asksNothing: seen["asksNothing"] as? Bool ?? false, stored: await stored())
    guard watch.sees(page), !leaving else { return }
    handBack(noticed: true)
  }

  /// What the asked-for sites have stored of a login, told apart by its values without keeping them.
  private func stored() async -> String {
    let cookies = await webView.configuration.websiteDataStore.httpCookieStore.allCookies()
    // Hidden from the page's own code, as a session is and a visit counter is not.
    let own = cookies.filter { cookie in
      let host = cookie.domain.lowercased().trimmingCharacters(in: ["."])
      return cookie.isHTTPOnly && sites.contains { host == $0 || host.hasSuffix(".\($0)") }
    }
    // Some sites keep the whole login in localStorage and set no such cookie.
    if own.isEmpty { return kept }
    return own.map { "\($0.name)=\($0.value.hashValue)" }.sorted().joined(separator: ";")
  }

  /// Put a page on screen over what is there, above the keyboard.
  private func show(_ page: WKWebView) -> WKWebView {
    page.navigationDelegate = self
    page.uiDelegate = self
    page.allowsBackForwardNavigationGestures = true
    page.translatesAutoresizingMaskIntoConstraints = false
    view.addSubview(page)
    NSLayoutConstraint.activate([
      page.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor),
      page.leadingAnchor.constraint(equalTo: view.leadingAnchor),
      page.trailingAnchor.constraint(equalTo: view.trailingAnchor),
      page.bottomAnchor.constraint(equalTo: view.bottomAnchor),
    ])
    view.bringSubviewToFront(progress)
    return page
  }

  /// Name the page the user is really on: the address is how they know it is not a copy.
  private func observe(_ page: WKWebView) {
    observations = [
      page.observe(\.url, options: [.initial, .new]) { [weak self] page, _ in
        self?.title = page.url?.host
      },
      page.observe(\.estimatedProgress, options: [.new]) { [weak self] page, _ in
        self?.progress.progress = Float(page.estimatedProgress)
        self?.progress.isHidden = page.estimatedProgress >= 1
      },
    ]
  }

  /// What the page stored and whose it is, read in one go: a page that moves on meanwhile
  /// would otherwise have the next site's storage sent under this one's name.
  private static let readPage = """
    ({ url: location.href, origin: location.origin,
       localStorage: JSON.stringify(Object.entries(localStorage)) })
    """

  private func handBack(noticed: Bool = false) {
    leaving = true
    navigationItem.rightBarButtonItem?.isEnabled = false
    let page = webView!
    page.evaluateJavaScript(Self.readPage) { [weak self] read, _ in
      guard var login = read as? Login else {
        self?.leaving = false
        self?.navigationItem.rightBarButtonItem?.isEnabled = true
        // Unasked, it stays quiet: the user is still on the site.
        if !noticed { self?.tell("This page could not be read", "Wait for it to load, then try again.") }
        return
      }
      page.configuration.websiteDataStore.httpCookieStore.getAllCookies { cookies in
        login["cookies"] = cookies.map(Self.describe)
        self?.close(with: login)
      }
    }
  }

  /// Closed for a newer sign-in: this one ends as if its user had closed it. `then` gets the screen under it.
  func giveUp(then: @escaping (UIViewController?) -> Void) {
    leaving = true
    looking?.invalidate()
    let under = navigationController?.presentingViewController
    under?.dismiss(animated: false) { [finish] in
      finish(nil)
      then(under)
    }
  }

  private func close(with login: Login?) {
    looking?.invalidate()
    let finish = self.finish
    dismiss(animated: true) { finish(login) }
  }

  private static func describe(_ cookie: HTTPCookie) -> Login {
    let sameSite: String
    switch cookie.sameSitePolicy {
    case .some(.sameSiteStrict): sameSite = "Strict"
    case .some(.sameSiteLax): sameSite = "Lax"
    // iOS reports no policy both for None and for unset; a secure cookie can be sent as None.
    default: sameSite = cookie.isSecure ? "None" : "Lax"
    }
    return [
      "name": cookie.name,
      "value": cookie.value,
      "domain": cookie.domain,
      "path": cookie.path,
      "expires": cookie.expiresDate?.timeIntervalSince1970 ?? -1,
      "httpOnly": cookie.isHTTPOnly,
      "secure": cookie.isSecure,
      "sameSite": sameSite,
    ]
  }

  // MARK: Pages

  /// Only encrypted pages open, since a password is typed here: an http link is asked for over
  /// https, and a link into another app stays closed.
  func webView(
    _ page: WKWebView, decidePolicyFor action: WKNavigationAction,
    decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
  ) {
    guard action.targetFrame?.isMainFrame != false, let url = action.request.url else {
      return decisionHandler(.allow)
    }
    switch url.scheme?.lowercased() {
    case "https", "about", "blob":
      decisionHandler(.allow)
    case "http":
      decisionHandler(.cancel)
      var secure = URLComponents(url: url, resolvingAgainstBaseURL: false)
      secure?.scheme = "https"
      guard let address = secure?.url else { return }
      // A site that sends its https page back to http would otherwise go round for ever.
      guard askedSecurely.insert(address).inserted else {
        return tell("This page did not open", "The site does not offer it over a secure connection.")
      }
      page.load(URLRequest(url: address))
    default:
      decisionHandler(.cancel)
    }
  }

  func webView(_ page: WKWebView, didFinish _: WKNavigation!) {
    if page === webView { navigationItem.rightBarButtonItem?.isEnabled = true }
  }

  func webView(
    _: WKWebView, didFailProvisionalNavigation _: WKNavigation!, withError error: Error
  ) {
    // A redirect that replaces a load reports the first one as cancelled.
    guard (error as NSError).code != NSURLErrorCancelled else { return }
    tell("This page did not open", error.localizedDescription)
  }

  private func tell(_ title: String, _ message: String) {
    let alert = UIAlertController(title: title, message: message, preferredStyle: .alert)
    alert.addAction(UIAlertAction(title: "OK", style: .default))
    present(alert, animated: true)
  }

  func webView(
    _: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
    for _: WKNavigationAction, windowFeatures _: WKWindowFeatures
  ) -> WKWebView? {
    let popup = show(WKWebView(frame: .zero, configuration: configuration))
    popups.append(popup)
    observe(popup)
    return popup
  }

  func webViewDidClose(_ page: WKWebView) {
    guard let index = popups.firstIndex(of: page) else { return }
    popups.remove(at: index)
    page.removeFromSuperview()
    // Continue with Google and the like: the secret was typed there.
    watch.typedSecret()
    observe(popups.last ?? webView)
  }

  func webView(
    _: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
    initiatedByFrame _: WKFrameInfo, completionHandler: @escaping () -> Void
  ) {
    let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
    alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
    present(alert, animated: true)
  }
}

/// A web view keeps its listeners for life, so it is given one that does not keep the sheet.
private final class WeakListener: NSObject, WKScriptMessageHandler {
  private weak var listener: WKScriptMessageHandler?
  init(_ listener: WKScriptMessageHandler) { self.listener = listener }

  func userContentController(
    _ controller: WKUserContentController, didReceive message: WKScriptMessage
  ) {
    listener?.userContentController(controller, didReceive: message)
  }
}
