import { describe, expect, it } from "vitest";

import { readAddress } from "@/features/tasks/model/addressModel";

const LOST = ["jonas@studio.example"];

describe("readAddress", () => {
  it.each(["jonas@nordlicht.example", "Mei: mei@a.co, jonas@b.org"])(
    "takes %s, where every address is whole",
    (text) => {
      expect(readAddress(text, LOST)).toEqual({
        isReady: true,
        isWords: false,
      });
    },
  );

  it.each(["jonas@", "jonas@nordlicht", "mei@a.co and jonas@b"])(
    "waits for the rest of %s",
    (text) => {
      expect(readAddress(text, LOST)).toMatchObject({
        isReady: false,
        problem: "That isn't a whole address yet",
      });
    },
  );

  it("does not take the address that came back, however it is written", () => {
    expect(readAddress("Jonas@Studio.example", LOST)).toMatchObject({
      isReady: false,
      problem: "That's the one that came back",
    });
  });

  it("takes words with no address as something to tell GAIA", () => {
    expect(readAddress("Ask Mina for it", LOST)).toEqual({
      isReady: true,
      isWords: true,
    });
  });
});
