import { createRequire } from "node:module";
import path from "node:path";
import { defineConfig } from "vitest/config";

// The compiler Expo builds the app with, found the way Expo finds it.
const fromExpo = createRequire(
  createRequire(import.meta.url).resolve("expo/package.json"),
);
const fromPreset = createRequire(fromExpo.resolve("babel-preset-expo"));
const babel: {
  transformAsync: (
    code: string,
    options: Record<string, unknown>,
  ) => Promise<{ code: string; map: object } | null>;
} = fromPreset("@babel/core");
const REACT_COMPILER = fromPreset.resolve("babel-plugin-react-compiler");

const here = (file: string) => path.resolve(__dirname, file);

export default defineConfig({
  plugins: [
    {
      name: "react-compiler",
      enforce: "pre",
      transform: async (code, id) => {
        if (!id.startsWith(here("src")) || /\.test\.tsx$/.test(id)) return;
        const compiled = await babel.transformAsync(code, {
          filename: id,
          babelrc: false,
          configFile: false,
          sourceMaps: true,
          parserOpts: { plugins: ["typescript", "jsx"] },
          plugins: [REACT_COMPILER],
        });
        return compiled ?? undefined;
      },
    },
  ],
  esbuild: { jsx: "automatic" },
  define: { __DEV__: true },
  test: {
    fsModuleCachePath: "node_modules/.vitest-cache",
    include: ["src/**/*.test.tsx"],
    environment: "jsdom",
    globals: true,
    testTimeout: 20_000,
    setupFiles: ["./test/setup.ts"],
  },
  resolve: {
    alias: [
      {
        find: /^react-native$/,
        replacement: here("test/stubs/react-native.tsx"),
      },
      {
        find: /^react-native-reanimated$/,
        replacement: here("test/stubs/react-native-reanimated.tsx"),
      },
      { find: /^@icons$/, replacement: here("src/components/icons/index.tsx") },
      {
        find: /^@card-kit$/,
        replacement: here("src/components/card-kit/index.tsx"),
      },
      {
        find: /^@card-kit\/(.*)$/,
        replacement: here("src/components/card-kit/$1"),
      },
      {
        find: /^@gaia\/shared\/(.*)$/,
        replacement: here("../../libs/shared/ts/src/$1"),
      },
      { find: /^@shared\/(.*)$/, replacement: here("../../libs/shared/$1") },
      { find: /^@\/(.*)$/, replacement: here("src/$1") },
    ],
  },
});
