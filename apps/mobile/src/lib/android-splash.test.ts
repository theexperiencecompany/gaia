import { existsSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { expect, test } from "vitest";
import app from "../../app.json";

const require = createRequire(import.meta.url);
// By file: the package does not export the half of its plugin that reads the config.
const { getAndroidSplashConfig } = require(
  path.join(
    path.dirname(require.resolve("expo-splash-screen/package.json")),
    "plugin/build/getAndroidSplashConfig.js",
  ),
);

test("Android has the splash logo that Expo's theme always names", () => {
  const plugin = app.expo.plugins.find(
    (entry) => entry[0] === "expo-splash-screen",
  );
  const { image } = getAndroidSplashConfig(plugin?.[1]);

  expect(image).toBeTypeOf("string");
  expect(existsSync(path.resolve(image))).toBe(true);
});
