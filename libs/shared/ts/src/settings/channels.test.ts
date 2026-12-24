import { describe, expect, it, vi } from "vitest";
import type { ChannelPreferences } from "../api/generated";
import { channelToggleMutation } from "./channels";
import type { SettingsCache } from "./ports";
import { settingsKeys } from "./queries";

const STORED: ChannelPreferences = {
  email: true,
  telegram: true,
  whatsapp: true,
  imessage: true,
  slack: true,
  discord: true,
};

function memoryCache(): SettingsCache {
  const data = new Map<string, unknown>([
    [settingsKeys.channels.join("/"), STORED],
  ]);
  return {
    cancelQueries: () => Promise.resolve(),
    invalidateQueries: () => Promise.resolve(),
    getQueryData: (key) => data.get(key.join("/")),
    setQueryData: (key, value) => data.set(key.join("/"), value),
  };
}

describe("channelToggleMutation", () => {
  it("shows the new value before the save and restores the old one when it fails", async () => {
    const cache = memoryCache();
    const onError = vi.fn();
    const mutation = channelToggleMutation({
      api: { updateChannel: () => Promise.reject(new Error("offline")) },
      cache,
      onError,
    });
    const toggle = { channel: "email", enabled: false } as const;

    const context = await mutation.onMutate(toggle);
    expect(cache.getQueryData(settingsKeys.channels)).toEqual({
      ...STORED,
      email: false,
    });

    mutation.onError(new Error("offline"), toggle, context);
    expect(cache.getQueryData(settingsKeys.channels)).toEqual(STORED);
    expect(onError).toHaveBeenCalledWith("Couldn't update Email notifications");
  });
});
