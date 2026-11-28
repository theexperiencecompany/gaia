import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  type CommunityIntegration,
  MarketplaceMessage,
  MarketplacePageNoDeps,
  type MarketplaceProps,
} from "../src/pages/marketing/MarketplacePage";

/**
 * `/marketplace` renders one static header and A-to-Z directory from props and
 * one card grid from `GET /integrations/community`. These tests pin the
 * resting DOM the pixel gate compares (HeroUI Chip/Select/Input/Skeleton and
 * Pagination markup), the card fields the React card paints, and the two
 * lists' empty states.
 */

const DAY = 86_400_000;

const nativeIntegration = (
  overrides: Partial<CommunityIntegration> & {
    integrationId: string;
    name: string;
    description: string;
    category: string;
  },
): CommunityIntegration => ({
  slug: overrides.integrationId,
  iconUrl: null,
  cloneCount: 0,
  toolCount: 0,
  tools: [],
  publishedAt: null,
  creator: null,
  source: "platform",
  ...overrides,
});

const gmail = nativeIntegration({
  integrationId: "gmail",
  name: "Gmail",
  description: "Read, send, and organize email.",
  category: "communication",
});

const slack = nativeIntegration({
  integrationId: "slack",
  name: "Slack",
  description: "Send messages and search channels.",
  category: "communication",
});

const stripe: CommunityIntegration = {
  integrationId: "64f1c2a9b4e6d8a0f1b2c3d4",
  slug: "stripe",
  name: "Stripe",
  description: "Accept payments and reconcile invoices.",
  category: "finance",
  iconUrl: null,
  cloneCount: 1200,
  toolCount: 4,
  tools: [],
  publishedAt: new Date(Date.now() - 3 * DAY - 60_000).toISOString(),
  creator: { name: "Ada Lovelace", picture: null },
};

const props = (
  overrides: Partial<MarketplaceProps> = {},
): MarketplaceProps => ({
  native: [gmail, slack],
  directory: null,
  directoryTotalPages: 1,
  initialSearch: "",
  initialCategory: "all",
  ...overrides,
});

const model = {
  search: "",
  category: "all",
  sort: "popular" as const,
  page: 1,
  brokenIcons: [],
};

const page = (integrations: readonly CommunityIntegration[]) => ({
  integrations,
  total: integrations.length,
  has_more: false,
});

it.effect("the page starts on the URL's filters", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(
      MarketplacePageNoDeps,
      props({ initialSearch: "stripe", initialCategory: "finance" }),
    );

    story.loaded("community", page([stripe]));

    assert.deepStrictEqual(story.model, {
      search: "stripe",
      category: "finance",
      sort: "popular",
      page: 1,
      brokenIcons: [],
    });
    assert.deepStrictEqual(story.queryInfo, [
      {
        name: "community",
        query: "Marketplace/ListCommunityIntegrations",
        args: {
          sort: "popular",
          category: "finance",
          search: "stripe",
          offset: 0,
        },
      },
    ]);
  }),
);

it.effect("resting render: the header, chips, sort and search field", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MarketplacePageNoDeps, props());
    scene.given(model, { community: page([stripe]) });

    scene
      .expect(HtmlLocator.role("heading", { level: 1 }))
      .toHaveText("Integration Marketplace");
    scene
      .expect(
        Locator.text(
          "GAIA's integration marketplace is the catalogue of tools GAIA can connect to.",
        ),
      )
      .toExist();

    // `chip({ size: "lg" })`: ten flat chips plus the solid "All".
    scene
      .expect(
        Locator.attr(
          "class",
          "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-primary text-primary-foreground cursor-pointer font-light! backdrop-blur-2xl!",
        ),
      )
      .toHaveText("All");
    scene
      .expect(
        Locator.attr(
          "class",
          "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-default/40 cursor-pointer font-light! backdrop-blur-2xl! bg-white/5! text-foreground-500",
        ),
      )
      .toHaveCount(10);

    // HeroUI Select at rest: the selected label and the popover chevron.
    scene
      .expect(Locator.attr("data-slot", "trigger"))
      .toHaveAttribute("aria-label", "Sort by");
    scene.expect(Locator.attr("data-slot", "value")).toHaveText("Most Popular");
    scene
      .expect(Locator.attr("data-slot", "selectorIcon"))
      .toHaveAttribute("data-open", "false");

    const search = scene.expect(
      Locator.attr("placeholder", "Search integrations..."),
    );
    search.toHaveAttribute("type", "search");
    search.toHaveAttribute("data-has-start-content", "true");
    scene.expect(Locator.tag("input")).toHaveCount(1);
    // Two filter glyphs, plus the cards' inlined byline/stats icons.
    scene.expect(Locator.tag("svg")).toHaveCount(8);
  }),
);

it.effect("the loaded catalog renders native cards first, then the page", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MarketplacePageNoDeps, props());
    scene.given(model, { community: page([stripe]) });

    scene
      .expect(Locator.text("3 integrations found"))
      .toHaveAttribute("class", "mb-6 text-sm text-zinc-500");

    scene.expect(Locator.attr("href", "/marketplace/gmail")).toExist();
    scene.expect(Locator.attr("href", "/marketplace/slack")).toExist();
    scene.expect(Locator.attr("href", "/marketplace/stripe")).toExist();

    // The card's category label is title-cased, not the browse taxonomy's.
    scene
      .expect(
        Locator.inside(
          Locator.attr("href", "/marketplace/gmail"),
          Locator.text("Communication"),
        ),
      )
      .toExist();
    scene
      .expect(
        Locator.inside(
          Locator.attr("href", "/marketplace/stripe"),
          Locator.text("Finance"),
        ),
      )
      .toExist();
    scene
      .expect(Locator.text("Accept payments and reconcile invoices."))
      .toHaveAttribute(
        "class",
        "line-clamp-2 text-sm text-zinc-400 leading-relaxed",
      );

    // Platform byline and community byline.
    scene.expect(Locator.text("GAIA Team")).toExist();
    scene.expect(Locator.text("Ada Lovelace")).toExist();
    scene.expect(Locator.text("1.2k")).toExist();
    scene.expect(Locator.text("3 days ago")).toExist();

    // Every card links to its detail page.
    scene
      .expect(HtmlLocator.role("link", { name: /Stripe/ }))
      .toHaveAttribute("href", "/marketplace/stripe");
    scene
      .expect(HtmlLocator.role("link", { name: /Gmail/ }))
      .toHaveAttribute("href", "/marketplace/gmail");
  }),
);

it.effect("typing in the search field asks for the query", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MarketplacePageNoDeps, props());
    scene.given(model, { community: page([stripe]) });

    scene.type(HtmlLocator.placeholder("Search integrations..."), "slack");
    scene.loaded("community", page([]));

    // The native cards filter locally; the query returns the search's page.
    scene.expect(Locator.attr("href", "/marketplace/slack")).toExist();
    scene.expect(Locator.attr("href", "/marketplace/gmail")).toBeAbsent();
    scene.expect(Locator.attr("href", "/marketplace/stripe")).toBeAbsent();
  }),
);

it.effect("a search keeps the model at page 1 and carries its args", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(MarketplacePageNoDeps, props());
    story.given({ ...model, page: 3 }, { community: page([stripe]) });

    story.send(MarketplaceMessage.UpdatedSearchQuery({ query: "slack" }));
    story.loaded("community", page([]));

    assert.deepStrictEqual(story.model, {
      search: "slack",
      category: "all",
      sort: "popular",
      page: 1,
      brokenIcons: [],
    });
    assert.deepStrictEqual(story.queryInfo[0]?.args, {
      sort: "popular",
      category: "all",
      search: "slack",
      offset: 0,
    });
  }),
);

it.effect("the search field filters the native cards client-side", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MarketplacePageNoDeps, props());
    scene.given({ ...model, search: "slack" }, { community: page([]) });

    scene.expect(Locator.attr("href", "/marketplace/slack")).toExist();
    scene.expect(Locator.attr("href", "/marketplace/gmail")).toBeAbsent();
    scene.expect(Locator.text("1 integration found")).toExist();
  }),
);

it.effect("a category chip narrows the native cards", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MarketplacePageNoDeps, props());
    scene.given(model, { community: page([stripe]) });

    scene.click(Locator.text("Developer"));
    scene.loaded("community", page([]));

    // No card sits in Developer, so the fetched empty page shows the empty state.
    scene.expect(Locator.attr("href", "/marketplace/gmail")).toBeAbsent();
    scene.expect(Locator.attr("href", "/marketplace/stripe")).toBeAbsent();
    scene.expect(Locator.text("No integrations found")).toExist();
  }),
);

it.effect("sorting re-queries with the selected sort", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(MarketplacePageNoDeps, props());
    story.given(model, { community: page([stripe]) });

    story.send(MarketplaceMessage.SelectedSort({ sort: "recent" }));
    story.loaded("community", page([stripe]));

    assert.deepStrictEqual(story.model, {
      search: "",
      category: "all",
      sort: "recent",
      page: 1,
      brokenIcons: [],
    });
    assert.deepStrictEqual(story.queryInfo[0]?.args, {
      sort: "recent",
      category: "all",
      search: "",
      offset: 0,
    });
  }),
);

it.effect("pressing a page asks for its offset and keeps the filters", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(MarketplacePageNoDeps, props());
    story.given(model, { community: page([stripe]) });

    story.send(MarketplaceMessage.PressedPage({ page: 3 }));
    story.loaded("community", page([stripe]));

    assert.deepStrictEqual(story.model, {
      search: "",
      category: "all",
      sort: "popular",
      page: 3,
      brokenIcons: [],
    });
    assert.deepStrictEqual(story.queryInfo[0]?.args, {
      sort: "popular",
      category: "all",
      search: "",
      offset: 36,
    });
  }),
);

it.effect("an empty catalogue renders the empty state", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      MarketplacePageNoDeps,
      props({ native: [] }),
    );
    scene.given(model, { community: page([]) });

    scene.expect(Locator.text("0 integrations found")).toExist();
    scene
      .expect(Locator.text("No integrations found"))
      .toHaveAttribute("class", "text-zinc-400");
    scene
      .expect(Locator.text("Try adjusting your search or filters"))
      .toHaveAttribute("class", "mt-2 text-sm text-zinc-500");
    scene
      .expect(
        Locator.attr(
          "class",
          "grid grid-cols-1 gap-6 md:grid-cols-2 lg:grid-cols-3",
        ),
      )
      .toBeAbsent();
  }),
);

it.effect("before the first page arrives the grid is six skeleton cards", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(MarketplacePageNoDeps, props());
    scene.keepPending("community");

    scene.expect(Locator.text("Loading...")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "opacity-0 group-data-[loaded=true]:opacity-100 transition-opacity motion-reduce:transition-none !duration-300",
        ),
      )
      .toHaveCount(6 * 9);
  }),
);

it.effect("more than one page renders HeroUI's pagination", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      MarketplacePageNoDeps,
      props({ native: [] }),
    );
    scene.given(model, {
      community: { integrations: [stripe], total: 54, has_more: true },
    });

    scene
      .expect(Locator.attr("aria-label", "pagination navigation"))
      .toHaveAttribute("data-total", "3");
    scene
      .expect(Locator.attr("aria-label", "pagination item 1 active"))
      .toHaveAttribute("data-active", "true");
    scene.expect(Locator.attr("aria-label", "pagination item 2")).toExist();
    // Prev is disabled on page 1; next is live.
    scene
      .expect(Locator.attr("aria-label", "previous page button"))
      .toHaveAttribute("data-disabled", "true");
    scene
      .expect(Locator.attr("aria-label", "next page button"))
      .toHaveAttribute("data-disabled", "false");
  }),
);

it.effect("the A-to-Z directory lists every integration", () =>
  Effect.gen(function* () {
    const directory = {
      page: 1,
      sections: [
        {
          id: "directory-native",
          label: "Built by GAIA",
          items: [
            { slug: "gmail", name: "Gmail" },
            { slug: "slack", name: "Slack" },
          ],
        },
        {
          id: "directory-community",
          label: "Community",
          items: [{ slug: "stripe", name: "Stripe" }],
        },
      ],
    };
    const scene = yield* HtmlScene.make(
      MarketplacePageNoDeps,
      props({ directory, directoryTotalPages: 2 }),
    );
    scene.given(model, { community: page([stripe]) });

    scene
      .expect(HtmlLocator.role("heading", { level: 2 }))
      .toHaveText("All integrations");
    scene.expect(Locator.text("Built by GAIA")).toExist();
    scene.expect(Locator.text("Community")).toExist();
    scene
      .expect(HtmlLocator.role("link", { name: "Stripe" }))
      .toHaveAttribute("href", "/marketplace/stripe");

    // HubPagination: page 1 is the current span, page 2 is a link.
    scene
      .expect(Locator.attr("aria-label", "Integration directory pages"))
      .toExist();
    scene.expect(Locator.attr("aria-current", "page")).toHaveText("1");
    scene
      .expect(Locator.attr("aria-label", "Integration directory, page 2"))
      .toHaveAttribute("href", "/marketplace/page/2");
  }),
);

it.effect("a failed icon URL is remembered and falls back", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(MarketplacePageNoDeps, props());
    story.given(model, { community: page([stripe]) });

    story.send(MarketplaceMessage.FailedIcon({ id: "missing-icon" }));

    assert.deepStrictEqual(story.model.brokenIcons, ["missing-icon"]);
  }),
);

it.effect("a remembered broken icon paints the package fallback", () =>
  Effect.gen(function* () {
    const withIcon: CommunityIntegration = {
      ...stripe,
      integrationId: "community-with-icon",
      slug: "community-with-icon",
      iconUrl: "https://example.com/missing.png",
    };
    const scene = yield* HtmlScene.make(
      MarketplacePageNoDeps,
      props({ native: [] }),
    );
    scene.given(
      { ...model, brokenIcons: ["community-with-icon"] },
      { community: page([withIcon]) },
    );

    scene
      .expect(Locator.attr("src", "https://example.com/missing.png"))
      .toBeAbsent();
    scene
      .expect(
        Locator.inside(
          Locator.attr("href", "/marketplace/community-with-icon"),
          Locator.attr(
            "class",
            "flex h-9 w-9 aspect-square items-center justify-center rounded-xl bg-zinc-700 text-sm font-medium text-zinc-300",
          ),
        ),
      )
      .toExist();
  }),
);
