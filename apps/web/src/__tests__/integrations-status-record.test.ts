/**
 * The derivations `useIntegrations` hands every non-integrations-page surface.
 *
 * `getIntegrationStatus` used to return only `{integrationId, connected}`,
 * so an already-connected integration showed a first-time "Connect" CTA; it
 * now carries the server's `connectionState` for "Reconnect",
 * and `expiredAt` for "Disconnected <n> ago". Fidelity: no renderer — these
 * drive the pure derivations directly; hook wiring and actual rendering aren't exercised.
 */
import type { MyIntegrationItem } from "@shared/types";
import { CONNECT_ACTION_LABEL } from "@shared/utils";
import { describe, expect, it } from "vitest";
import {
  byConnectionStateThenName,
  findIntegrationStatus,
} from "@/features/integrations/utils/catalog";

function item(overrides: Partial<MyIntegrationItem> = {}): MyIntegrationItem {
  return {
    id: "gmail",
    name: "Gmail",
    description: "Email",
    category: "productivity",
    source: "platform",
    managedBy: "composio",
    status: "not_connected",
    connectionState: "disconnected",
    disconnectRemoves: false,
    requiresAuth: true,
    isFeatured: false,
    displayPriority: 0,
    available: true,
    toolCount: 3,
    cloneCount: 0,
    ...overrides,
  };
}

const statusOf = (items: MyIntegrationItem[], id: string) =>
  findIntegrationStatus(items, id);

describe("findIntegrationStatus", () => {
  it("carries the server's connection state, not just the connected boolean", () => {
    const record = statusOf(
      [item({ status: "expired", connectionState: "expired" })],
      "gmail",
    );

    expect(record).toEqual({
      integrationId: "gmail",
      connected: false,
      status: "expired",
      connectionState: "expired",
    });
  });

  it("lets a caller label a dead connection Reconnect instead of Connect", () => {
    const items = [
      item({ status: "expired", connectionState: "expired" }),
      item({ id: "slack", name: "Slack" }),
    ];
    const label = (id: string) =>
      CONNECT_ACTION_LABEL[
        statusOf(items, id)?.connectionState ?? "disconnected"
      ];

    expect(label("gmail")).toBe("Reconnect");
    expect(label("slack")).toBe("Connect");
  });

  it("labels an added-but-never-authenticated integration Retry", () => {
    const items = [item({ status: "created", connectionState: "pending" })];

    expect(
      CONNECT_ACTION_LABEL[
        statusOf(items, "gmail")?.connectionState ?? "disconnected"
      ],
    ).toBe("Retry");
  });

  it("matches the integration id case-insensitively", () => {
    const items = [
      item({
        id: "GoogleCalendar",
        status: "connected",
        connectionState: "connected",
      }),
    ];

    const record = statusOf(items, "googlecalendar");

    expect(record?.status).toBe("connected");
    expect(record?.connected).toBe(true);
  });

  it("returns undefined for an integration missing from the catalog", () => {
    expect(statusOf([item({})], "notion")).toBeUndefined();
  });
});

describe("byConnectionStateThenName", () => {
  it("puts what needs attention first, then connected, then the rest", () => {
    const sorted = [
      item({ id: "slack", name: "Slack", connectionState: "disconnected" }),
      item({ id: "notion", name: "Notion", connectionState: "connected" }),
      item({ id: "gmail", name: "Gmail", connectionState: "expired" }),
      item({ id: "linear", name: "Linear", connectionState: "pending" }),
    ]
      .toSorted(byConnectionStateThenName)
      .map((i) => i.id);

    expect(sorted).toEqual(["gmail", "linear", "notion", "slack"]);
  });

  it("falls back to name order within one state", () => {
    const sorted = [
      item({ id: "zulip", name: "Zulip", connectionState: "connected" }),
      item({ id: "asana", name: "Asana", connectionState: "connected" }),
    ]
      .toSorted(byConnectionStateThenName)
      .map((i) => i.name);

    expect(sorted).toEqual(["Asana", "Zulip"]);
  });
});
