import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  AlternativesPageNoDeps,
  type AlternativesPageProps,
} from "../src/pages/marketing/AlternativesPage";
import {
  ComparePageNoDeps,
  type ComparePageProps,
} from "../src/pages/marketing/ComparePage";
import {
  PersonasPageNoDeps,
  type PersonasPageProps,
} from "../src/pages/marketing/PersonasPage";
import {
  type UseCaseCard,
  UseCasesMessage,
  UseCasesPageNoDeps,
  type UseCasesPageProps,
} from "../src/pages/marketing/UseCasesPage";

/**
 * The four content hubs are static lists: the route resolves translations,
 * category grouping and pagination, and the Effect page renders the same DOM
 * the React page does. These tests pin the resting cards, the hub's links and
 * the one interactive control the use-cases section adds (its category
 * chips).
 */

// ---------------------------------------------------------------------------
// /compare
// ---------------------------------------------------------------------------

const compareProps: ComparePageProps = {
  heading: "GAIA vs the tools you already use",
  subtitle: "Side-by-side comparisons, and where GAIA fits.",
  page: 1,
  totalPages: 2,
  groups: [
    {
      category: "AI Assistants",
      comparisons: [
        {
          slug: "chatgpt",
          name: "ChatGPT",
          title: "GAIA vs ChatGPT",
          tagline: "A chat window, or an assistant that acts?",
          description:
            "ChatGPT waits for a prompt; GAIA runs the day's work in the background.",
          domain: "chatgpt.com",
        },
        {
          slug: "claude",
          name: "Claude",
          title: "GAIA vs Claude",
          tagline: "Long documents, or a long to-do list?",
          description:
            "Claude is a careful reader; GAIA is the one who files the follow-ups.",
          domain: "claude.ai",
        },
      ],
    },
    {
      category: "Automation",
      comparisons: [
        {
          slug: "zapier",
          name: "Zapier",
          title: "GAIA vs Zapier",
          tagline: "Build the zap, or describe the outcome?",
          description:
            "Zapier wires two apps together; GAIA decides which tools the job needs.",
          domain: "zapier.com",
        },
      ],
    },
  ],
};

it.effect("compare: groups, cards and pagination render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ComparePageNoDeps, compareProps);

    scene
      .expect(Locator.attr("class", "mx-auto max-w-5xl px-6 pt-36 pb-24"))
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: compareProps.heading,
          level: 1,
        }),
      )
      .toExist();
    scene.expect(Locator.text(compareProps.subtitle)).toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "AI Assistants", level: 2 }))
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "Automation", level: 2 }))
      .toExist();

    scene.expect(Locator.attr("href", "/compare/chatgpt")).toExist();
    scene.expect(Locator.attr("href", "/compare/zapier")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "group flex flex-col gap-3 rounded-3xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50",
        ),
      )
      .toHaveCount(3);
    scene
      .expect(
        HtmlLocator.role("heading", { name: "GAIA vs ChatGPT", level: 3 }),
      )
      .toExist();
    scene
      .expect(Locator.text("A chat window, or an assistant that acts?"))
      .toExist();

    // The GAIA tile uses the macOS logo; the competitor uses its favicon.
    scene
      .expect(Locator.attr("src", "/images/logos/macos.webp"))
      .toHaveCount(3);
    scene
      .expect(
        Locator.attr(
          "src",
          "https://www.google.com/s2/favicons?domain=chatgpt.com&sz=128",
        ),
      )
      .toExist();

    scene.expect(Locator.tag("nav")).toHaveCount(1);
    scene.expect(Locator.attr("href", "/compare/page/2")).toExist();
    scene.expect(Locator.attr("aria-current", "page")).toHaveText("1");
  }),
);

it.effect("compare: page two links back and marks itself current", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ComparePageNoDeps, {
      ...compareProps,
      page: 2,
    });

    scene.expect(Locator.attr("href", "/compare")).toExist();
    scene.expect(Locator.attr("aria-current", "page")).toHaveText("2");
    scene.expect(Locator.attr("rel", "prev")).toExist();
  }),
);

// ---------------------------------------------------------------------------
// /alternative-to
// ---------------------------------------------------------------------------

const alternativesProps: AlternativesPageProps = {
  heading: "Looking for an alternative?",
  subtitle: "Every tool GAIA replaces, and what changes when it does.",
  fitLabel: "GAIA fit",
  sections: [
    {
      label: "AI assistants",
      alternatives: [
        {
          slug: "chatgpt",
          name: "ChatGPT",
          tagline: "The assistant everyone started with.",
          domain: "chatgpt.com",
          fitScore: 3,
        },
      ],
    },
    {
      label: "Task managers",
      alternatives: [
        {
          slug: "todoist",
          name: "Todoist",
          tagline: "A list that waits for you.",
          domain: "todoist.com",
          fitScore: 5,
        },
      ],
    },
  ],
  cta: {
    title: "Don't see your tool?",
    description: "Tell us what you use and we will compare it.",
    linkLabel: "View comparisons",
  },
};

it.effect("alternatives: sections, fit pips and the compare CTA render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      AlternativesPageNoDeps,
      alternativesProps,
    );

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: alternativesProps.heading,
          level: 1,
        }),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "AI assistants", level: 2 }))
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "Task managers", level: 2 }))
      .toExist();
    scene.expect(Locator.attr("href", "/alternative-to/chatgpt")).toExist();
    scene.expect(Locator.attr("href", "/alternative-to/todoist")).toExist();
    scene.expect(Locator.text("A list that waits for you.")).toExist();

    scene
      .expect(Locator.attr("aria-label", `${alternativesProps.fitLabel}: 3/5`))
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "inline-block h-2 w-2 rounded-full bg-emerald-400",
        ),
      )
      .toHaveCount(8);
    scene.expect(Locator.text("3/5")).toExist();
    scene.expect(Locator.text("5/5")).toExist();

    const cta = scene.expect(
      HtmlLocator.role("link", { name: "View comparisons" }),
    );
    cta.toHaveAttribute("href", "/compare");
    cta.toHaveAttribute(
      "class",
      "inline-flex items-center gap-2 rounded-full bg-primary px-6 py-3 text-sm font-medium text-black transition-opacity hover:opacity-90",
    );
    scene.expect(Locator.text("Don't see your tool?")).toExist();
  }),
);

// ---------------------------------------------------------------------------
// /for
// ---------------------------------------------------------------------------

const personasProps: PersonasPageProps = {
  heading: "Built for the way you work",
  subtitle: "Pick the role closest to yours.",
  labels: {
    featuredExperiences: "Featured experiences",
    allRoles: "All roles",
    seeFullExperience: "See the full experience",
    readMore: "Read more",
  },
  hero: {
    slug: "startup-founders",
    role: "Startup founders",
    metaDescription: "Run the company while GAIA runs the admin.",
  },
  featured: [
    {
      slug: "software-developers",
      role: "Software developers",
      metaDescription: "Ship code, not status updates.",
    },
    {
      slug: "sales-professionals",
      role: "Sales professionals",
      metaDescription: "Every follow-up, sent on time.",
    },
  ],
  others: [
    {
      slug: "designers",
      role: "Designers",
      metaDescription: "Protect the deep-work blocks.",
    },
  ],
};

it.effect("personas: hero, featured and other role cards render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PersonasPageNoDeps, personasProps);

    scene
      .expect(
        HtmlLocator.role("heading", { name: personasProps.heading, level: 1 }),
      )
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", { name: "Startup founders", level: 2 }),
      )
      .toExist();
    scene
      .expect(Locator.text(personasProps.labels.featuredExperiences))
      .toExist();
    scene.expect(Locator.text(personasProps.labels.allRoles)).toExist();
    scene.expect(Locator.attr("href", "/for/startup-founders")).toExist();
    scene.expect(Locator.attr("href", "/for/software-developers")).toExist();
    scene.expect(Locator.attr("href", "/for/designers")).toExist();
    scene
      .expect(Locator.text(personasProps.labels.seeFullExperience))
      .toHaveCount(3);
    scene.expect(Locator.text(personasProps.labels.readMore)).toExist();
    // One arrow glyph per card, at the card's own size.
    scene.expect(Locator.attr("width", "17")).toHaveCount(3);
    scene.expect(Locator.attr("width", "14")).toHaveCount(1);
  }),
);

// ---------------------------------------------------------------------------
// /use-cases
// ---------------------------------------------------------------------------

const card = (
  overrides: Partial<UseCaseCard> & Pick<UseCaseCard, "id" | "title">,
): UseCaseCard => ({
  description: "A workflow description.",
  actionType: "workflow",
  icon: null,
  iconColor: null,
  slug: overrides.id,
  steps: [{ category: "gmail" }],
  categories: [],
  totalExecutions: 0,
  creator: null,
  ...overrides,
});

const useCasesProps: UseCasesPageProps = {
  heading: "See what's Possible",
  paragraph:
    "These are the workflows GAIA runs for people every day. Filter by category to find a pattern close to your own work.",
  categories: ["all", "featured", "workflows", "planning"],
  cards: [
    card({
      id: "inbox-triage",
      title: "Triage my inbox",
      categories: ["featured", "planning"],
      totalExecutions: 1200,
    }),
    card({
      id: "weekly-plan",
      title: "Plan my week",
      categories: ["planning"],
    }),
    card({
      id: "meeting-prep",
      title: "Prepare for meetings",
      categories: ["featured"],
      actionType: "prompt",
    }),
  ],
  community: {
    heading: "Published by The Community",
    subtitle: "Discover what others are building with GAIA",
    empty: "No community workflows available yet",
    cards: [
      card({
        id: "community-one",
        title: "Summarise a newsletter",
        creator: {
          id: "user-1",
          name: "Ada",
          avatar: "https://example.com/ada.png",
        },
      }),
    ],
  },
  cta: {
    title: "Publish Your Own Workflow",
    description:
      "Build and share your automation ideas with the GAIA community",
    linkLabel: "Learn How",
    href: "https://docs.heygaia.io/guides/marketplace",
    imageSrc: "/images/wallpapers/blueprint.webp",
    imageWidth: 1920,
    imageHeight: 1080,
  },
};

it.effect(
  "use-cases: featured cards and the community list are the rest state",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(UseCasesPageNoDeps, useCasesProps);

      scene
        .expect(
          Locator.attr(
            "class",
            "relative z-1 container mx-auto pb-8 px-4 sm:px-6",
          ),
        )
        .toExist();
      scene
        .expect(
          HtmlLocator.role("heading", {
            name: "See what's Possible",
            level: 1,
          }),
        )
        .toExist();

      // Chips: the four keys, featured selected.
      scene.expect(Locator.text("All", { exact: true })).toExist();
      scene.expect(Locator.text("Featured", { exact: true })).toExist();
      scene.expect(Locator.text("Your Workflows", { exact: true })).toExist();
      scene.expect(Locator.text("planning", { exact: true })).toExist();
      scene
        .expect(
          Locator.attr(
            "class",
            "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-primary text-primary-foreground cursor-pointer capitalize font-light! backdrop-blur-2xl!",
          ),
        )
        .toHaveCount(1);

      // Chip's hasStartContent variant tightens the content to pl-1 on the two
      // icon chips; the text-only chips keep px-2.
      scene
        .expect(
          Locator.attr("class", "flex-1 text-inherit font-normal px-2 pl-1"),
        )
        .toHaveCount(2);
      scene
        .expect(Locator.attr("class", "flex-1 text-inherit font-normal px-2"))
        .toHaveCount(2);

      // Only featured explore cards render at rest (2 of 3).
      scene.expect(Locator.text("Triage my inbox")).toExist();
      scene.expect(Locator.text("Prepare for meetings")).toExist();
      scene.expect(Locator.text("Plan my week")).toBeAbsent();
      scene.expect(Locator.attr("href", "/use-cases/inbox-triage")).toExist();
      scene.expect(Locator.text("1.2k runs")).toExist();
      scene
        .expect(
          Locator.attr(
            "class",
            "group relative z-1 flex h-full min-h-fit w-full flex-col gap-2 rounded-3xl outline-1 bg-zinc-800/40 outline-zinc-800/50 backdrop-blur-lg p-4 transition-all select-none cursor-pointer hover:bg-zinc-700/50",
          ),
        )
        .toHaveCount(3);

      // A prompt card advertises Insert Prompt; a workflow card advertises Create.
      scene
        .expect(HtmlLocator.role("button", { name: "Insert Prompt" }))
        .toExist();
      scene.expect(HtmlLocator.role("button", { name: "Create" })).toExist();

      // Community section: the creator byline and the publish CTA.
      scene
        .expect(
          HtmlLocator.role("heading", {
            name: "Published by The Community",
            level: 2,
          }),
        )
        .toExist();
      scene.expect(Locator.text("Summarise a newsletter")).toExist();
      scene.expect(Locator.attr("alt", "Ada")).toExist();
      scene.expect(Locator.attr("href", "/use-cases/community-one")).toExist();
      scene.expect(Locator.text("Publish Your Own Workflow")).toExist();
      scene
        .expect(Locator.attr("href", useCasesProps.cta.href))
        .toHaveAttribute("target", "_blank");
      scene
        .expect(Locator.text("Learn How"))
        .toHaveAttribute(
          "class",
          /mt-5 hover:bg-\[color:var\(--hover-bg\)\] before:border-\[color:var\(--border\)\]/,
        );
      scene.expect(Locator.attr("alt", "Blueprint image")).toHaveCount(1);
    }),
);

it.effect("use-cases: All shows every card, Planning narrows to its own", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(UseCasesPageNoDeps, useCasesProps);

    scene.click(Locator.text("All", { exact: true }));
    scene.expect(Locator.text("Plan my week")).toExist();
    scene.expect(Locator.attr("href", "/use-cases/weekly-plan")).toExist();

    scene.click(Locator.text("planning", { exact: true }));
    scene.expect(Locator.text("Triage my inbox")).toExist();
    scene.expect(Locator.text("Plan my week")).toExist();
    scene.expect(Locator.text("Prepare for meetings")).toBeAbsent();
  }),
);

it.effect(
  "use-cases: the Your Workflows chip renders the signed-out empty state",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(UseCasesPageNoDeps, useCasesProps);

      scene.click(Locator.text("Your Workflows", { exact: true }));
      scene.expect(Locator.text("No workflows found")).toExist();
      scene
        .expect(Locator.text("Create your first workflow to get started"))
        .toExist();
      scene.expect(Locator.attr("href", "/workflows")).toExist();
      scene.expect(Locator.text("Triage my inbox")).toBeAbsent();
    }),
);

it.effect("use-cases: chip presses land in the Model", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(UseCasesPageNoDeps, useCasesProps);
    assert.strictEqual(story.model.category, "featured");

    story.send(UseCasesMessage.SelectedCategory({ category: "planning" }));
    assert.strictEqual(story.model.category, "planning");

    // A repeated category returns to featured, as the React handler does.
    story.send(UseCasesMessage.SelectedCategory({ category: "planning" }));
    assert.strictEqual(story.model.category, "featured");
  }),
);
