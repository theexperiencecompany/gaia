// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";

import { during } from "@/features/tasks/model/askEdits";
import { sameChangeOf } from "@/features/tasks/model/sameChange";
import {
  NO_EDITS,
  useAskEditsStore,
} from "@/features/tasks/stores/askEditsStore";

const now = () => useAskEditsStore.getState().byAsk.ask ?? NO_EDITS;
const kept = () => ({
  edits: now(),
  change: (
    how: Parameters<ReturnType<typeof useAskEditsStore.getState>["change"]>[1],
  ) => useAskEditsStore.getState().change("ask", how),
});
const texts = ["a", "b", "c"].map((id) => ({ id, now: `${id}.` }));

beforeEach(() => useAskEditsStore.setState({ byAsk: {} }));

describe("sameChangeOf", () => {
  it("counts as under way until the last text is changed, whoever still looks", async () => {
    const release: (() => void)[] = [];
    const slow = (text: string) =>
      new Promise<string>((resolve) =>
        release.push(() => resolve(`${text} Thanks!`)),
      );
    const run = sameChangeOf(kept(), (text) => during(kept(), slow(text))).run(
      "say thanks",
      texts,
    );
    // The first goes alone, to see whether it is a change at all.
    expect(now().underWay).toBe(1);
    release[0]();
    await expect.poll(() => now().shared?.progress?.done).toBe(1);
    expect(now().own).toEqual({ a: "a. Thanks!" });
    await expect.poll(() => now().underWay).toBe(2);
    for (const finish of release.slice(1)) finish();
    await run;
    expect(now()).toMatchObject({
      underWay: 0,
      shared: { said: "say thanks" },
    });
    expect(now().shared?.progress).toBeUndefined();
  });

  it("stops at the first when you want something else than these texts, for all of them at once", async () => {
    const asked: (string[] | undefined)[] = [];
    await sameChangeOf(kept(), (_now, _change, about) => {
      asked.push(about?.approvalIds);
      return Promise.resolve(null);
    }).run("no, wait until January", texts);
    expect(asked).toEqual([["a", "b", "c"]]);
    expect(now().own).toEqual({});
    expect(now().shared?.missed).toBeUndefined();
  });

  it("leaves a text it could not change as it was, and names it to try again", async () => {
    await sameChangeOf(kept(), (text) =>
      text === "b." ? Promise.reject(new Error("no")) : Promise.resolve("new"),
    ).run("shorter", texts);
    expect(now().own).toEqual({ a: "new", c: "new" });
    expect(now().shared?.missed).toEqual([{ id: "b", now: "b." }]);
  });
});
