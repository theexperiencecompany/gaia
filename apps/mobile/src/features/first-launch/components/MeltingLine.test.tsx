import { createRequire } from "node:module";
import { createElement, type ReactNode } from "react";
import { expect, it, vi } from "vitest";
import type { MeltingLineProps } from "./MeltingLine";

vi.mock("@shopify/react-native-skia", () => ({
  Blur: "blur",
  Group: "group",
  Paint: "paint",
  Paragraph: "paragraph",
}));
vi.mock("react-native-worklets", () => ({ scheduleOnRN: () => undefined }));
vi.mock("../lib/title-line", () => ({
  setLine: () => ({ pieces: [{ paragraph: {}, x: 0, y: 0 }], width: 10 }),
}));
const { MeltingLine } = await import("./MeltingLine");

/** The React renderer Skia draws a canvas with: its own, older than the app's. */
const near = createRequire(import.meta.url);
const Reconciler = createRequire(
  near.resolve("@shopify/react-native-skia/package.json"),
)("react-reconciler");

/** Draws as a canvas does, and says which parts came out. */
function drawInCanvas(children: ReactNode): string[] {
  const drawn: string[] = [];
  const nothing = () => undefined;
  const renderer = Reconciler({
    supportsMutation: true,
    isPrimaryRenderer: false,
    noTimeout: -1,
    getRootHostContext: () => ({}),
    getChildHostContext: () => ({}),
    prepareForCommit: () => null,
    resetAfterCommit: nothing,
    shouldSetTextContent: () => false,
    createInstance: (type: string) => drawn.push(type) && { type },
    appendInitialChild: nothing,
    appendChildToContainer: nothing,
    finalizeInitialChildren: () => false,
    clearContainer: nothing,
    detachDeletedInstance: nothing,
    setCurrentUpdatePriority: nothing,
    getCurrentUpdatePriority: () => 2,
    resolveUpdatePriority: () => 2,
    maySuspendCommit: () => false,
  });
  let failure: unknown;
  const fail = (error: unknown) => {
    failure = error;
  };
  const root = renderer.createContainer(
    {},
    0,
    null,
    false,
    null,
    "",
    fail,
    fail,
    fail,
    null,
  );
  renderer.updateContainerSync(children, root, null, nothing);
  renderer.flushSyncWork();
  renderer.flushPassiveEffects();
  if (failure) throw failure;
  return drawn;
}

it("is drawn by the renderer inside a canvas, which has fewer hooks than the app's", () => {
  const props = {
    text: "Hi,",
    size: 34,
    x: 0,
    y: 0,
    isSlow: false,
    wait: 0,
    isLeaving: false,
    slowness: 1,
    onGone: () => undefined,
  } as Omit<MeltingLineProps, "font"> as MeltingLineProps;
  expect(drawInCanvas(createElement(MeltingLine, props))).toContain(
    "paragraph",
  );
});
