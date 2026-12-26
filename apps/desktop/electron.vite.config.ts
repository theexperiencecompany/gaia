import { resolve } from "node:path";
import { defineConfig, externalizeDepsPlugin } from "electron-vite";
import type { Plugin } from "vite";

// @gaia/shared (a no-build workspace lib pointing at .ts source) is build-time-only,
// not a package.json dependency — a node_modules symlink resolves outside the app
// dir and breaks electron-builder's asar packager. Aliased to source instead.
const SHARED_SRC = resolve(__dirname, "../../libs/shared/ts/src");
const sharedAlias = [
  { find: /^@gaia\/shared$/, replacement: resolve(SHARED_SRC, "index.ts") },
  { find: /^@gaia\/shared\/(.*)$/, replacement: `${SHARED_SRC}/$1` },
];

// A sandboxed preload can load only itself, so a file two of them share breaks both at
// launch. electron-vite's isolatedEntries would inline it, but crashes without a terminal.
const standalonePreloads: Plugin = {
  name: "standalone-preloads",
  generateBundle(_options, bundle) {
    for (const file of Object.values(bundle)) {
      if (file.type === "chunk" && !file.isEntry) {
        this.error(
          `${file.fileName} is shared by two preloads: ${file.moduleIds.join(", ")}`,
        );
      }
    }
  },
};

export default defineConfig({
  main: {
    plugins: [externalizeDepsPlugin()],
    resolve: {
      alias: sharedAlias,
    },
    build: {
      lib: {
        entry: resolve(__dirname, "src/main/index.ts"),
        formats: ["es"],
      },
      rollupOptions: {
        output: {
          entryFileNames: "[name].mjs",
        },
      },
    },
  },
  preload: {
    plugins: [externalizeDepsPlugin(), standalonePreloads],
    resolve: {
      alias: sharedAlias,
    },
    build: {
      rollupOptions: {
        input: {
          index: resolve(__dirname, "src/preload/index.ts"),
          "first-launch": resolve(__dirname, "src/preload/first-launch.ts"),
        },
      },
    },
  },
  // GAIA's opening, the one page the app brings itself.
  renderer: {
    root: resolve(__dirname, "src/first-launch"),
    build: {
      outDir: resolve(__dirname, "out/first-launch"),
      // It is served by a scheme, which inlined files would not pass through.
      assetsInlineLimit: 0,
      minify: true,
      rollupOptions: {
        input: resolve(__dirname, "src/first-launch/index.html"),
      },
    },
  },
});
