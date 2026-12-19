/**
 * electron-builder afterSign hook (macOS). When real signing is disabled
 * (PR builds, local packaging) it ad-hoc signs the bundle: macOS 26's
 * RunningBoard kills an app with an invalid seal ~12s after launch. A
 * Developer ID build is signed and notarized by electron-builder itself
 * (CSC_LINK and the APPLE_API_* env vars), so this hook does nothing there.
 */
const { execFileSync } = require("node:child_process");
const path = require("node:path");

module.exports = async function afterSign(context) {
  if (context.electronPlatformName !== "darwin") return;
  if (process.env.CSC_IDENTITY_AUTO_DISCOVERY !== "false") return;

  const appName = `${context.packager.appInfo.productFilename}.app`;
  const appPath = path.join(context.appOutDir, appName);
  console.log(`  • ad-hoc signing (real signing disabled)  file=${appPath}`);
  // Absolute path to the SIP-protected system binary — never resolve via
  // $PATH, which a caller could repoint at a malicious `codesign`.
  execFileSync(
    "/usr/bin/codesign",
    ["--force", "--deep", "--sign", "-", appPath],
    { stdio: "inherit" },
  );
};
