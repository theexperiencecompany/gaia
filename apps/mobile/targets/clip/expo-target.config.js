/** The App Clip a sign-in link opens on an iPhone without GAIA; built and shipped inside the app. */
module.exports = {
  type: "clip",
  name: "GAIAClip",
  displayName: "GAIA",
  bundleIdentifier: ".Clip",
  deploymentTarget: "17.0",
  exportJs: false, // plain Swift: Apple caps a clip's size, and React Native would not fit
  icon: "../../assets/icons/gaialogo.png",
  entitlements: {
    "com.apple.developer.associated-domains": ["appclips:heygaia.io"],
  },
};
