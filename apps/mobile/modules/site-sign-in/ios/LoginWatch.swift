import Foundation

/// Tells from a site's pages when the user has signed in, so the sheet can close by itself.
///
/// Only ever a guess: it says so when they typed a secret, the site stopped asking for one,
/// and it stored something new, all for as long as a page takes to move on. A site it does
/// not understand leaves the user the checkmark.
struct LoginWatch {
  /// One look at the page on screen.
  struct Page: Equatable {
    let url: URL
    /// Loaded, and showing nothing to sign in with: no password, no code, no puzzle.
    let asksNothing: Bool
    /// What the site has stored on this phone, in any form that changes when it does.
    let stored: String
  }

  /// Pages in a row that must agree, at one look every `interval`.
  static let looks = 3
  static let interval: TimeInterval = 0.7

  /// Parts of an address that are still on the way in, whatever the page shows.
  private static let onTheWay = try! NSRegularExpression(
    pattern:
      "(^|[/._-])(log-?in|log-?on|sign-?in|sign-?on|auth|authn|authz|authenticat\\w*|authori[sz]e|oauth2?|sso|saml|challenge|verify|verification|checkpoint"
      + "|captcha|mfa|2fa|two-factor|otp|identifier|recover\\w*|cvf|consent|session|sessions)([/._-]|$)",
    options: .caseInsensitive)

  let sites: [String]
  private var typed = false
  private var storedBefore: String?
  private var agreeing = 0
  private var last: Page?

  init(sites: [String]) { self.sites = sites }

  /// The user typed a password or a code, or came back from another account's window.
  mutating func typedSecret() {
    // The look before it, not one now: a filled-in password can be sent, and answered, by then.
    // The first counts: what the site stored between a password and its code is part of the login.
    if !typed { storedBefore = last?.stored }
    typed = true
    agreeing = 0
  }

  /// Take one look; true once the user is in.
  mutating func sees(_ page: Page) -> Bool {
    defer { last = page }
    guard typed, isIn(page), page.stored != storedBefore ?? "", last?.url == page.url || agreeing == 0
    else {
      agreeing = 0
      return false
    }
    agreeing += 1
    return agreeing >= Self.looks
  }

  private func isIn(_ page: Page) -> Bool {
    guard page.asksNothing, let host = page.url.host?.lowercased(),
      sites.contains(where: { host == $0 || host.hasSuffix(".\($0)") })
    else { return false }
    let path = page.url.path
    return Self.onTheWay.firstMatch(in: path, range: NSRange(path.startIndex..., in: path)) == nil
  }

  /// Says when a password or a code is typed or filled in, in any frame, unseen by the page.
  static let listenScript = """
    addEventListener('input', (e) => {
      const field = e.composedPath()[0];
      if (field.type === 'password' || /one-time-code/.test(field.autocomplete || '') || field.maxLength === 1)
        webkit.messageHandlers.typedSecret.postMessage(null);
    }, true);
    """

  /// One look, as JSON the page cannot change: it runs beside the page's own code.
  static let lookScript = """
    (() => {
      const shown = (e) => {
        const box = e.getBoundingClientRect();
        return box.width > 4 && box.height > 4 && getComputedStyle(e).visibility !== 'hidden';
      };
      const asks = [...document.querySelectorAll('input, iframe')].filter(shown).some((e) =>
        e.tagName === 'IFRAME'
          ? /captcha|challenge|arkose|appleid\\.apple/i.test(e.src)
          : e.type === 'password' || e.maxLength === 1 ||
            /one-time-code|current-password|new-password|username/.test(e.autocomplete || '') ||
            /otp|captcha|passcode|verification/i.test(e.name + ' ' + e.id));
      let kept = '';
      try { kept = Object.entries(localStorage).map(([k, v]) => k + v.length).join(); } catch {}
      return { asksNothing: document.readyState === 'complete' && !asks, kept };
    })()
    """
}
