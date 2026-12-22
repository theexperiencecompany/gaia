import type { ConfigContext, ExpoConfig } from "expo/config";

/**
 * app.json is the app people install. APP_VARIANT=development builds "GAIA Dev"
 * from it: a second app, installed beside the first, that loads its code from this
 * computer (`pnpm start:dev`).
 */
export default ({ config }: ConfigContext): Partial<ExpoConfig> => {
  if (process.env.APP_VARIANT !== "development") return config;
  return {
    ...config,
    name: "GAIA Dev",
    scheme: "gaiadev",
    plugins: [
      ...(config.plugins ?? []),
      // Android refuses plain http too, unless told.
      ["expo-build-properties", { android: { usesCleartextTraffic: true } }],
    ],
    android: {
      ...config.android,
      package: `${config.android?.package}.dev`,
    },
    ios: {
      ...config.ios,
      bundleIdentifier: `${config.ios?.bundleIdentifier}.dev`,
      infoPlist: {
        ...config.ios?.infoPlist,
        CFBundleDisplayName: "GAIA Dev",
        // This computer answers over plain http, at a Tailscale address when away.
        NSAppTransportSecurity: { NSAllowsArbitraryLoads: true },
      },
    },
  };
};
