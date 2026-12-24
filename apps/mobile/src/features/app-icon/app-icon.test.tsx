import { DEFAULT_MASCOT } from "@gaia/shared/mascot/options";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { settings } from "../../../test/phone";
import {
  followGaia,
  matchMyGaia,
  pickIcon,
  useAppIconStore,
} from "./app-icon-store";

// The phone itself, which each test stands in for.
vi.mock("./icon-changer", () => ({ iconChanger: null }));

const SAMURAI = { ...DEFAULT_MASCOT, skin: "samurai" as const };
let onPhone: string | null;
let refuses: boolean;
const changer = {
  current: () => onPhone,
  change: async (icon: string | null) => {
    if (refuses) throw new Error("iOS said no");
    onPhone = icon;
  },
};

beforeEach(() => {
  onPhone = null;
  refuses = false;
  settings.clear();
  useAppIconStore.setState({ changer, icon: "gaia", isMatching: true });
});

describe("the app's icon", () => {
  it("follows their GAIA until they pick one", async () => {
    await followGaia(SAMURAI);
    expect(onPhone).toBe("my-samurai");
    await pickIcon("halloween");
    await followGaia({ ...DEFAULT_MASCOT, skin: "rose" });
    expect(onPhone).toBe("halloween");
  });

  it("matches at once when that is switched on, and goes back to the app's own", async () => {
    await pickIcon("halloween");
    await matchMyGaia(true, DEFAULT_MASCOT);
    expect(onPhone).toBeNull();
    expect(useAppIconStore.getState()).toMatchObject({
      icon: "gaia",
      isMatching: true,
    });
  });

  it("stays as it was, and still follows, when the phone refuses", async () => {
    refuses = true;
    await expect(pickIcon("halloween")).rejects.toThrow("iOS said no");
    expect(useAppIconStore.getState()).toMatchObject({
      icon: "gaia",
      isMatching: true,
    });
  });
});
