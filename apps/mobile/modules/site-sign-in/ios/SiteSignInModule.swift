import ExpoModulesCore

/// Opens a website for the user to sign in to, and resolves with what the site stored
/// once they are in, or null when they close it.
public class SiteSignInModule: Module {
  public func definition() -> ModuleDefinition {
    Name("SiteSignIn")

    AsyncFunction("signIn") { (url: URL, sites: [String], promise: Promise) in
      guard let presenter = self.appContext?.utilities?.currentViewController() else {
        promise.reject("ERR_NO_SCREEN", "There is no screen to open the sign-in on")
        return
      }
      let screen = SignInViewController(url: url, sites: sites) { login in
        promise.resolve(login)
      }
      let sheet = UINavigationController(rootViewController: screen)
      // Never swiped away: it closes on X, the checkmark or the sign-in itself, so the promise always settles.
      sheet.isModalInPresentation = true
      // A newer link takes the place of one never finished: left under it, the old site would cover how this one ended.
      if let unfinished = (presenter as? UINavigationController)?.viewControllers.first as? SignInViewController {
        unfinished.giveUp { $0?.present(sheet, animated: true) }
      } else {
        presenter.present(sheet, animated: true)
      }
    }.runOnQueue(.main)
  }
}
