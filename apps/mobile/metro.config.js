const { getDefaultConfig } = require("expo/metro-config");
const { withUniwindConfig } = require("uniwind/metro");
const path = require("path");
const {
  writeNativeTheme,
} = require("../../libs/shared/ts/src/styles/native-theme.cjs");

const projectRoot = __dirname;
const workspaceRoot = path.resolve(projectRoot, "../..");

writeNativeTheme(
  [
    path.join(workspaceRoot, "libs/shared/ts/src/styles/colors.css"),
    path.join(projectRoot, "theme.css"),
  ],
  path.join(projectRoot, "generated/theme.css"),
);

const config = getDefaultConfig(projectRoot);

config.watchFolders = [...(config.watchFolders || []), workspaceRoot];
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
