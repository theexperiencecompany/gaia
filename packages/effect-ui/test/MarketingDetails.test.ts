import { MarkdownParser } from "@effect/ui/html";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  BlogDetailMessage,
  BlogDetailPageNoDeps,
  type BlogDetailProps,
  CopyPostLink,
  headingsOf,
  slugifyHeading,
  smartText,
} from "../src/pages/marketing/BlogDetailPage";
import {
  CopyShareLink,
  displayToolDescription,
  displayToolName,
  MarketplaceDetailMessage,
  MarketplaceDetailPageNoDeps,
  type MarketplaceDetailProps,
} from "../src/pages/marketing/MarketplaceDetailPage";

/**
 * The two marketing detail pages are server-loaded, so both branches render
 * from props. These tests pin the resting DOM the pixel gate compares — the
 * breadcrumb trail, the loaded document and its cross-links — plus the states
 * the React route can paint (a missing post) and the one live control each
 * page owns.
 */

// ---------------------------------------------------------------------------
// Blog detail
// ---------------------------------------------------------------------------

const CONTENT = `Intro paragraph with \`inline code\`.

## The First Decision

Body copy with a [link](https://example.com/page).

### A deeper heading

- one
- two

![A diagram](/images/blog/diagram.png)

\`\`\`typescript
const port = 5174;
\`\`\`

## The Architecture
`;

const blogProps = (
  overrides: Partial<BlogDetailProps> = {},
): BlogDetailProps => ({
  blog: {
    slug: "desktop",
    title: "Introducing GAIA Desktop",
    date: "2025-12-04",
    updated: "2025-12-10",
    authors: [
      {
        name: "Aryan Randeriya",
        role: "Founder & CEO",
        avatar: "https://github.com/aryanranderiya.png",
      },
    ],
    category: "Engineering",
    image: "/images/blog/desktop.webp",
    content: CONTENT,
  },
  suggestedPosts: [
    {
      slug: "monorepo",
      title: "One repo, many apps",
      date: "2025-12-14",
      category: "Engineering",
      image: "/images/blog/monorepo.webp",
      imageWidth: 1600,
      imageHeight: 900,
      featured: false,
      authors: [
        {
          name: "Ada Lovelace",
          role: "Founder",
          avatar: "https://example.com/ada.png",
        },
      ],
    },
  ],
  imageDimensions: { "/images/blog/diagram.png": { width: 1200, height: 600 } },
  shareUrl: "https://heygaia.io/blog/desktop",
  ...overrides,
});

it.effect(
  "blog detail: the heading ids and text come off the parsed document",
  () =>
    Effect.gen(function* () {
      const headings = headingsOf(MarkdownParser.parseMarkdown(CONTENT).blocks);

      assert.deepStrictEqual(
        headings.map((heading) => [heading.level, heading.id]),
        [
          [2, "the-first-decision"],
          [3, "a-deeper-heading"],
          [2, "the-architecture"],
        ],
      );
      assert.strictEqual(slugifyHeading("Why Open Source?"), "why-open-source");
    }),
);

it.effect("blog detail: text nodes take smartypants' typography", () =>
  Effect.sync(() => {
    assert.strictEqual(
      smartText('"How hard could it be?" I thought. "It\'s a wrapper."'),
      "\u201cHow hard could it be?\u201d I thought. \u201cIt\u2019s a wrapper.\u201d",
    );
    assert.strictEqual(
      smartText("It's a -- b --- c ..."),
      "It\u2019s a \u2013 b \u2014 c \u2026",
    );
  }),
);

it.effect(
  "blog detail: the loaded post renders its header, body and sidebar",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(BlogDetailPageNoDeps, blogProps());

      scene
        .expect(HtmlLocator.role("heading", { level: 1 }))
        .toHaveText("Introducing GAIA Desktop");
      scene
        .expect(
          Locator.attr(
            "class",
            "text-center text-4xl font-medium tracking-tight sm:text-5xl",
          ),
        )
        .toExist();

      // Breadcrumb trail: Blog links back, the category is the current crumb.
      scene
        .expect(HtmlLocator.role("link", { name: "Blog" }))
        .toHaveAttribute("href", "/blog");
      scene
        .expect(Locator.attr("aria-current", "page"))
        .toHaveText("Engineering");

      // Hero image at the React page's intrinsic box.
      const hero = scene.expect(
        Locator.attr("alt", "Introducing GAIA Desktop"),
      );
      hero.toHaveAttribute("src", "/images/blog/desktop.webp");
      hero.toHaveAttribute("width", "1920");
      hero.toHaveAttribute("height", "1080");

      // BlogMetadata: author avatar, the publish date and the revision.
      scene
        .expect(Locator.attr("alt", "Aryan Randeriya, Founder & CEO"))
        .toHaveCount(2);
      // HeroUI's AvatarImage reveals each slot with `data-loaded`: the header
      // and footer avatars plus the suggested card's.
      scene.expect(Locator.attr("data-loaded", "true")).toHaveCount(3);
      scene.expect(Locator.text("December 4, 2025")).toExist();
      scene.expect(Locator.text("(Updated December 10, 2025)")).toExist();
      scene.expect(Locator.text("Copy Link")).toExist();

      // The rendered markdown sits in MarkdownWrapper's prose box.
      scene
        .expect(
          Locator.attr(
            "class",
            "prose dark:prose-invert max-w-none text-[17px] leading-relaxed font-light text-zinc-300",
          ),
        )
        .toExist();

      // The rendered markdown: heading id, paragraph, link and inline code.
      scene
        .expect(
          HtmlLocator.role("heading", { level: 2, name: "The First Decision" }),
        )
        .toHaveAttribute("id", "the-first-decision");
      scene
        .expect(Locator.attr("href", "https://example.com/page"))
        .toHaveAttribute("rel", "noopener noreferrer");
      scene.expect(Locator.tag("code")).toExist();
      scene.expect(Locator.text("one")).toExist();

      // The inline image keeps the dimension map's box.
      const inline = scene.expect(Locator.attr("alt", "A diagram"));
      inline.toHaveAttribute("width", "1200");
      inline.toHaveAttribute("height", "600");

      // Table of contents, sticky aside included.
      scene.expect(Locator.attr("aria-label", "Table of contents")).toExist();
      scene
        .expect(HtmlLocator.role("link", { name: "The Architecture" }))
        .toHaveAttribute("href", "#the-architecture");

      // Suggested posts: a three-column grid of small cards titled h3.
      scene
        .expect(
          HtmlLocator.role("heading", { level: 2, name: "Suggested Posts" }),
        )
        .toExist();
      scene
        .expect(
          HtmlLocator.role("heading", {
            level: 3,
            name: "One repo, many apps",
          }),
        )
        .toExist();
      scene
        .expect(HtmlLocator.role("link", { name: /One repo, many apps/ }))
        .toHaveAttribute("href", "/blog/monorepo");
    }),
);

it.effect("blog detail: the copy button swaps its label", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(BlogDetailPageNoDeps, blogProps());

    story.send(BlogDetailMessage.PressedCopy());
    story.resolve(CopyPostLink, BlogDetailMessage.CopiedLink());
    assert.deepStrictEqual(story.model.copied, true);

    story.send(BlogDetailMessage.CopyFailed());
    assert.deepStrictEqual(story.model.copied, false);
  }),
);

it.effect("blog detail: a missing post renders the client's own 404 line", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      BlogDetailPageNoDeps,
      blogProps({ blog: null }),
    );

    scene
      .expect(
        Locator.attr(
          "class",
          "flex h-screen items-center justify-center text-medium font-medium text-foreground-500",
        ),
      )
      .toHaveText("Blog post not found.");
    scene.expect(HtmlLocator.role("heading", { level: 1 })).toBeAbsent();
  }),
);

// ---------------------------------------------------------------------------
// Marketplace detail
// ---------------------------------------------------------------------------

const marketplaceProps = (
  overrides: Partial<MarketplaceDetailProps> = {},
): MarketplaceDetailProps => ({
  integration: {
    integrationId: "airtable",
    slug: "airtable",
    name: "Airtable",
    description: "Create and update records in your bases.",
    category: "productivity",
    iconUrl: null,
    cloneCount: 0,
    toolCount: 2,
    tools: [
      { name: "AIRTABLE_CREATE_RECORD", description: "Create a record." },
      {
        name: "AIRTABLE_LIST_RECORDS",
        description: "List records in a base.",
      },
    ],
    publishedAt: null,
    creator: null,
    authType: "oauth",
    source: "platform",
    content: {
      useCases: ["Create a record from a meeting note."],
      howItWorks: [
        {
          title: "Connect your account",
          body: "Authorize Airtable once.",
        },
      ],
      faqs: [
        { question: "Is it free?", answer: "Yes, on the free plan." },
        { question: "Which tools?", answer: "Create and list records." },
      ],
    },
  },
  relatedIntegrations: [
    {
      integrationId: "gmail",
      slug: "gmail",
      name: "Gmail",
      description: "Read, send, and organize email.",
      category: "communication",
      iconUrl: null,
      cloneCount: 0,
      toolCount: 0,
      tools: [],
      publishedAt: null,
      creator: null,
    },
  ],
  relatedWorkflows: [],
  automateCombos: [
    {
      slug: "airtable-slack",
      toolA: "Airtable",
      toolB: "Slack",
      tagline: "Post new records to a channel.",
    },
  ],
  docsGuides: [
    { title: "Airtable guide", url: "https://docs.heygaia.io/airtable" },
  ],
  shareUrl: "https://heygaia.io/marketplace/airtable",
  ...overrides,
});

it.effect(
  "marketplace detail: the loaded integration keeps every section",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(
        MarketplaceDetailPageNoDeps,
        marketplaceProps(),
      );

      scene
        .expect(HtmlLocator.role("heading", { level: 1 }))
        .toHaveText("Airtable");
      scene
        .expect(Locator.text("Create and update records in your bases."))
        .toExist();

      // Breadcrumbs: Home and Marketplace link back, the category is current.
      scene
        .expect(HtmlLocator.role("link", { name: "Home" }))
        .toHaveAttribute("href", "/");
      scene
        .expect(HtmlLocator.role("link", { name: "Marketplace" }))
        .toHaveAttribute("href", "/marketplace");
      scene
        .expect(Locator.attr("aria-current", "page"))
        .toHaveText("Productivity");

      // Meta bar: category, the GAIA Team byline and the auth type.
      scene.expect(Locator.text("Category")).toExist();
      scene.expect(Locator.text("GAIA Team")).toExist();
      scene.expect(Locator.text("OAuth")).toExist();
      scene.expect(Locator.text("Created by")).toExist();

      // Use cases, the tools card and a tool's stripped label.
      scene.expect(Locator.text("What you can do with GAIA")).toExist();
      scene.expect(Locator.text("Available Tools (2)")).toExist();
      scene.expect(Locator.text("Create Record")).toExist();
      scene.expect(Locator.text("Create a record.")).toExist();

      // How it works, the FAQ (first answer open) and the CTA.
      scene.expect(Locator.text("How it works")).toExist();
      scene.expect(Locator.text("Connect your account")).toExist();
      scene.expect(Locator.text("Frequently asked questions")).toExist();
      scene.expect(Locator.text("Yes, on the free plan.")).toExist();
      scene
        .expect(HtmlLocator.role("link", { name: /Browse all integrations/ }))
        .toHaveAttribute("href", "/marketplace");

      // Related integrations, automate combos and docs guides.
      scene.expect(Locator.text("Related integrations")).toExist();
      scene
        .expect(HtmlLocator.role("link", { name: /Gmail/ }))
        .toHaveAttribute("href", "/marketplace/gmail");
      scene
        .expect(Locator.text("Automate this integration with other tools"))
        .toExist();
      scene
        .expect(HtmlLocator.role("link", { name: /Airtable \+ Slack/ }))
        .toHaveAttribute("href", "/automate/airtable-slack");
      scene.expect(Locator.text("Guides in the docs")).toExist();
      scene
        .expect(HtmlLocator.role("link", { name: /Airtable guide/ }))
        .toHaveAttribute("href", "https://docs.heygaia.io/airtable");
    }),
);

it.effect(
  "marketplace detail: related workflows render as community cards",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(MarketplaceDetailPageNoDeps, {
        ...marketplaceProps(),
        relatedWorkflows: [
          {
            id: "wf-1",
            slug: "daily-digest",
            title: "Daily digest",
            description: "Summarise new records every morning.",
            icon: null,
            icon_color: null,
            steps: [{ category: "gmail" }, { category: "airtable" }],
            creator: { id: "user-1", name: "Ada Lovelace", avatar: null },
            total_executions: 1200,
          },
          {
            id: "wf-2",
            slug: "system-one",
            title: "System workflow",
            description: "Provisioned when you connect.",
            icon: "ZapIcon",
            icon_color: "#72a3fe",
            steps: [],
            creator: { id: "system", name: "GAIA Team", avatar: null },
            total_executions: 0,
          },
        ],
      });

      scene
        .expect(Locator.text("Workflows that use this integration"))
        .toExist();
      scene
        .expect(HtmlLocator.role("link", { name: "Daily digest" }))
        .toHaveAttribute("href", "/use-cases/daily-digest");
      scene.expect(Locator.text("Ada Lovelace")).toExist();

      // The step icons are the shared tool catalog's, in their tiles.
      scene.expect(Locator.attr("src", "/images/icons/gmail.webp")).toExist();
      scene.expect(Locator.text("1.2k runs")).toExist();
      scene.expect(Locator.text("Create")).toExist();

      // A system creator keeps the card but loses its byline.
      scene
        .expect(
          Locator.inside(
            Locator.attr("href", "/use-cases/system-one"),
            Locator.text("GAIA Team"),
          ),
        )
        .toHaveCount(0);

      // The tile links to the rest of the marketplace's workflows.
      scene
        .expect(HtmlLocator.role("link", { name: "View more workflows" }))
        .toHaveAttribute("href", "/use-cases");
    }),
);

it.effect("marketplace detail: the FAQ opens one answer at a time", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      MarketplaceDetailPageNoDeps,
      marketplaceProps(),
    );

    scene
      .expect(
        Locator.inside(
          Locator.tag("section"),
          Locator.text("Yes, on the free plan."),
        ),
      )
      .toExist();
    scene.click(HtmlLocator.role("button", { name: /Which tools\?/ }));
    scene.expect(Locator.text("Create and list records.")).toExist();
    // The first answer stays mounted but hidden, as keepContentMounted leaves it.
    scene.expect(Locator.attr("hidden", "true")).toHaveCount(1);
  }),
);

it.effect(
  "marketplace detail: a community integration shows its byline and stats",
  () =>
    Effect.gen(function* () {
      const community = marketplaceProps();
      const scene = yield* HtmlScene.make(MarketplaceDetailPageNoDeps, {
        ...community,
        integration: {
          ...community.integration,
          integrationId: "community-tool",
          slug: "community-tool",
          source: "custom",
          creator: { name: "Ada Lovelace", picture: null },
          cloneCount: 1200,
          publishedAt: new Date(
            Date.now() - 3 * 86_400_000 - 60_000,
          ).toISOString(),
          authType: null,
        },
      });

      scene.expect(Locator.text("Ada Lovelace")).toExist();
      scene.expect(Locator.text("Users")).toExist();
      scene.expect(Locator.text("1200")).toExist();
      scene.expect(Locator.text("Published")).toExist();
      scene.expect(Locator.text("3 days ago")).toExist();
      scene.expect(Locator.text("No Auth")).toBeAbsent();
    }),
);

it.effect(
  "marketplace detail: sharing swaps the label back after the reset",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(
        MarketplaceDetailPageNoDeps,
        marketplaceProps(),
      );

      story.send(MarketplaceDetailMessage.PressedShare());
      story.resolve(CopyShareLink, MarketplaceDetailMessage.CopiedLink());
      assert.strictEqual(story.model.copied, true);

      story.send(MarketplaceDetailMessage.CopyFailed());
      assert.strictEqual(story.model.copied, false);
    }),
);

it.effect(
  "marketplace detail: tool names and copy lose the product prefix",
  () =>
    Effect.sync(() => {
      assert.strictEqual(
        displayToolName("AIRTABLE_CREATE_RECORD", "Airtable"),
        "Create Record",
      );
      assert.strictEqual(
        displayToolName("GITHUB_LIST_REPOSITORIES", "GitHub"),
        "List Repositories",
      );
      assert.strictEqual(
        displayToolDescription(
          "Create a record in Airtable using PUT",
          "Airtable",
        ),
        "Create a record using PUT",
      );
    }),
);
