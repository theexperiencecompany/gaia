/** What decides whether an update fits an installed app: its native code, not our scripts or build settings. */
module.exports = {
  sourceSkips: ["PackageJsonScriptsAll"],
  ignorePaths: [
    "eas.json",
    // An older build draws a menu icon added since as blank, which beats refusing the whole update.
    "../../libs/shared/ts/src/icons/icon-paths.generated.json",
  ],
};
