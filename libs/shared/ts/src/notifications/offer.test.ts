import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatChannelOrder } from "../api/generated";
import {
  createNotificationOffer,
  NEVER_OFFERED,
  type NotificationOffers,
  type PushPermission,
} from "./offer";

const START = new Date("2027-01-01T09:00:00Z");
const DAY = 24 * 60 * 60 * 1000;

type State = NotificationOffers & { isOff: boolean };

/** One phone: its system permission, who is signed in, and what it remembers of each person. */
function phone() {
  const people = new Map<string, State>();
  const readState = async (userId: string): Promise<State> =>
    people.get(userId) ?? { ...NEVER_OFFERED, isOff: false };
  const it = {
    userId: "ada" as string | undefined,
    permission: "undecided" as PushPermission,
    answer: "granted" as PushPermission,
    replaces: null as ChatChannelOrder["phone_replaces"],
    isOnline: true,
    shown: vi.fn(),
    asked: vi.fn(),
    turnOff: async (userId: string) =>
      void people.set(userId, { ...(await readState(userId)), isOff: true }),
  };
  const offer = createNotificationOffer({
    currentUserId: () => it.userId,
    readPermission: async () => it.permission,
    readState,
    updateState: async (userId, change) => {
      const state = await readState(userId);
      people.set(userId, { ...state, ...change(state) });
    },
    askSystem: async () => {
      it.asked();
      it.permission = it.answer;
      return it.permission;
    },
    readOrder: async () => {
      if (!it.isOnline) throw new Error("offline");
      return {
        priority: ["mobile", "slack"],
        phone_reachable: false,
        phone_replaces: it.replaces,
      };
    },
    showOffer: it.shown,
  });
  return Object.assign(it, { offer });
}

const daysPass = (days: number) => vi.setSystemTime(Date.now() + days * DAY);

beforeEach(() => vi.useFakeTimers({ now: START }));
afterEach(() => vi.useRealTimers());

describe("opening the app", () => {
  it("asks someone who was never asked", async () => {
    const { offer, shown } = phone();
    await offer.offerOnOpen();
    expect(shown).toHaveBeenCalledOnce();
  });

  it("counts being shown as Not now: once more a week on, then never", async () => {
    const { offer, shown } = phone();
    await offer.offerOnOpen();
    await offer.offerOnOpen();
    daysPass(6.99);
    await offer.offerOnOpen();
    expect(shown).toHaveBeenCalledTimes(1);

    daysPass(0.01);
    await offer.offerOnOpen();
    expect(shown).toHaveBeenCalledTimes(2);

    daysPass(400);
    await offer.offerOnOpen();
    expect(shown).toHaveBeenCalledTimes(2);
  });

  it("asks once more a week after a Not now in onboarding, then never", async () => {
    const { offer, shown } = phone();
    await offer.decline();
    daysPass(6);
    await offer.offerOnOpen();
    expect(shown).not.toHaveBeenCalled();

    daysPass(2);
    await offer.offerOnOpen();
    daysPass(400);
    await offer.offerOnOpen();
    expect(shown).toHaveBeenCalledOnce();
  });

  it.each(["granted", "denied"] as const)(
    "never asks once the system has an answer (%s)",
    async (permission) => {
      const it = phone();
      it.permission = permission;
      await it.offer.offerOnOpen();
      expect(it.shown).not.toHaveBeenCalled();
    },
  );

  it("never asks someone who turned this phone off by hand", async () => {
    const { offer, shown, turnOff } = phone();
    await turnOff("ada");
    await offer.offerOnOpen();
    expect(shown).not.toHaveBeenCalled();
  });

  it("keeps two people on one phone apart", async () => {
    const it = phone();
    await it.offer.offerOnOpen();
    it.userId = "grace";
    await it.offer.offerOnOpen();
    expect(it.shown).toHaveBeenCalledTimes(2);

    it.userId = "ada";
    await it.offer.offerOnOpen();
    expect(it.shown).toHaveBeenCalledTimes(2);
  });

  it("asks no one while signed out, nor whoever signs in meanwhile", async () => {
    const it = phone();
    it.userId = undefined;
    await it.offer.offerOnOpen();
    it.userId = "ada";
    const opening = it.offer.offerOnOpen();
    it.userId = "grace";
    await opening;
    expect(it.shown).not.toHaveBeenCalled();
  });
});

describe("what a yes changes", () => {
  it.each([
    ["telegram", "I'll message you here instead of Telegram."],
    ["imessage", "I'll message you here instead of iMessage."],
    // No chat app, or one kept above the phone: the server names none.
    [null, null],
  ] as const)("says whose place the phone takes (%s)", async (app, line) => {
    const it = phone();
    it.replaces = app;
    await it.offer.offerOnOpen();
    expect(it.shown).toHaveBeenCalledExactlyOnceWith(line);
    expect(await it.offer.movesHere()).toBe(line);
  });

  it("asks at the next opening instead when it cannot tell", async () => {
    const it = phone();
    it.isOnline = false;
    await expect(it.offer.offerOnOpen()).rejects.toThrow("offline");
    expect(it.shown).not.toHaveBeenCalled();

    it.isOnline = true;
    await it.offer.offerOnOpen();
    expect(it.shown).toHaveBeenCalledOnce();
  });
});

describe("saying yes", () => {
  it.each(["granted", "denied"] as const)(
    "asks the system once and never offers again (%s)",
    async (answer) => {
      const it = phone();
      it.answer = answer;
      expect(await it.offer.accept()).toBe(answer);
      expect(it.asked).toHaveBeenCalledOnce();
      it.permission = "undecided";
      daysPass(400);
      await it.offer.offerOnOpen();
      expect(it.shown).not.toHaveBeenCalled();
    },
  );

  it("cannot ask a system that already said no", async () => {
    const it = phone();
    it.permission = "denied";
    expect(await it.offer.accept()).toBe("unavailable");
    expect(it.asked).not.toHaveBeenCalled();
  });
});
