const { getDefaultConfig } = require("expo/metro-config");
const { withUniwindConfig } = require("uniwind/metro");
const fs = require("fs");
const path = require("path");
const { gunzipSync } = require("zlib");
const {
  writeNativeTheme,
} = require("../../libs/shared/ts/src/styles/native-theme.cjs");

const projectRoot = __dirname;
const workspaceRoot = path.resolve(projectRoot, "../..");
// Each dev transform worker retains 300-450 MB after a bundle; Expo starts one per spare core.
const DEV_SERVER_MAX_WORKERS = 4;

writeNativeTheme(
  [
    path.join(workspaceRoot, "libs/shared/ts/src/styles/colors.css"),
    path.join(projectRoot, "theme.css"),
  ],
  path.join(projectRoot, "generated/theme.css"),
);
// The sign-in card's animation of GAIA, unpacked: the phone's player reads no packed file.
fs.writeFileSync(
  path.join(projectRoot, "generated/gaia.riv"),
  gunzipSync(
    fs.readFileSync(
      path.join(workspaceRoot, "libs/shared/ts/src/sign-in/gaia.riv.gz"),
    ),
  ),
);

const config = getDefaultConfig(projectRoot);

// Release bundles (export, export:embed) run as production and keep every core.
if (process.env.NODE_ENV === "development") {
  config.maxWorkers = Math.min(config.maxWorkers, DEV_SERVER_MAX_WORKERS);
}
// GAIA's animation is a file the app reads, like a picture.
config.resolver.assetExts = [...config.resolver.assetExts, "riv"];
config.resolver.nodeModulesPaths = [
  path.resolve(projectRoot, "node_modules"),
  path.resolve(workspaceRoot, "node_modules"),
];
config.resolver.extraNodeModules = {
  "@shared": path.resolve(workspaceRoot, "libs/shared"),
  "@card-kit": path.resolve(projectRoot, "src/components/card-kit"),
  "@icons": path.resolve(projectRoot, "src/components/icons"),
  "@gaia/shared": path.resolve(workspaceRoot, "libs/shared/ts/src"),
};
config.transformer = {
  ...config.transformer,
  getTransformOptions: async () => ({
    transform: {
      experimentalImportSupport: false,
      inlineRequires: true,
    },
  }),
};

module.exports = withUniwindConfig(config, {
  cssEntryFile: "./global.css",
  dtsFile: "./src/uniwind-types.d.ts",
  debug: false,
  extraThemes: [],
});
