// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";

import { rememberEmailVisit, takeEmailVisit } from "./emailVisit";

const FROM_WIN_BACK = "?utm_source=gaia&utm_medium=email&utm_campaign=win_back";
const FROM_FIRST_WIN =
  "?tab=a&utm_source=gaia&utm_medium=email&utm_campaign=getting_started&utm_content=first_win";

describe("a visit from an email", () => {
  beforeEach(() => sessionStorage.clear());

  it("is still known after signing in on another site took the tags away", () => {
    rememberEmailVisit(FROM_WIN_BACK);
    rememberEmailVisit("");

    expect(takeEmailVisit()).toEqual({ kind: "win_back" });
  });

  it("names the step of an email that has one", () => {
    rememberEmailVisit(FROM_FIRST_WIN);

    expect(takeEmailVisit()).toEqual({
      kind: "getting_started",
      step: "first_win",
    });
  });

  it("counts once, however often the page is reloaded", () => {
    rememberEmailVisit(FROM_WIN_BACK);
    takeEmailVisit();
    rememberEmailVisit(FROM_WIN_BACK);

    expect(takeEmailVisit()).toBeNull();
  });

  it("counts another email opened in the same tab, and the first one no more", () => {
    rememberEmailVisit(FROM_WIN_BACK);
    takeEmailVisit();
    rememberEmailVisit(FROM_FIRST_WIN);

    expect(takeEmailVisit()?.kind).toBe("getting_started");

    rememberEmailVisit(FROM_WIN_BACK);
    expect(takeEmailVisit()).toBeNull();
  });

  it.each([
    "",
    "?utm_medium=social&utm_campaign=win_back",
    "?utm_medium=email",
    "?utm_medium=email&utm_campaign=black_friday",
    "?utm_medium=email&utm_campaign=toString",
  ])("ignores %s", (search) => {
    rememberEmailVisit(search);

    expect(takeEmailVisit()).toBeNull();
  });

  it("leaves out a step someone typed into the link", () => {
    rememberEmailVisit(`${FROM_WIN_BACK}&utm_content=me%40example.com`);

    expect(takeEmailVisit()).toEqual({ kind: "win_back" });
  });

  it("never breaks the page when storage is blocked", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });

    expect(() => rememberEmailVisit(FROM_WIN_BACK)).not.toThrow();
    expect(takeEmailVisit()).toBeNull();
    vi.restoreAllMocks();
  });
});
