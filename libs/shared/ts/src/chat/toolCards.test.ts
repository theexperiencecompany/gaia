import { describe, expect, it } from "vitest";
import {
  dedupeBy,
  groupRedditData,
  isGroupedToolCard,
  memoryItemCount,
  mergeIntegrationList,
  mergeSearchResults,
  readDeviceApprovals,
  readEmailFetch,
  readIntegrationConnections,
  readRateLimits,
  stableItemKeys,
  TOOL_CARD_DEFINITIONS,
  toolCardItems,
  toolCardLabel,
} from "./toolCards";

describe("tool card registry", () => {
  it("labels known cards and falls back to a readable name", () => {
    expect(toolCardLabel("email_fetch_data")).toBe("Inbox");
    expect(toolCardLabel("some_new_data")).toBe("Some New");
    expect(isGroupedToolCard("search_results")).toBe(true);
    expect(isGroupedToolCard("weather_data")).toBe(false);
    expect(
      Object.entries(TOOL_CARD_DEFINITIONS)
        .filter(([, def]) => def.grouped)
        .map(([name]) => name)
        .sort(),
    ).toEqual(
      [
        "approval_request",
        "artifact_data",
        "browser_task_data",
        "device_approval_required",
        "email_compose_data",
        "email_fetch_data",
        "email_sent_data",
        "integration_connection_required",
        "integration_list_data",
        "memory_data",
        "rate_limit_data",
        "reddit_data",
        "search_results",
      ].sort(),
    );
  });

  it("flattens grouped batches one level without touching payload arrays", () => {
    const batch = [[{ id: "a" }, { id: "b" }], [{ id: "c" }]];
    expect(toolCardItems<{ id: string }>(batch).map((m) => m.id)).toEqual([
      "a",
      "b",
      "c",
    ]);
    expect(toolCardItems({ id: "a" })).toEqual([{ id: "a" }]);
    expect(toolCardItems(null)).toEqual([]);
    expect(
      readEmailFetch([[{ subject: "One" }], [{ subject: "Two" }]]),
    ).toHaveLength(2);
  });

  it("keys list items by content and suffixes repeats", () => {
    expect(stableItemKeys(["a", "b", "a"], (key) => key)).toEqual([
      "a",
      "b",
      "a-1",
    ]);
    expect(
      dedupeBy(
        [
          { id: "x", n: 1 },
          { id: "x", n: 2 },
        ],
        (i) => i.id,
      ),
    ).toEqual([{ id: "x", n: 1 }]);
  });

  it("merges search results across calls, deduplicating by URL across tabs", () => {
    const merged = mergeSearchResults([
      {
        web: [{ url: "https://a.test", title: "A" }],
        images: ["https://img.test/1.png"],
        news: [{ url: "https://news.test/1", title: "N1" }],
      },
      {
        web: [
          { url: "https://a.test", title: "A again" },
          { url: "https://b.test" },
        ],
        images: ["https://img.test/1.png", "https://img.test/2.png"],
        news: [{ url: "https://news.test/1" }],
      },
    ]);
    expect(merged.web.map((r) => r.url)).toEqual([
      "https://a.test",
      "https://b.test",
    ]);
    expect(merged.images).toEqual([
      "https://img.test/1.png",
      "https://img.test/2.png",
    ]);
    expect(merged.news).toHaveLength(1);
  });

  it("buckets reddit entries by kind", () => {
    const groups = groupRedditData([
      { type: "search", posts: [{ id: "s1" }, { id: "s2" }] },
      { type: "post", post: { id: "p1" } },
      { type: "comments", comments: [{ id: "c1" }] },
      { type: "post_created", data: { id: "pc1" } },
      { type: "comment_created", data: { id: "cc1" } },
    ]);
    expect(groups.search.map((p) => p.id)).toEqual(["s1", "s2"]);
    expect(groups.post.map((p) => p.id)).toEqual(["p1"]);
    expect(groups.comments.map((c) => c.id)).toEqual(["c1"]);
    expect(groups.post_created.map((p) => p.id)).toEqual(["pc1"]);
    expect(groups.comment_created.map((c) => c.id)).toEqual(["cc1"]);
  });

  it("folds integrations, rate limits, approvals and memory from grouped calls", () => {
    expect(
      readIntegrationConnections([
        { integration_id: "gmail", n: 1 },
        { integration_id: "gmail", n: 2 },
        { integration_id: "slack", n: 3 },
      ]),
    ).toEqual([
      { integration_id: "gmail", n: 1 },
      { integration_id: "slack", n: 3 },
    ]);

    const merged = mergeIntegrationList([
      { suggested: [{ id: "gmail" }], integrations: ["a"] },
      { suggested: [{ id: "gmail" }, { id: "slack" }], integrations: ["b"] },
    ]);
    expect(merged.suggested.map((s) => s.id)).toEqual(["gmail", "slack"]);
    expect(merged.integrations).toEqual(["a", "b"]);
    expect(merged.hasSuggestions).toBe(true);

    expect(
      readRateLimits([
        { feature: "search" },
        { feature: "search" },
        { feature: "tts" },
      ]),
    ).toHaveLength(2);
    expect(
      readDeviceApprovals([{ code: "A-1" }, { code: "A-1" }, { code: "B-2" }]),
    ).toHaveLength(2);
    expect(memoryItemCount([{ count: 2 }, { count: 5 }])).toBe(5);
    expect(memoryItemCount([{ operation: "add" }, { operation: "add" }])).toBe(
      2,
    );
  });
});
