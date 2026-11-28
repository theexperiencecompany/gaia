import { Component } from "@effect/ui";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import { INTEGRATIONS_SEARCH_EVENT } from "../src/pages/integrations/events";
import {
  ClearHeaderSearch,
  IntegrationsMessage,
  IntegrationsPageNoDeps,
  type MyIntegration,
} from "../src/pages/integrations/IntegrationsPage";

const integration = (
  overrides: Partial<MyIntegration> & {
    id: string;
    name: string;
    description: string;
    category: string;
  },
): MyIntegration => ({
  status: "not_connected",
  source: "platform",
  managedBy: "composio",
  available: true,
  requiresAuth: true,
  isFeatured: false,
  instanceSetupRequired: false,
  ...overrides,
});

const gmail = integration({
  id: "gmail",
  name: "Gmail",
  description: "Read, send, and organize email.",
  category: "productivity",
  isFeatured: true,
});

const notion = integration({
  id: "notion",
  name: "Notion",
  description: "Search pages and databases.",
  category: "productivity",
});

const slack = integration({
  id: "slack",
  name: "Slack",
  description: "Send messages and search channels.",
  category: "communication",
});

const github = integration({
  id: "github",
  name: "GitHub",
  description: "Issues, pull requests, and repositories.",
  category: "developer",
  isFeatured: true,
});

const catalog = [gmail, notion, slack, github];

const noUser = { user_id: null, role: null };

const queries = (
  integrations: readonly MyIntegration[],
  statuses: Readonly<Record<string, boolean>> = {},
) => ({
  integrations,
  statuses: { statuses },
  currentUser: noUser,
});

it.effect("the loaded catalog renders a row and a section per category", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(IntegrationsPageNoDeps, {});
    scene.given({ search: "", category: "all" }, queries(catalog));

    scene.expect(Locator.text("Gmail")).toExist();
    scene.expect(Locator.text("Notion")).toExist();
    scene.expect(Locator.text("Slack")).toExist();
    scene.expect(Locator.text("GitHub")).toExist();

    scene.expect(Locator.text("Featured")).toExist();
    scene.expect(Locator.text("Productivity")).toExist();
    scene.expect(Locator.text("Communication")).toExist();
    scene.expect(Locator.text("Developer")).toExist();

    scene.expect(Locator.text("Read, send, and organize email.")).toExist();
  }),
);

it.effect("a connected integration shows Connected instead of Connect", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(IntegrationsPageNoDeps, {});
    scene.given(
      { search: "", category: "all" },
      queries(catalog, { gmail: true }),
    );

    scene.expect(Locator.text("Connected")).toExist();
    // Notion is still unconnected: its row keeps the Connect button.
    scene.expect(Locator.text("Connect")).toExist();
  }),
);

it.effect("an expired integration is labelled Reconnect", () =>
  Effect.gen(function* () {
    const expired = integration({
      id: "slack",
      name: "Slack",
      description: "Send messages and search channels.",
      category: "communication",
      status: "expired",
      expiredAt: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString(),
    });

    const scene = yield* HtmlScene.make(IntegrationsPageNoDeps, {});
    scene.given({ search: "", category: "all" }, queries([expired]));

    scene.expect(Locator.text("Reconnect")).toExist();
    scene.expect(Locator.text("Disconnected 2 hours ago")).toExist();
  }),
);

it.effect("the header search event filters the list", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(IntegrationsPageNoDeps, {});
    scene.given({ search: "", category: "all" }, queries(catalog));

    scene.fireCustomEvent(INTEGRATIONS_SEARCH_EVENT, { detail: "slack" });

    scene.expect(Locator.text("Slack")).toExist();
    scene.expect(Locator.text("Gmail")).toBeAbsent();
    scene.expect(Locator.text("GitHub")).toBeAbsent();
  }),
);

it.effect("a category chip narrows the list to that category", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(IntegrationsPageNoDeps, {});
    scene.given({ search: "", category: "all" }, queries(catalog));

    scene.click(HtmlLocator.role("button", { name: "Communication" }));

    scene.expect(Locator.text("Slack")).toExist();
    scene.expect(Locator.text("Gmail")).toBeAbsent();
    scene.expect(Locator.text("GitHub")).toBeAbsent();
  }),
);

it.effect("an empty catalog renders the catalog empty state", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(IntegrationsPageNoDeps, {});
    scene.given({ search: "", category: "all" }, queries([]));

    scene.expect(Locator.text("No integrations available")).toExist();
    scene
      .expect(Locator.text("Check back later for new integrations"))
      .toExist();
  }),
);

it.effect("a search with no match renders the filtered empty state", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(IntegrationsPageNoDeps, {});
    scene.given({ search: "", category: "all" }, queries(catalog));

    scene.fireCustomEvent(INTEGRATIONS_SEARCH_EVENT, {
      detail: "no such app",
    });

    scene
      .expect(Locator.text('No integrations found for "no such app"'))
      .toExist();
    scene.expect(Locator.text("Clear filters")).toExist();
  }),
);

it.effect("Clear filters empties the search and asks the header to clear", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(IntegrationsPageNoDeps, {});
    scene.given({ search: "no such app", category: "all" }, queries(catalog));

    scene.click(HtmlLocator.role("button", { name: "Clear filters" }));
    scene.expectExact(ClearHeaderSearch);
    scene.resolve(ClearHeaderSearch, Component.noop);

    scene.expect(Locator.text("Gmail")).toExist();
  }),
);

it.effect("selecting a category then Clear filters resets both filters", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(IntegrationsPageNoDeps, {});
    story.given(
      { search: "slack", category: "communication" },
      queries(catalog),
    );

    story.send(IntegrationsMessage.PressedClearFilters());
    story.resolve(ClearHeaderSearch, Component.noop);

    assert.deepStrictEqual(story.model, {
      search: "",
      category: "all",
    });
  }),
);

it.effect("the loaded catalog starts with no filters", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(IntegrationsPageNoDeps, {});
    story.given({ search: "", category: "all" }, queries(catalog));

    story.send(IntegrationsMessage.PressedCategory({ category: "developer" }));
    assert.deepStrictEqual(story.model, {
      search: "",
      category: "developer",
    });
  }),
);
