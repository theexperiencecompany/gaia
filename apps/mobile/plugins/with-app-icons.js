const fs = require("node:fs");
const path = require("node:path");
const {
  default: withDynamicIcon,
} = require("@howincodes/expo-dynamic-app-icon/app.plugin");

const FOLDER = "assets/alternate-icons";

/** Ships every icon in assets/alternate-icons, so the phone can put any of them on the home screen. */
module.exports = function withAppIcons(config) {
  const folder = path.join(__dirname, "..", FOLDER);
  const files = fs.readdirSync(folder).filter((file) => file.endsWith(".icon"));
  const icons = files.sort().map((file) => [
    // Native icon names take no hyphens; src/features/app-icon/icon-changer.ts maps them back.
    path.basename(file, ".icon").replaceAll("-", "_"),
    { ios: { icon: `./${FOLDER}/${file}` } },
  ]);
  return withDynamicIcon(config, {
    icons: Object.fromEntries(icons),
    // Changing it without iOS's own alert takes a private call, which Apple refuses.
    ios: { allowSilent: false },
    // The app has its own pictures and names for its icons page.
    previews: false,
    typesFile: false,
  });
};
