// @vitest-environment jsdom
import type { NotificationChannel } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";
import { platformLinksQuery } from "@/features/settings/api/platformLinksApi";
import { chatChannelPriorityQuery } from "@/features/settings/api/preferencesApi";
import { useSendPlaces } from "@/features/tasks/hooks/useSendPlaces";

/** The places offered to someone who linked Telegram and Slack, and may have a phone in reach. */
function placesFor(
  saved: NotificationChannel | undefined,
  { hasPhone = false }: { hasPhone?: boolean } = {},
) {
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Number.POSITIVE_INFINITY } },
  });
  const link = (platform: "telegram" | "slack") => ({
    platform,
    platformUserId: `${platform}-1`,
    username: null,
    displayName: null,
    connectedAt: null,
  });
  client.setQueryData(platformLinksQuery().queryKey, {
    platform_links: { telegram: link("telegram"), slack: link("slack") },
  });
  client.setQueryData(chatChannelPriorityQuery().queryKey, {
    priority: ["slack", "mobile", "whatsapp", "telegram"],
    phone_reachable: hasPhone,
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return renderHook(() => useSendPlaces(saved), { wrapper }).result.current;
}

describe("where a task's results can be sent", () => {
  it("is each app the user linked, in their own order", () => {
    expect(placesFor(undefined)).toEqual(["slack", "telegram"]);
  });

  it("is their phone too, once it can be reached", () => {
    expect(placesFor(undefined, { hasPhone: true })).toEqual([
      "slack",
      "mobile",
      "telegram",
    ]);
  });

  it("keeps the saved place in sight when they can no longer be reached there", () => {
    expect(placesFor("whatsapp")).toEqual(["slack", "telegram", "whatsapp"]);
    expect(placesFor("telegram")).toEqual(["slack", "telegram"]);
  });
});
