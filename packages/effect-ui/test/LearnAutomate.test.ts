import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  AutomateAppPageNoDeps,
  AutomateDetailMessage,
  AutomateDetailPageNoDeps,
  type AutomateDetailProps,
} from "../src/pages/marketing/AutomateDetailPage";
import {
  AutomateMessage,
  AutomatePageNoDeps,
  type AutomateProps,
} from "../src/pages/marketing/AutomatePage";
import {
  LearnDetailMessage,
  LearnDetailPageNoDeps,
  type LearnDetailProps,
} from "../src/pages/marketing/LearnDetailPage";
import {
  LearnCategoryPageNoDeps,
  type LearnCategoryProps,
  LearnPageNoDeps,
  type LearnProps,
} from "../src/pages/marketing/LearnPage";

/**
 * `/learn` and `/automate` are server-loaded hub/detail templates: the routes
 * resolve the translated strings, the paging and the cross-links, and the
 * Effect page renders the same DOM the React branch does. These tests pin that
 * resting DOM — headings, cards, favicon tiles, pagination, the two HeroUI
 * `Button as="a"` CTAs and the FAQ's single-selection state — using the pages
 * the migration samples name (`/learn/ai-agent`,
 * `/learn/category/ai-concepts`, `/automate/airtable-notion`,
 * `/automate/with/gmail`, and page 2).
 */

// ---------------------------------------------------------------------------
// /learn
// ---------------------------------------------------------------------------

const learnProps: LearnProps = {
  heading: "AI & Productivity Glossary",
  subtitle:
    "Understand the key concepts behind AI agents, automation, and modern productivity tools.",
  categories: [
    { key: "ai-concepts", label: "AI Concepts" },
    { key: "productivity", label: "Productivity" },
    { key: "automation", label: "Automation" },
  ],
  terms: [
    {
      slug: "ai-agent",
      term: "AI Agent",
      definition: "A system that plans and acts on your behalf.",
      category: "ai-concepts",
    },
    {
      slug: "agent-memory",
      term: "Agent Memory",
      definition: "What an agent keeps between conversations.",
      category: "ai-concepts",
    },
    {
      slug: "deep-work",
      term: "Deep Work",
      definition: "Uninterrupted time on a demanding task.",
      category: "productivity",
    },
  ],
  page: 1,
  totalPages: 2,
};

const HUB_CARD =
  "group flex flex-col gap-2 rounded-3xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";

it.effect("learn hub: headings, category sections and cards render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LearnPageNoDeps, learnProps);

    scene
      .expect(Locator.attr("class", "mx-auto max-w-5xl px-6 pt-36 pb-24"))
      .toExist();
    scene.expect(Locator.attr("class", "mb-16 text-center")).toExist();
    scene
      .expect(
        HtmlLocator.role("heading", { name: learnProps.heading, level: 1 }),
      )
      .toExist();
    scene.expect(Locator.text(learnProps.subtitle)).toExist();

    // Only categories with terms on this page render a section.
    scene.expect(Locator.attr("class", "mb-14")).toHaveCount(2);
    scene
      .expect(HtmlLocator.role("heading", { name: "AI Concepts", level: 2 }))
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "Productivity", level: 2 }))
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "Automation", level: 2 }))
      .toBeAbsent();

    scene.expect(Locator.attr("class", HUB_CARD)).toHaveCount(3);
    scene
      .expect(
        HtmlLocator.role("link", {
          name: /AI Agent/,
        }),
      )
      .toHaveAttribute("href", "/learn/ai-agent");
    scene.expect(Locator.attr("href", "/learn/agent-memory")).toExist();
    scene.expect(Locator.attr("href", "/learn/deep-work")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "line-clamp-3 text-sm leading-relaxed text-zinc-400",
        ),
      )
      .toHaveCount(3);
  }),
);

it.effect("learn hub: page two links back and marks itself current", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LearnPageNoDeps, {
      ...learnProps,
      page: 2,
    });

    // The prev arrow and the page-one number share the hub's own href.
    scene.expect(Locator.attr("href", "/learn")).toHaveCount(2);
    scene.expect(Locator.attr("rel", "prev")).toHaveAttributes({
      href: "/learn",
      "aria-label": "\u2190 Previous page",
    });
    scene.expect(Locator.attr("href", "/learn/page/1")).toBeAbsent();
    scene.expect(Locator.attr("aria-current", "page")).toHaveText("2");
    scene.expect(Locator.attr("rel", "next")).toBeAbsent();
  }),
);

it.effect("learn hub: a locale prefix localizes the cards and pager", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LearnPageNoDeps, {
      ...learnProps,
      hrefPrefix: "/es",
    });

    scene.expect(Locator.attr("href", "/es/learn/ai-agent")).toExist();
    scene.expect(Locator.attr("href", "/es/learn/page/2")).toExist();
  }),
);

// ---------------------------------------------------------------------------
// /learn/category/[category]
// ---------------------------------------------------------------------------

const learnCategoryProps: LearnCategoryProps = {
  breadcrumbs: [
    { label: "Home", href: "/" },
    { label: "Glossary", href: "/learn" },
    { label: "AI Concepts", href: null },
  ],
  title: "AI Concepts",
  subtitle:
    "2 AI Concepts terms explained in plain English, and how GAIA puts each one to work.",
  terms: learnProps.terms.filter((term) => term.category === "ai-concepts"),
};

it.effect("learn category: breadcrumbs, header and the term grid render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      LearnCategoryPageNoDeps,
      learnCategoryProps,
    );

    scene
      .expect(Locator.attr("class", "mx-auto max-w-5xl px-6 pt-36 pb-24"))
      .toExist();
    scene
      .expect(Locator.attr("aria-label", "Breadcrumbs"))
      .toHaveAttribute("class", "mb-8");
    scene
      .expect(HtmlLocator.role("link", { name: "Glossary" }))
      .toHaveAttribute("href", "/learn");
    scene
      .expect(Locator.attr("aria-current", "page"))
      .toHaveText("AI Concepts");

    scene
      .expect(HtmlLocator.role("heading", { name: "AI Concepts", level: 1 }))
      .toExist();
    scene.expect(Locator.text(learnCategoryProps.subtitle)).toExist();
    scene
      .expect(Locator.attr("class", "grid gap-4 sm:grid-cols-2 lg:grid-cols-3"))
      .toExist();
    scene.expect(Locator.attr("class", HUB_CARD)).toHaveCount(2);
    scene.expect(Locator.attr("href", "/learn/deep-work")).toBeAbsent();
  }),
);

// ---------------------------------------------------------------------------
// /learn/[term]
// ---------------------------------------------------------------------------

const learnDetailProps: LearnDetailProps = {
  breadcrumbs: [
    { label: "Home", href: "/" },
    { label: "Glossary", href: "/learn" },
    { label: "AI Agent", href: null },
  ],
  term: "AI Agent",
  definition: "An AI agent plans a task and acts on it with the tools it has.",
  understandingHeading: "Understanding AI Agent",
  extendedDescription:
    "An agent turns a goal into steps.\n\nIt keeps the state of each step.",
  gaiaHeading: "How GAIA Uses AI Agent",
  howGaiaUsesIt:
    "GAIA runs the same loop across your tools.\n\nIt reports back once.",
  relatedHeading: "Related Concepts",
  relatedTerms: [
    {
      slug: "agent-memory",
      term: "Agent Memory",
      definition: "What an agent keeps between conversations.",
    },
    {
      slug: "mcp",
      term: "MCP",
      definition: "The protocol that lets an agent call a tool.",
    },
  ],
  faqHeading: "Frequently Asked Questions",
  faqs: [
    { question: "What is an AI agent?", answer: "A system that acts." },
    { question: "Is GAIA an AI agent?", answer: "Yes, and an assistant." },
  ],
  toolsHeading: "Tools That Use AI Agent",
  tools: [
    {
      href: "/compare/chatgpt",
      title: "GAIA vs ChatGPT",
      description: "A chat window, or an assistant that acts?",
    },
  ],
  automationsHeading: "Related Automations",
  automations: [
    {
      slug: "airtable-notion",
      title: "Airtable + Notion",
      tagline: "Keep your databases and docs in step.",
      apps: [
        { slug: "airtable", name: "Airtable" },
        { slug: "notion", name: "Notion" },
      ],
    },
  ],
  docsHeading: "Guides in the Docs",
  docs: [
    {
      title: "AI Agents vs AI Assistants: Autonomy vs Assistance",
      url: "https://docs.heygaia.io/knowledge/comparisons/ai-agents-vs-assistants",
    },
  ],
  exploreHeading: "Explore More",
  explore: [
    {
      href: "/compare",
      title: "Compare GAIA with Alternatives",
      description:
        "See how GAIA stacks up against other AI productivity tools in detailed comparisons",
    },
    {
      href: "/for",
      title: "GAIA for Your Role",
      description:
        "Discover how GAIA helps professionals in different roles leverage AI for productivity",
    },
  ],
};

const CARD =
  "group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";

it.effect("learn detail: hero, prose sections and related cards render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      LearnDetailPageNoDeps,
      learnDetailProps,
    );

    scene
      .expect(Locator.attr("class", "mx-auto max-w-4xl px-6 pt-36 pb-24"))
      .toExist();
    scene
      .expect(Locator.attr("aria-label", "Breadcrumbs"))
      .toHaveAttribute("class", "mb-8");
    scene.expect(Locator.attr("aria-current", "page")).toHaveText("AI Agent");

    scene
      .expect(HtmlLocator.role("heading", { name: "AI Agent", level: 1 }))
      .toHaveAttribute(
        "class",
        "mb-6 font-serif text-5xl font-normal text-white md:text-6xl",
      );
    // The definition sits on its own card.
    scene
      .expect(Locator.attr("class", "rounded-3xl bg-zinc-800 p-8"))
      .toHaveText(learnDetailProps.definition);

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Understanding AI Agent",
          level: 2,
        }),
      )
      .toHaveAttribute("class", "mb-4 text-3xl font-semibold text-white");
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "How GAIA Uses AI Agent",
          level: 2,
        }),
      )
      .toHaveAttribute("class", "mb-4 text-2xl font-semibold text-emerald-400");
    // Two paragraphs in each prose block, each with the trailing rule.
    scene
      .expect(
        Locator.attr(
          "class",
          "text-lg leading-relaxed text-zinc-300 mb-4 last:mb-0",
        ),
      )
      .toHaveCount(4);

    // Related concepts: the two-column card grid.
    scene
      .expect(
        HtmlLocator.role("heading", { name: "Related Concepts", level: 2 }),
      )
      .toExist();
    // Related concepts, docs and the explore pair are all two-column grids.
    scene
      .expect(Locator.attr("class", "grid gap-4 sm:grid-cols-2"))
      .toHaveCount(3);
    scene.expect(Locator.attr("href", "/learn/mcp")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "line-clamp-2 text-sm leading-relaxed text-zinc-400",
        ),
      )
      .toHaveCount(2);

    // Tools, automations, docs and the explore pair all reuse the link card.
    scene.expect(Locator.attr("class", CARD)).toHaveCount(6);
    scene.expect(Locator.attr("href", "/compare/chatgpt")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "mb-1 text-base font-medium text-white group-hover:text-primary",
        ),
      )
      .toHaveCount(1);
    scene.expect(Locator.attr("href", "/automate/airtable-notion")).toExist();
    scene.expect(Locator.text("docs.heygaia.io")).toExist();
    scene.expect(Locator.attr("href", "/for")).toExist();
  }),
);

it.effect("learn detail: the FAQ opens its first answer and toggles", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      LearnDetailPageNoDeps,
      learnDetailProps,
    );

    const [first, second] = learnDetailProps.faqs;
    if (first === undefined || second === undefined) {
      throw new Error("fixture needs two questions");
    }

    scene
      .expect(HtmlLocator.role("button", { name: first.question }))
      .toHaveAttribute("aria-expanded", "true");
    scene
      .expect(Locator.attr("id", "learn-detail-faq-region-0"))
      .toHaveAttribute("hidden", false);
    scene
      .expect(Locator.attr("id", "learn-detail-faq-region-1"))
      .toHaveAttribute("hidden");

    scene
      .click(HtmlLocator.role("button", { name: second.question }))
      .expect(HtmlLocator.role("button", { name: second.question }))
      .toHaveAttribute("aria-expanded", "true")
      .expect(HtmlLocator.role("button", { name: first.question }))
      .toHaveAttribute("aria-expanded", "false");
  }),
);

it.effect(
  "learn detail: the accordion keeps one open question in the Model",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(LearnDetailPageNoDeps, learnDetailProps);

      assert.strictEqual(story.model.openQuestion, "What is an AI agent?");

      story.send(
        LearnDetailMessage.PressedQuestion({
          question: "Is GAIA an AI agent?",
        }),
      );
      assert.strictEqual(story.model.openQuestion, "Is GAIA an AI agent?");

      story.send(
        LearnDetailMessage.PressedQuestion({
          question: "Is GAIA an AI agent?",
        }),
      );
      assert.strictEqual(story.model.openQuestion, null);
    }),
);

it.effect("learn detail: empty related sections render nothing", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LearnDetailPageNoDeps, {
      ...learnDetailProps,
      relatedTerms: [],
      tools: [],
      automations: [],
      docs: [],
    });

    scene
      .expect(
        HtmlLocator.role("heading", { name: "Related Concepts", level: 2 }),
      )
      .toBeAbsent();
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Tools That Use AI Agent",
          level: 2,
        }),
      )
      .toBeAbsent();
    scene
      .expect(
        HtmlLocator.role("heading", { name: "Related Automations", level: 2 }),
      )
      .toBeAbsent();
    scene
      .expect(
        HtmlLocator.role("heading", { name: "Guides in the Docs", level: 2 }),
      )
      .toBeAbsent();
    // The FAQ and the explore pair are unconditional.
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Frequently Asked Questions",
          level: 2,
        }),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "Explore More", level: 2 }))
      .toExist();
  }),
);

// ---------------------------------------------------------------------------
// /automate
// ---------------------------------------------------------------------------

const automateProps: AutomateProps = {
  heading: "Automate Any Two Tools Together",
  subtitle:
    "Most tools do not talk to each other. Pick a pair and GAIA runs the work between them.",
  countLabel: "217 automation combos",
  letters: [
    { letter: "A", href: "#letter-A" },
    { letter: "G", href: "/automate/page/3#letter-G" },
  ],
  groups: [
    {
      letter: "A",
      combos: [
        {
          slug: "airtable-notion",
          toolA: "Airtable",
          toolASlug: "airtable",
          toolB: "Notion",
          toolBSlug: "notion",
          tagline: "Keep your databases and docs in step.",
        },
        {
          slug: "google-docs-notion",
          toolA: "Google Docs",
          toolASlug: "google-docs",
          toolB: "Notion",
          toolBSlug: "notion",
          tagline: "Turn a doc into a page.",
        },
      ],
    },
  ],
  page: 1,
  totalPages: 2,
  cta: {
    heading: "Don't see your combo?",
    description:
      "Browse the full integration marketplace or connect any tool via MCP.",
    label: "Browse marketplace",
    href: "/marketplace",
  },
};

const HUB_GRID_CARD =
  "group flex flex-col gap-3 rounded-3xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";

it.effect("automate hub: letter nav, grouped cards, pager and CTA render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(AutomatePageNoDeps, automateProps);

    scene
      .expect(Locator.attr("class", "mx-auto max-w-5xl px-6 pt-36 pb-24"))
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", { name: automateProps.heading, level: 1 }),
      )
      .toExist();
    scene.expect(Locator.text(automateProps.subtitle)).toExist();
    scene
      .expect(Locator.attr("class", "mt-3 text-sm text-zinc-500"))
      .toHaveText("217 automation combos");

    // The jump nav: the current page's letter anchors, the rest cross-page.
    scene.expect(Locator.attr("class", "mb-12 flex flex-wrap gap-2")).toExist();
    scene
      .expect(HtmlLocator.role("link", { name: "A" }))
      .toHaveAttribute("href", "#letter-A");
    scene
      .expect(HtmlLocator.role("link", { name: "G" }))
      .toHaveAttribute("href", "/automate/page/3#letter-G");

    // One section per letter on this page, its id the jump target.
    scene.expect(Locator.attr("id", "letter-A")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "mb-4 border-b border-zinc-700 pb-2 text-xl font-semibold text-zinc-300",
        ),
      )
      .toHaveText("A");
    scene.expect(Locator.attr("class", HUB_GRID_CARD)).toHaveCount(2);
    scene
      .expect(
        Locator.attr(
          "class",
          "line-clamp-2 text-sm leading-relaxed text-zinc-500",
        ),
      )
      .toHaveCount(2);

    // `ToolFavicon` reads the same per-tool domains: Google Docs has no tile.
    scene
      .expect(
        Locator.attr(
          "class",
          "relative flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded-md",
        ),
      )
      .toHaveCount(3);
    scene
      .expect(
        Locator.attr(
          "src",
          "https://www.google.com/s2/favicons?domain=airtable.com&sz=128",
        ),
      )
      .toExist();
    scene
      .expect(
        Locator.attr(
          "src",
          "https://www.google.com/s2/favicons?domain=notion.so&sz=128",
        ),
      )
      .toHaveCount(2);
    scene
      .expect(
        Locator.attr(
          "src",
          "https://www.google.com/s2/favicons?domain=docs.google.com&sz=128",
        ),
      )
      .toBeAbsent();

    scene.expect(Locator.attr("href", "/automate/page/2")).toExist();
    scene.expect(Locator.attr("aria-current", "page")).toHaveText("1");

    // The CTA is a HeroUI primary Button rendered as an anchor.
    const cta = scene.expect(
      HtmlLocator.role("button", { name: automateProps.cta.label }),
    );
    cta.toHaveAttributes({
      href: "/marketplace",
      class: /rounded-medium/,
      "data-react-aria-pressable": "true",
    });
    scene
      .expect(
        Locator.attr("class", "mt-8 rounded-3xl bg-zinc-800 p-8 text-center"),
      )
      .toExist();
  }),
);

it.effect("automate hub: page two and the Model stay total", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(AutomatePageNoDeps, {
      ...automateProps,
      page: 2,
    });

    scene
      .expect(Locator.attr("rel", "prev"))
      .toHaveAttribute("href", "/automate");
    scene.expect(Locator.attr("aria-current", "page")).toHaveText("2");
    scene.expect(Locator.attr("rel", "next")).toBeAbsent();

    const story = yield* Story.make(AutomatePageNoDeps, automateProps);
    assert.deepStrictEqual(story.model, {});
    story.send(AutomateMessage.NothingChanged());
    assert.deepStrictEqual(story.model, {});
  }),
);

// ---------------------------------------------------------------------------
// /automate/[combo]
// ---------------------------------------------------------------------------

const comboDetailProps: AutomateDetailProps = {
  breadcrumbs: [
    { label: "Home", href: "/" },
    { label: "Automate", href: "/automate" },
    { label: "Airtable + Notion", href: null },
  ],
  badges: { integration: "Integration", poweredBy: "Powered by GAIA" },
  heading: "Automate Airtable + Notion with GAIA",
  tagline: "Keep your databases and docs in step.",
  intro: "Airtable holds the rows; Notion holds the words.\n\nGAIA moves both.",
  useCases: {
    heading: "4 things you can automate",
    subtitle: "Everything GAIA can do when Airtable and Notion are connected.",
    items: [
      {
        title: "Sync new rows",
        description: "Publish every new record as a Notion page.",
      },
      {
        title: "Close the loop",
        description: "Update the row when the page is approved.",
      },
    ],
  },
  howItWorks: {
    heading: "How to set it up",
    subtitle: "Connect Airtable and Notion to GAIA in three steps.",
    steps: [
      { title: "Connect Airtable", description: "Authorize the base." },
      { title: "Connect Notion", description: "Authorize the workspace." },
      { title: "Describe the flow", description: "Say what should move." },
    ],
  },
  faq: {
    heading: "Frequently Asked Questions",
    items: [
      { question: "Do I need both tools?", answer: "Yes, to sync them." },
      { question: "Is it real time?", answer: "It runs on a schedule." },
    ],
  },
  integrations: {
    heading: "Explore individual integrations",
    items: [
      {
        href: "/marketplace/airtable",
        title: "Airtable Integration",
        description:
          "See everything GAIA can do with Airtable, including triggers, actions, and ready-made workflows.",
      },
      {
        href: "/marketplace/notion",
        title: "Notion Integration",
        description:
          "Discover the full set of Notion automations available through GAIA.",
      },
    ],
  },
  comparisons: {
    heading: "Compare the tools",
    items: [
      {
        href: "/compare/airtable",
        title: "GAIA vs Airtable: full comparison",
        description: "See how GAIA compares to Airtable head-to-head.",
      },
    ],
  },
  relatedRows: [
    {
      before: "More automations with ",
      after: "Airtable",
      app: { slug: "airtable", name: "Airtable" },
      combos: [
        {
          slug: "airtable-slack",
          title: "Airtable + Slack",
          tagline: "Post every new record where the team talks.",
          apps: [
            { slug: "airtable", name: "Airtable" },
            { slug: "slack", name: "Slack" },
          ],
        },
      ],
      allLink: {
        href: "/automate/with/airtable",
        label: "All 12 Airtable automations",
      },
    },
  ],
  docs: {
    heading: "Guides in the Docs",
    guides: [
      {
        title: "Managing Tasks & Todos",
        url: "https://docs.heygaia.io/guides/tasks-todos",
      },
    ],
  },
  more: {
    heading: "Explore more automation combos",
    description:
      "GAIA supports dozens of tool combinations. Explore more ways to automate your workflow.",
    label: "Browse marketplace",
    href: "/marketplace",
  },
};

it.effect("automate detail: hero, badges, use cases and steps render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      AutomateDetailPageNoDeps,
      comboDetailProps,
    );

    scene
      .expect(Locator.attr("class", "mx-auto max-w-4xl px-6 pt-36 pb-24"))
      .toExist();
    scene
      .expect(Locator.attr("aria-label", "Breadcrumbs"))
      .toHaveAttribute("class", "mb-8");
    scene
      .expect(Locator.attr("aria-current", "page"))
      .toHaveText("Airtable + Notion");

    // The two HeroUI chips over the title.
    scene
      .expect(
        Locator.attr(
          "class",
          "inline-flex items-center rounded-full bg-zinc-800 px-3 py-1 text-xs font-medium text-zinc-400",
        ),
      )
      .toHaveText("Integration");
    scene
      .expect(
        Locator.attr(
          "class",
          "inline-flex items-center rounded-full bg-primary/10 px-3 py-1 text-xs font-medium text-primary",
        ),
      )
      .toHaveText("Powered by GAIA");

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Automate Airtable + Notion with GAIA",
          level: 1,
        }),
      )
      .toExist();
    scene
      .expect(Locator.attr("class", "text-xl leading-relaxed text-zinc-400"))
      .toHaveText("Keep your databases and docs in step.");
    scene
      .expect(
        Locator.attr(
          "class",
          "text-lg leading-relaxed text-zinc-300 mb-4 last:mb-0",
        ),
      )
      .toHaveCount(2);

    // Use cases: numbered cards.
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "4 things you can automate",
          level: 2,
        }),
      )
      .toHaveAttribute("class", "mb-2 text-3xl font-semibold text-white");
    scene
      .expect(
        Locator.attr(
          "class",
          "flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary/20 text-sm font-semibold text-primary",
        ),
      )
      .toHaveCount(2);
    scene.expect(Locator.text("Sync new rows")).toExist();

    // Steps: the ordered list of three.
    scene.expect(Locator.attr("class", "space-y-6")).toExist();
    scene.expect(Locator.attr("class", "flex gap-5")).toHaveCount(3);
    scene
      .expect(
        Locator.attr(
          "class",
          "flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-primary/20 font-semibold text-primary",
        ),
      )
      .toHaveCount(3);
    scene.expect(Locator.text("Describe the flow")).toExist();
  }),
);

it.effect(
  "automate detail: FAQ, integration, compare and related links render",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(
        AutomateDetailPageNoDeps,
        comboDetailProps,
      );

      // FAQ: first answer open.
      scene
        .expect(HtmlLocator.role("button", { name: "Do I need both tools?" }))
        .toHaveAttribute("aria-expanded", "true");
      scene
        .expect(Locator.attr("id", "automate-detail-faq-region-1"))
        .toHaveAttribute("hidden");

      scene.expect(Locator.attr("href", "/marketplace/airtable")).toExist();
      scene
        .expect(
          HtmlLocator.role("heading", { name: "Compare the tools", level: 2 }),
        )
        .toExist();
      scene.expect(Locator.attr("href", "/compare/airtable")).toExist();
      // Both 2xl section headings: integrations, comparisons and the docs block.
      scene
        .expect(Locator.attr("class", "mb-6 text-2xl font-semibold text-white"))
        .toHaveCount(3);
      // Card titles: two integrations, one comparison, one docs guide.
      scene
        .expect(
          Locator.attr(
            "class",
            "mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary",
          ),
        )
        .toHaveCount(4);

      // The related row: its heading carries Airtable's logo inline.
      scene
        .expect(Locator.attr("class", "text-2xl font-semibold text-white"))
        .toHaveText(/^More automations with Airtable$/);
      scene
        .expect(
          Locator.attr("class", "inline-flex items-center gap-2 align-middle"),
        )
        .toExist();
      scene
        .expect(Locator.attr("src", "/images/icons/airtable.svg"))
        .toHaveCount(2);
      scene
        .expect(
          HtmlLocator.role("link", { name: "All 12 Airtable automations" }),
        )
        .toHaveAttribute("href", "/automate/with/airtable");
      scene
        .expect(
          Locator.attr(
            "class",
            "group flex flex-col gap-2 rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50",
          ),
        )
        .toHaveCount(1);
      scene.expect(Locator.attr("href", "/automate/airtable-slack")).toExist();

      scene.expect(Locator.text("docs.heygaia.io")).toExist();

      // The closing CTA: a `radius="full"` primary Button as an anchor.
      const cta = scene.expect(
        HtmlLocator.role("button", { name: comboDetailProps.more.label }),
      );
      cta.toHaveAttributes({
        href: "/marketplace",
        class: /rounded-full/,
        "data-react-aria-pressable": "true",
      });
    }),
);

it.effect("automate detail: no compare pages and no docs render nothing", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(AutomateDetailPageNoDeps, {
      ...comboDetailProps,
      comparisons: null,
      relatedRows: [],
      docs: { heading: "Guides in the Docs", guides: [] },
    });

    scene
      .expect(
        HtmlLocator.role("heading", { name: "Compare the tools", level: 2 }),
      )
      .toBeAbsent();
    scene
      .expect(
        HtmlLocator.role("heading", { name: "Guides in the Docs", level: 2 }),
      )
      .toBeAbsent();
    scene
      .expect(Locator.attr("class", "text-2xl font-semibold text-white"))
      .toBeAbsent();
    scene.expect(Locator.text("docs.heygaia.io")).toBeAbsent();
  }),
);

it.effect(
  "automate detail: the accordion keeps one open question in the Model",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(
        AutomateDetailPageNoDeps,
        comboDetailProps,
      );

      assert.strictEqual(story.model.openQuestion, "Do I need both tools?");

      story.send(
        AutomateDetailMessage.PressedQuestion({ question: "Is it real time?" }),
      );
      assert.strictEqual(story.model.openQuestion, "Is it real time?");
    }),
);

// ---------------------------------------------------------------------------
// /automate/with/[app]
// ---------------------------------------------------------------------------

const appPageProps = {
  breadcrumbs: [
    { label: "Home", href: "/" },
    { label: "Automate", href: "/automate" },
    { label: "Gmail", href: null },
  ],
  app: { slug: "gmail", name: "Gmail" },
  title: "Gmail Automations",
  subtitle:
    "Every way GAIA connects Gmail with your other tools, and the work it runs between them for you.",
  heading: "All 20 Gmail automations",
  combos: [
    {
      slug: "gmail-notion",
      title: "Gmail + Notion",
      tagline: "File every important email where the team can find it.",
      apps: [
        { slug: "gmail", name: "Gmail" },
        { slug: "notion", name: "Notion" },
      ],
    },
    {
      slug: "gmail-todoist",
      title: "Gmail + Todoist",
      tagline: "Turn a request into a task before you forget it.",
      apps: [
        { slug: "gmail", name: "Gmail" },
        { slug: "todoist", name: "Todoist" },
      ],
    },
  ],
};

it.effect("automate app: the app icon, header and combo grid render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(AutomateAppPageNoDeps, appPageProps);

    scene
      .expect(Locator.attr("class", "mx-auto max-w-5xl px-6 pt-36 pb-24"))
      .toExist();
    scene.expect(Locator.attr("aria-current", "page")).toHaveText("Gmail");

    scene
      .expect(
        HtmlLocator.role("heading", { name: /Gmail Automations/, level: 1 }),
      )
      .toHaveAttribute(
        "class",
        "mb-4 flex flex-col items-start gap-4 font-serif text-4xl font-normal text-white sm:flex-row sm:items-center sm:text-5xl md:text-6xl",
      );
    // `ComboAppIcon size={48}`: Gmail's logo at the 3x raster box in the
    // header, while the two cards' icons sit at 28.
    const headerIcon = scene.expect(Locator.attr("width", "144"));
    headerIcon.toHaveAttributes({
      src: "/images/icons/gmail.webp",
      height: "144",
    });
    headerIcon.toHaveAttribute("style", /width:48px;height:48px/);
    // The two cards' pairs: rasters load at 3x, SVGs at their own box.
    scene.expect(Locator.attr("width", "84")).toHaveCount(3);
    scene
      .expect(Locator.attr("src", "/images/icons/todoist.svg"))
      .toHaveAttribute("width", "28");

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "All 20 Gmail automations",
          level: 2,
        }),
      )
      .toHaveAttribute("class", "text-2xl font-semibold text-white");
    scene
      .expect(
        Locator.attr(
          "class",
          "group flex flex-col gap-2 rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50",
        ),
      )
      .toHaveCount(2);
    scene.expect(Locator.attr("href", "/automate/gmail-notion")).toExist();
    scene.expect(Locator.attr("href", "/automate/gmail-todoist")).toExist();
    // Each card's tilted pair.
    scene
      .expect(Locator.attr("class", "flex shrink-0 items-center -space-x-2"))
      .toHaveCount(2);
  }),
);
