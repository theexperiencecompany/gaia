const fs = require("node:fs");
const path = require("node:path");
const { withDangerousMod } = require("expo/config-plugins");
const icons = require("../../../libs/shared/ts/src/icons/icon-paths.generated.json");

/** The size iOS gives an icon in its own menus, in points. */
const SIZE = 22;

const svg = ({ viewBox, paths }) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="${SIZE}" height="${SIZE}" viewBox="${viewBox}">${paths
    .map(
      ({ d, evenOdd }) =>
        `<path fill="#000" fill-rule="${evenOdd ? "evenodd" : "nonzero"}" d="${d}"/>`,
    )
    .join("")}</svg>`;

/**
 * Puts every GAIA icon in the iOS asset catalog under its own name, so the system's
 * menus draw our icons and none of Apple's. All of them, so a menu can take a new one
 * without a new native build.
 */
module.exports = function withGaiaIcons(config) {
  return withDangerousMod(config, [
    "ios",
    (mod) => {
      const { platformProjectRoot, projectName } = mod.modRequest;
      const catalog = path.join(
        platformProjectRoot,
        projectName,
        "Images.xcassets",
        "GaiaIcons",
      );
      fs.rmSync(catalog, { recursive: true, force: true });
      for (const [name, icon] of Object.entries(icons)) {
        const imageset = path.join(catalog, `${name}.imageset`);
        fs.mkdirSync(imageset, { recursive: true });
        fs.writeFileSync(path.join(imageset, `${name}.svg`), svg(icon));
        fs.writeFileSync(
          path.join(imageset, "Contents.json"),
          JSON.stringify({
            images: [{ filename: `${name}.svg`, idiom: "universal" }],
            info: { author: "xcode", version: 1 },
            properties: {
              "preserves-vector-representation": true,
              "template-rendering-intent": "template",
            },
          }),
        );
      }
      return mod;
    },
  ]);
};
