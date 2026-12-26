// @vitest-environment jsdom
import type { Mascot } from "@shared/api/generated";
import { DEFAULT_MASCOT } from "@shared/mascot/options";
import { act, renderHook } from "@testing-library/react";
import { expect, it } from "vitest";
import { useMascotDraft } from "./useMascotDraft";

const MOMO: Mascot = { ...DEFAULT_MASCOT, name: "Momo", gag: "name-badge" };
const openDraft = (saved: Mascot) =>
  renderHook((now: Mascot) => useMascotDraft(now), { initialProps: saved });

it("follows the saved GAIA until something is changed, then keeps the change", () => {
  const { result, rerender } = openDraft(DEFAULT_MASCOT);
  rerender({ ...DEFAULT_MASCOT, skin: "mint" });
  expect(result.current.draft.skin).toBe("mint");

  act(() => result.current.setSkin("cherry"));
  rerender({ ...DEFAULT_MASCOT, skin: "coral" });
  expect(result.current.draft.skin).toBe("cherry");

  act(() => result.current.undo());
  expect(result.current.draft.skin).toBe("coral");
});

it("sees no change in spaces round the name, even on a badge", () => {
  const { result } = openDraft(MOMO);
  act(() => result.current.setName(" Momo "));
  expect(result.current.hasChanged).toBe(false);

  act(() => result.current.setName("Mimi"));
  expect(result.current.hasChanged).toBe(true);
});
