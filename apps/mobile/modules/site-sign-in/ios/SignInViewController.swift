import UIKit
import WebKit

/// The real site in a sheet: its address on top, X to leave and a checkmark once signed in.
/// Its cookies live only as long as the sheet, so nothing stays signed in on the phone.
final class SignInViewController: UIViewController, WKNavigationDelegate, WKUIDelegate {
  typealias Login = [String: Any]

  /// iOS refuses passkeys for other sites in an app's web view, but still tells the page they
  /// exist. Without the API a site offers its password form instead of a button that fails.
  private static let withoutPasskeys = WKUserScript(
    source: "delete window.PublicKeyCredential;",
    injectionTime: .atDocumentStart, forMainFrameOnly: false)

  private let startURL: URL
  private let finish: (Login?) -> Void
  private let progress = UIProgressView(progressViewStyle: .bar)
  private var webView: WKWebView!
  /// Windows the site opened over itself (Continue with Google), newest last.
  private var popups: [WKWebView] = []
  private var observations: [NSKeyValueObservation] = []
  /// The http links already asked for over https.
  private var askedSecurely: Set<URL> = []

  init(url: URL, finish: @escaping (Login?) -> Void) {
    self.startURL = url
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

  private func handBack() {
    navigationItem.rightBarButtonItem?.isEnabled = false
    let page = webView!
    page.evaluateJavaScript(Self.readPage) { [weak self] read, _ in
      guard var login = read as? Login else {
        self?.navigationItem.rightBarButtonItem?.isEnabled = true
        self?.tell("This page could not be read", "Wait for it to load, then try again.")
        return
      }
      page.configuration.websiteDataStore.httpCookieStore.getAllCookies { cookies in
        login["cookies"] = cookies.map(Self.describe)
        self?.close(with: login)
      }
    }
  }

  private func close(with login: Login?) {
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
