import { QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { type ComponentType, useEffect } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "@/lib/query-client";
import { useSessionStore } from "@/lib/session";
import { settings } from "../../../test/phone";
import { screenOptions, useRoute } from "../../../test/router";
import { sendAppTo } from "../../../test/stubs/react-native";

interface FakePlayer {
  volume: number;
  rate: number;
  calls: string[];
  isGone: boolean;
  playing: boolean;
  currentTime: number;
  hear?: (status: { currentTime: number; isLoaded: boolean }) => void;
}

type OnFrame = (info: { timeSincePreviousFrame: number }) => void;

const phone = vi.hoisted(() => ({
  frame: undefined as OnFrame | undefined,
  hasFrames: true,
  hasCanvas: true,
  hasGlass: true,
  hasFont: true,
  hasSound: true,
  isCalm: false,
  /** Whether the phone is asked how it is held, and what it answers. */
  isFelt: false,
  gravity: { x: 0, y: 0, z: 0 },
  feel: (): void => undefined,
  signIn: undefined as unknown as ReturnType<typeof vi.fn>,
  pictures: 0,
  /** How long the player takes to go back to a sound's start. */
  seekMs: 0,
  players: [] as FakePlayer[],
  /** The app keeps the players of its small sounds for good, so they outlive a test. */
  bells: [] as FakePlayer[],
  audioMode: undefined as unknown,
}));
phone.signIn = vi.fn();
vi.hoisted(() => {
  process.env.EXPO_PUBLIC_TEST_SERVER_URL = "https://gaia.test";
});

vi.mock("react-native-worklets", () => {
  const run = (act_: (...given: unknown[]) => void, ...given: unknown[]) =>
    act_(...given);
  return { scheduleOnUI: run, scheduleOnRN: run };
});
vi.mock("react-native-reanimated", async (original) => ({
  ...(await original<object>()),
  useReducedMotion: () => phone.isCalm,
  useAnimatedSensor: () => {
    useEffect(() => {
      phone.isFelt = true;
      return () => {
        phone.isFelt = false;
      };
    }, []);
    return { sensor: { get: () => phone.gravity } };
  },
  useAnimatedReaction: (read: () => unknown, react: (now: unknown) => void) => {
    phone.feel = () => react(read());
  },
  useFrameCallback: (onFrame: OnFrame) => {
    phone.frame = onFrame;
    return { setActive: () => undefined };
  },
}));
vi.mock("@shopify/react-native-skia", () => {
  const anything: object = new Proxy(() => anything, {
    get: (_target, key) => {
      if (key === "then") return undefined;
      return key === Symbol.toPrimitive ? () => 10 : anything;
    },
  });
  const Skia = new Proxy(
    {},
    {
      get: (_target, key) => {
        if (key === "RuntimeEffect")
          return { Make: () => (phone.hasGlass ? anything : null) };
        if (key === "Typeface")
          return {
            MakeFreeTypeFaceFromData: () => (phone.hasFont ? anything : null),
          };
        return anything;
      },
    },
  );
  return {
    Skia,
    createPicture: () => {
      phone.pictures++;
      return {};
    },
    Canvas: ({ children }: { children: unknown }) => {
      if (!phone.hasCanvas) throw new Error("No canvas on this phone");
      return children;
    },
    ...Object.fromEntries(
      ["Picture", "Group", "Paint", "Blur", "Paragraph"].map((name) => [
        name,
        () => null,
      ]),
    ),
    ...Object.fromEntries(
      ["BlurStyle", "PaintStyle", "StrokeCap", "StrokeJoin", "TileMode"].map(
        (name) => [name, {}],
      ),
    ),
  };
});
vi.mock("expo-asset", () => ({
  Asset: {
    fromModule: () => ({ downloadAsync: async () => ({ localUri: "file" }) }),
  },
}));
vi.mock("expo-splash-screen", () => ({
  setOptions: () => undefined,
  hideAsync: async () => undefined,
  preventAutoHideAsync: async () => undefined,
}));
vi.mock("expo-audio", () => ({
  setAudioModeAsync: async (mode: unknown) => {
    phone.audioMode = mode;
  },
  createAudioPlayer: (
    _source: unknown,
    options: { keepAudioSessionActive?: boolean } = {},
  ) => {
    if (!phone.hasSound) throw new Error("No sound on this phone");
    const player = {
      volume: 1,
      rate: 1,
      calls: [] as string[],
      isGone: false,
      isLoaded: true,
      playing: false,
      currentTime: 0,
      hear: undefined as FakePlayer["hear"],
      addListener: (_event: string, hear: FakePlayer["hear"]) => {
        player.hear = hear;
        return { remove: () => undefined };
      },
      setPlaybackRate: (rate: number) => {
        player.rate = rate;
      },
      play: () => {
        player.calls.push("play");
        player.playing = true;
      },
      seekTo: async (at: number) => {
        player.calls.push(`to ${at.toFixed(2)}`);
        player.currentTime = at;
        if (phone.seekMs > 0)
          await new Promise((resolve) => setTimeout(resolve, phone.seekMs));
      },
      remove: () => {
        player.isGone = true;
        player.playing = false;
      },
    };
    (options.keepAudioSessionActive ? phone.bells : phone.players).push(player);
    return player;
  },
}));
vi.mock("@/features/mascot/components/Mascot", () => ({
  Mascot: ({ isTouchable }: { isTouchable?: boolean }) => (
    <i data-testid="mascot-file" data-touchable={isTouchable} />
  ),
}));
vi.mock("@/features/auth/auth-store", () => ({
  signInWithProvider: phone.signIn,
}));

vi.mock("@/features/test-people/people", async (original) => ({
  ...(await original<object>()),
  signInAsTestPerson: phone.signIn,
}));

const { TiltSensor } = await import("./components/TiltSensor");
const { default: LoginScreen } = await import("@/app/login");
const SCREENS: Record<string, ComponentType> = {
  "/": (await import("@/app/index")).default,
  "/login": LoginScreen,
  "/onboarding": (await import("@/app/onboarding")).default,
  "/dev/people": (await import("@/app/dev/people")).default,
};

const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
/** Time passes, for the picture and for everything else. */
async function live(seconds: number) {
  for (let i = 0; i < seconds * 60; i++) {
    if (phone.hasFrames)
      act(() => phone.frame?.({ timeSincePreviousFrame: 1000 / 60 }));
    for (const player of phone.players.filter(({ playing }) => playing)) {
      player.currentTime += 1 / 60;
      const { currentTime } = player;
      if (i % 30 === 0)
        act(() => player.hear?.({ currentTime, isLoaded: true }));
    }
    await vi.advanceTimersByTimeAsync(1000 / 60);
  }
  await wait(0);
}
async function openApp() {
  cleanup();
  render(<LoginScreen />);
  await wait(300);
}
const title = () =>
  screen.getByTestId("first-launch-title").getAttribute("aria-label");
const isOpen = () => screen.queryByTestId("first-launch-open") !== null;
const signInWithApple = async () => {
  fireEvent.click(screen.getByTestId("apple-sign-in-button"));
  await wait(0);
};

beforeEach(() => {
  vi.useFakeTimers();
  settings.clear();
  phone.signIn.mockReset().mockResolvedValue(null);
  Object.assign(phone, {
    hasFrames: true,
    hasCanvas: true,
    hasGlass: true,
    hasFont: true,
    hasSound: true,
    isCalm: false,
    players: [],
    pictures: 0,
    seekMs: 0,
  });
  for (const bell of phone.bells)
    Object.assign(bell, { calls: [], playing: false });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("plays the opening on the first open, and says who it is once it has landed", async () => {
  await openApp();
  await live(6);
  expect(isOpen()).toBe(false);
  await live(1);
  expect(isOpen()).toBe(true);
  expect(title()).toBe("Hi, I’m GAIA");
  await live(2.3);
  expect(title()).toBe("Hand me your email");
  await live(9);
  expect(title()).toBe("Hand me anything");
});

it.each([
  ["watched to the end", 8],
  ["closed halfway", 1],
])(
  "shows the finished window, without music, after an opening %s",
  async (_how, seconds) => {
    await openApp();
    await live(seconds);
    cleanup();
    await wait(5000);
    phone.players = [];

    await openApp();
    expect(isOpen()).toBe(true);
    expect(title()).toBe("Hand me anything");
    expect(phone.players).toEqual([]);
  },
);

it("shows the finished window, without music, to someone who prefers less motion", async () => {
  phone.isCalm = true;
  await openApp();
  expect(isOpen()).toBe(true);
  expect(title()).toBe("Hand me anything");
  expect(phone.players).toEqual([]);
});

it.each([
  ["the canvas breaks", { hasCanvas: false }],
  ["the glass does not compile", { hasGlass: false }],
  ["the picture never moves", { hasFrames: false }],
  ["the font does not load", { hasFont: false }],
  ["there is no sound", { hasSound: false }],
])("lets them sign in when %s", async (_what, broken) => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  Object.assign(phone, broken);
  await openApp();
  await live(9);
  expect(isOpen() || screen.queryByTestId("first-launch-plain") !== null).toBe(
    true,
  );
  await signInWithApple();
  expect(phone.signIn).toHaveBeenCalledWith("apple");
});

it("goes to just before the landing when they touch it, with the music", async () => {
  await openApp();
  await live(1);
  fireEvent.pointerDown(screen.getByTestId("first-launch"));
  await wait(0);
  expect(phone.players[0].calls).toEqual(["play", "to 5.78", "play"]);
  await live(1);
  expect(isOpen()).toBe(true);
});

it("settles on the last title at once when they reach for a way in", async () => {
  await openApp();
  await live(9.5);
  expect(title()).toBe("Hand me your email");
  fireEvent.pointerDown(screen.getByTestId("apple-sign-in-button"));
  await live(4);
  expect(title()).toBe("Hand me anything");
});

it("says why a sign-in failed, and lets them try again", async () => {
  settings.set("gaia.first-launch.seen", "1");
  phone.signIn.mockRejectedValue(new Error("No connection."));
  await openApp();
  await signInWithApple();
  expect(screen.getByTestId("login-error").textContent).toBe("No connection.");
  await signInWithApple();
  expect(phone.signIn).toHaveBeenCalledTimes(2);
});

it("plays beside their own music, obeys the silent switch, and stops when they leave", async () => {
  await openApp();
  await live(2);
  expect(phone.audioMode).toMatchObject({
    playsInSilentMode: false,
    interruptionMode: "mixWithOthers",
    shouldPlayInBackground: false,
  });
  expect(phone.players[0].isGone).toBe(false);
  sendAppTo("background");
  expect(phone.players[0].isGone).toBe(true);
});

it("fades the music out over four seconds once they are in", async () => {
  await openApp();
  await live(8);
  cleanup();
  await wait(2000);
  expect(phone.players[0].volume).toBeCloseTo(0.35, 1);
  expect(phone.players[0].isGone).toBe(false);
  await wait(2500);
  expect(phone.players[0].isGone).toBe(true);
});

it("ends the music by itself while GAIA is still introducing itself, and never plays it again", async () => {
  await openApp();
  await live(12);
  expect(phone.players[0].volume).toBeCloseTo(0.7);
  expect(screen.queryByTestId("first-launch-mute")).not.toBeNull();

  await live(5);
  expect(phone.players[0].isGone).toBe(true);
  expect(screen.queryByTestId("first-launch-mute")).toBeNull();

  await live(20);
  expect(phone.players).toHaveLength(1);
  // The small sounds stay.
  fireEvent.pointerDown(screen.getByTestId("first-launch-gaia"));
  await wait(0);
  expect(phone.bells.flatMap(({ calls }) => calls)).toContain("play");
});

it("lets the old music fade when it is played again, instead of cutting it off", async () => {
  await openApp();
  await live(8);
  const old = phone.players[0];
  cleanup();
  settings.clear();
  render(<LoginScreen />);
  await wait(150);
  expect(old.isGone).toBe(false);
  expect(old.volume).toBeLessThan(0.7);
  await wait(400);
  expect(old.isGone).toBe(true);
  expect(phone.players.filter(({ isGone }) => !isGone)[0].volume).toBeCloseTo(
    0.7,
  );
});

it("has its own dark blue behind it until GAIA lands, and then the page the app opens on", async () => {
  const behind = (backgroundColor: string) => ({
    contentStyle: { backgroundColor },
  });
  await openApp();
  await live(6);
  expect(screenOptions.now).toEqual(behind("#091c30"));
  await live(1);
  // The page's colour in these tests.
  expect(screenOptions.now).toEqual(behind("#fff"));
});

it("mutes without being taken to the landing", async () => {
  await openApp();
  await live(1);
  const mute = screen.getByTestId("first-launch-mute");
  fireEvent.pointerDown(mute);
  fireEvent.click(mute);
  await wait(0);
  expect(phone.players[0].volume).toBe(0);
  expect(phone.players[0].calls).toEqual(["play"]);
  fireEvent.click(mute);
  expect(phone.players[0].volume).toBeCloseTo(0.7);
});

it("does no more work for a burst of touches than it can show, and ends on the last one", async () => {
  settings.set("gaia.first-launch.seen", "1");
  await openApp();
  await live(4);
  // As slow as the real player was measured to be.
  phone.seekMs = 60;
  phone.pictures = 0;
  const gaia = screen.getByTestId("first-launch-gaia");
  const TOUCHES = 12;
  for (let i = 0; i < TOUCHES; i++) fireEvent.pointerDown(gaia);
  // A touch waits for the next frame, and that draws once for all of them.
  expect(phone.pictures).toBe(0);
  await live(1 / 60);
  expect(phone.pictures).toBe(1);

  await wait(1000);
  const [bell] = phone.bells.filter(({ calls }) => calls.length > 0);
  // The first and the newest are heard; the ten between them are not played late.
  expect(bell.calls).toEqual(["to 0.00", "play", "to 0.00"]);
  expect(bell.rate).toBeCloseTo(2 ** ((9 + 3) / 12));
});

it("lets five quick touches through to the animated file, which would spin with more", async () => {
  settings.set("gaia.first-launch.seen", "1");
  await openApp();
  const touch = () => {
    fireEvent.pointerDown(screen.getByTestId("first-launch-gaia"));
    return wait(100);
  };
  const isLetThrough = () =>
    screen.getByTestId("mascot-file").dataset.touchable === "true";
  for (let i = 0; i < 4; i++) await touch();
  expect(isLetThrough()).toBe(true);
  await touch();
  expect(isLetThrough()).toBe(false);
  await wait(1000);
  expect(isLetThrough()).toBe(true);
});

it("feels the phone's tilt once the glass has settled, and only while it is in use", async () => {
  await openApp();
  await live(7.5);
  expect(isOpen()).toBe(true);
  expect(phone.isFelt).toBe(false);
  await live(1);
  expect(phone.isFelt).toBe(true);

  await act(async () => sendAppTo("background"));
  expect(phone.isFelt).toBe(false);
  await act(async () => sendAppTo("active"));
  expect(phone.isFelt).toBe(true);
  cleanup();
  expect(phone.isFelt).toBe(false);
});

it("feels it at once on the finished window, and never for someone who prefers less motion", async () => {
  settings.set("gaia.first-launch.seen", "1");
  await openApp();
  expect(phone.isFelt).toBe(true);
  phone.isCalm = true;
  await openApp();
  expect(phone.isFelt).toBe(false);
});

it("takes however the phone is held as level, and measures the tilt from there", async () => {
  const onTilt = vi.fn();
  render(<TiltSensor onTilt={onTilt} />);
  const hold = (x: number, y: number, z: number) => {
    phone.gravity = { x, y, z };
    phone.feel();
  };
  // A phone without the sensor stays at this.
  hold(0, 0, 0);
  expect(onTilt).not.toHaveBeenCalled();
  hold(1, -7, -6.8);
  expect(onTilt).not.toHaveBeenCalled();
  hold(1, -7, -6.8);
  expect(onTilt).toHaveBeenLastCalledWith({ x: 0, y: 0 });
  hold(3, -6.6, -6.6);
  expect(onTilt.mock.lastCall?.[0].x).toBeGreaterThan(0.3);
  hold(-9.8, 0, 0);
  expect(onTilt.mock.lastCall?.[0].x).toBe(-1);
});

describe("from the first open to the first question", () => {
  const ADA = {
    origin: "https://gaia.test",
    token: "gmd_ada",
    user: { id: "ada", email: "ada@example.test", name: "Ada" },
  };
  /** The server of someone who has never used GAIA. */
  const answers: Record<string, unknown> = {
    "/onboarding/status": { completed: false, has_used_gaia: false },
    "/user/me": { user_id: "ada", email: "ada@example.test", name: "Ada" },
  };
  function App() {
    const Screen = SCREENS[useRoute(({ path }) => path)];
    return (
      <QueryClientProvider client={queryClient}>
        <Screen />
      </QueryClientProvider>
    );
  }
  async function start() {
    cleanup();
    useRoute.getState().go("/");
    useSessionStore.getState().setSignedOut();
    render(<App />);
    await wait(300);
  }
  const path = () => useRoute.getState().path;

  beforeEach(() => {
    queryClient.clear();
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    vi.stubGlobal("fetch", async (url: string) => {
      const body = Object.entries(answers).find(([end]) => url.endsWith(end));
      return new Response(JSON.stringify(body?.[1] ?? {}), {
        status: body ? 200 : 503,
        headers: { "content-type": "application/json" },
      });
    });
    phone.signIn.mockImplementation(async () => {
      useSessionStore.getState().setSession(ADA);
      return ADA;
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it.each([
    ["Apple", ["apple-sign-in-button"]],
    ["a test person", ["test-people-link", "test-person-new"]],
  ])("goes through the opening and %s to onboarding", async (_how, taps) => {
    await start();
    expect(path()).toBe("/login");
    expect(isOpen()).toBe(false);
    expect(screen.queryByTestId("test-people-link")).toBeNull();
    await live(8);
    expect(isOpen()).toBe(true);
    for (const testID of taps) {
      fireEvent.click(screen.getByTestId(testID));
      await wait(500);
    }
    expect(path()).toBe("/onboarding");
    expect(screen.getByText("Hi Ada, I'm GAIA")).toBeTruthy();
  });

  it("opens on the finished window from the second time on", async () => {
    await start();
    await live(8);
    await start();
    expect(path()).toBe("/login");
    expect(isOpen()).toBe(true);
    expect(title()).toBe("Hand me anything");
  });
});
