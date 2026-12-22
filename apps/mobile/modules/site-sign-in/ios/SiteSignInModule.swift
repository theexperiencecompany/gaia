import ExpoModulesCore

/// Opens a website for the user to sign in to, and resolves with what the site stored
/// once they say they are done, or null when they close it.
public class SiteSignInModule: Module {
  public func definition() -> ModuleDefinition {
    Name("SiteSignIn")

    AsyncFunction("signIn") { (url: URL, promise: Promise) in
      guard let presenter = self.appContext?.utilities?.currentViewController() else {
        promise.reject("ERR_NO_SCREEN", "There is no screen to open the sign-in on")
        return
      }
      let screen = SignInViewController(url: url) { login in
        promise.resolve(login)
      }
      let sheet = UINavigationController(rootViewController: screen)
      // Closing is always a choice of X or the checkmark, so the promise always settles.
      sheet.isModalInPresentation = true
      presenter.present(sheet, animated: true)
    }.runOnQueue(.main)
  }
}
