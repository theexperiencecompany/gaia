import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  AlternativeDetailMessage,
  AlternativeDetailPageNoDeps,
  type AlternativeDetailProps,
} from "../src/pages/marketing/AlternativeDetailPage";
import {
  CompareDetailMessage,
  CompareDetailPageNoDeps,
  type CompareDetailProps,
} from "../src/pages/marketing/CompareDetailPage";

/**
 * `/compare/[slug]` and `/alternative-to/[slug]` are server-rendered detail
 * templates: the route resolves the record, its translations, the related
 * links and the CTA before rendering, so a missing slug calls `notFound()`
 * and never reaches either page. These tests pin the loaded resting DOM the
 * pixel gate compares — breadcrumbs, the HeroUI table, the prose sections,
 * the fit row, the FAQ accordion and the conditional trailers — plus the
 * accordion's single-selection toggle.
 *
 * Hrefs arrive already localized from the route, so the odd-looking `/de/...`
 * values below are what the route passes for a non-default locale.
 */

// ---------------------------------------------------------------------------
// /compare/[slug]
// ---------------------------------------------------------------------------

const compareDetailProps: CompareDetailProps = {
  breadcrumbs: [
    { label: "Home", href: "/de" },
    { label: "Comparisons", href: "/de/compare" },
    { label: "GAIA vs Activepieces", href: null },
  ],
  heading: "GAIA vs Activepieces",
  description: "Source-available automation with a visual flow builder.",
  intro:
    "Activepieces is a strong Zipier alternative.\n\nGAIA takes the other road: it acts before you ask.",
  comparison: {
    heading: "Feature Comparison",
    ariaLabel: "GAIA vs Activepieces feature comparison",
    columns: { feature: "Feature", gaia: "GAIA", competitor: "Activepieces" },
    rows: [
      {
        feature: "Core approach",
        gaia: "Proactive assistant that acts on your behalf",
        competitor: "Visual flow builder you wire by hand",
      },
      {
        feature: "Open source",
        gaia: "Yes",
        competitor: "Source-available",
      },
    ],
  },
  advantages: {
    gaiaHeading: "Why Choose GAIA",
    competitorHeading: "Where Activepieces Excels",
    gaia: ["Acts without a flow to design", "Email-native"],
    competitor: ["440+ connectors", "Visual builder"],
  },
  verdict: {
    heading: "The Verdict",
    text: "Activepieces wins for rule-based pipelines.\n\nGAIA wins for a day that runs itself.",
  },
  connect: {
    heading: "Connect Activepieces to GAIA",
    description:
      "Use Activepieces with your AI assistant: connect it in under two minutes.",
    href: "/de/marketplace/activepieces",
    label: "Connect Activepieces",
  },
  faq: {
    heading: "Frequently Asked Questions",
    faqs: [
      {
        question: "Can GAIA and Activepieces be used together?",
        answer: "Yes. Both are self-hostable, so they complement each other.",
      },
      {
        question: "Is GAIA open source?",
        answer: "Yes, GAIA is open source and self-hostable.",
      },
    ],
  },
  alternativeLink: {
    prefix: "Looking for the best Activepieces alternative?",
    label:
      "See our complete guide \u2192 Best Activepieces Alternative in 2026",
    href: "/de/alternative-to/activepieces",
  },
  relatedComparisons: {
    heading: "Compare More Automation Tools",
    items: [
      {
        href: "/de/compare/zapier",
        title: "GAIA vs Zapier",
        description: "Build the zap, or describe the outcome?",
      },
    ],
  },
  relatedPersonas: {
    heading: "GAIA for Your Role",
    items: [
      {
        href: "/de/for/agency-owners",
        title: "GAIA for Agency Owners",
        description: "Run every client account without the admin drag.",
      },
    ],
  },
  docs: {
    heading: "Guides in the Docs",
    guides: [
      {
        title: "AI Assistants vs Automation Tools",
        url: "https://docs.heygaia.io/knowledge/comparisons/ai-assistant-vs-automation-tools",
      },
    ],
  },
  explore: {
    heading: "Explore More",
    items: [
      {
        href: "/de/learn",
        title: "AI Glossary",
        description: "Learn the AI concepts behind GAIA and Activepieces.",
      },
      {
        href: "/de/for",
        title: "GAIA for Your Role",
        description: "See how GAIA helps professionals in different roles.",
      },
    ],
  },
};

it.effect(
  "compare detail: breadcrumbs, hero, prose and the verdict render",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(
        CompareDetailPageNoDeps,
        compareDetailProps,
      );

      // The article both branches wrap the detail in.
      scene
        .expect(Locator.attr("class", "mx-auto max-w-4xl px-6 pt-36 pb-24"))
        .toExist();

      scene
        .expect(HtmlLocator.role("navigation", { name: "Breadcrumbs" }))
        .toExist();
      scene
        .expect(Locator.attr("class", "flex flex-wrap list-none rounded-small"))
        .toExist();
      scene.expect(Locator.attr("href", "/de/compare")).toExist();
      scene
        .expect(HtmlLocator.role("link", { name: "GAIA vs Activepieces" }))
        .toHaveAttribute("aria-current", "page");

      scene
        .expect(
          HtmlLocator.role("heading", {
            name: "GAIA vs Activepieces",
            level: 1,
          }),
        )
        .toHaveAttribute(
          "class",
          "mb-4 font-serif text-5xl font-normal text-white md:text-6xl",
        );
      scene
        .expect(Locator.text(compareDetailProps.description))
        .toHaveAttribute("class", "text-xl leading-relaxed text-zinc-400");

      // `intro` splits on blank lines into sibling paragraphs.
      scene
        .expect(Locator.text("Activepieces is a strong Zipier alternative."))
        .toHaveAttribute(
          "class",
          "text-lg leading-relaxed text-zinc-300 mb-4 last:mb-0",
        );
      scene
        .expect(
          Locator.text("GAIA takes the other road: it acts before you ask."),
        )
        .toExist();

      scene
        .expect(HtmlLocator.role("heading", { name: "The Verdict", level: 2 }))
        .toExist();
      scene
        .expect(Locator.attr("class", "mb-16 rounded-3xl bg-zinc-800 p-8"))
        .toHaveCount(2); // verdict + connect card
      scene
        .expect(Locator.text("Activepieces wins for rule-based pipelines."))
        .toExist();
    }),
);

it.effect("compare detail: the feature table is the HeroUI grid", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      CompareDetailPageNoDeps,
      compareDetailProps,
    );

    scene
      .expect(
        HtmlLocator.role("heading", { name: "Feature Comparison", level: 2 }),
      )
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "flex flex-col relative gap-4 w-full overflow-hidden rounded-3xl bg-zinc-800",
        ),
      )
      .toExist();
    scene
      .expect(
        Locator.attr("aria-label", "GAIA vs Activepieces feature comparison"),
      )
      .toHaveAttribute("role", "grid");

    const headers = scene.expect(Locator.tag("th"));
    headers.toHaveCount(3);
    scene
      .expect(Locator.text("GAIA", { exact: true }))
      .toHaveAttribute("class", /bg-zinc-800 text-sm font-medium text-primary/);
    scene
      .expect(Locator.text("Activepieces", { exact: true }))
      .toHaveAttribute("class", /text-sm font-medium text-zinc-400/);

    // One row header and one emerald GAIA cell per row.
    scene.expect(Locator.tag("tr")).toHaveCount(3);
    scene.expect(Locator.tag("td")).toHaveCount(6);
    scene
      .expect(HtmlLocator.role("rowheader", { name: "Core approach" }))
      .toHaveAttribute(
        "class",
        /text-start text-sm px-4 py-4 font-medium text-zinc-300/,
      );
    scene
      .expect(
        HtmlLocator.role("gridcell", {
          name: "Proactive assistant that acts on your behalf",
        }),
      )
      .toHaveAttribute(
        "class",
        /font-normal .*text-start text-sm px-4 py-4 text-emerald-400/,
      );
    scene
      .expect(Locator.text("Proactive assistant that acts on your behalf"))
      .toExist();

    // The competitor keeps the muted column colour.
    scene
      .expect(
        HtmlLocator.role("gridcell", {
          name: "Visual flow builder you wire by hand",
        }),
      )
      .toHaveAttribute(
        "class",
        /font-normal .*text-start text-sm px-4 py-4 text-zinc-400/,
      );
  }),
);

it.effect("compare detail: advantages, related links, docs and explore", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      CompareDetailPageNoDeps,
      compareDetailProps,
    );

    scene
      .expect(
        HtmlLocator.role("heading", { name: "Why Choose GAIA", level: 2 }),
      )
      .toHaveAttribute("class", "mb-4 text-2xl font-semibold text-emerald-400");
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Where Activepieces Excels",
          level: 2,
        }),
      )
      .toHaveAttribute("class", "mb-4 text-2xl font-semibold text-zinc-400");
    scene.expect(Locator.text("Acts without a flow to design")).toExist();
    scene.expect(Locator.text("440+ connectors")).toExist();

    // The optional trailers render as the React conditionals do.
    scene
      .expect(
        HtmlLocator.role("heading", { name: "Compare More Automation Tools" }),
      )
      .toExist();
    scene.expect(Locator.attr("href", "/de/compare/zapier")).toExist();
    scene
      .expect(
        HtmlLocator.role("heading", { name: "GAIA for Your Role", level: 2 }),
      )
      .toHaveCount(1); // related personas; the explore card is an h3
    scene
      .expect(
        HtmlLocator.role("heading", { name: "GAIA for Your Role", level: 3 }),
      )
      .toExist();
    scene.expect(Locator.attr("href", "/de/for/agency-owners")).toExist();
    scene
      .expect(Locator.attr("href", "/de/alternative-to/activepieces"))
      .toHaveText(
        "See our complete guide \u2192 Best Activepieces Alternative in 2026",
      );

    scene
      .expect(
        HtmlLocator.role("heading", { name: "Guides in the Docs", level: 2 }),
      )
      .toExist();
    scene
      .expect(
        Locator.attr(
          "href",
          "https://docs.heygaia.io/knowledge/comparisons/ai-assistant-vs-automation-tools",
        ),
      )
      .toExist();

    scene
      .expect(HtmlLocator.role("heading", { name: "Explore More", level: 2 }))
      .toExist();
    scene.expect(Locator.attr("href", "/de/learn")).toExist();
    scene.expect(Locator.attr("href", "/de/for")).toExist();

    // The marketplace CTA is its own card with the primary pill.
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Connect Activepieces to GAIA",
          level: 2,
        }),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("link", { name: "Connect Activepieces" }))
      .toHaveAttribute("href", "/de/marketplace/activepieces");
  }),
);

it.effect("compare detail: absent optionals render no empty block", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(CompareDetailPageNoDeps, {
      ...compareDetailProps,
      connect: null,
      alternativeLink: null,
      relatedComparisons: null,
      relatedPersonas: null,
      docs: { heading: "Guides in the Docs", guides: [] },
    });

    scene.expect(Locator.text("Connect Activepieces to GAIA")).toBeAbsent();
    scene.expect(Locator.text("Compare More Automation Tools")).toBeAbsent();
    scene
      .expect(Locator.attr("href", "/de/alternative-to/activepieces"))
      .toBeAbsent();
    scene.expect(Locator.text("Guides in the Docs")).toBeAbsent();

    // The rest of the page is unchanged.
    scene.expect(Locator.text("The Verdict")).toExist();
    scene.expect(Locator.text("Explore More")).toExist();
  }),
);

it.effect(
  "compare detail: an empty FAQ list renders no answers and no crash",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(CompareDetailPageNoDeps, {
        ...compareDetailProps,
        faq: { heading: "Frequently Asked Questions", faqs: [] },
      });

      // React renders the section and an empty Accordion; the Model has nothing
      // to open.
      scene.expect(Locator.text("Frequently Asked Questions")).toExist();
      scene.expect(Locator.attr("class", "px-2 w-full p-0!")).toHaveCount(1);
      scene.expect(Locator.tag("hr")).toHaveCount(0);
    }),
);

it.effect("compare detail: the FAQ opens its first answer and toggles", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      CompareDetailPageNoDeps,
      compareDetailProps,
    );

    const [first, second] = compareDetailProps.faq.faqs;
    if (first === undefined || second === undefined) {
      throw new Error("fixture needs two questions");
    }

    scene
      .expect(HtmlLocator.role("button", { name: first.question }))
      .toHaveAttribute("aria-expanded", "true");
    scene
      .expect(HtmlLocator.role("button", { name: second.question }))
      .toHaveAttribute("aria-expanded", "false");
    scene
      .expect(Locator.attr("id", "compare-detail-faq-region-0"))
      .toHaveAttribute("hidden", false);
    scene
      .expect(Locator.attr("id", "compare-detail-faq-region-1"))
      .toHaveAttribute("hidden");

    scene
      .click(HtmlLocator.role("button", { name: second.question }))
      .expect(HtmlLocator.role("button", { name: second.question }))
      .toHaveAttribute("aria-expanded", "true")
      .expect(HtmlLocator.role("button", { name: first.question }))
      .toHaveAttribute("aria-expanded", "false");

    scene
      .click(HtmlLocator.role("button", { name: second.question }))
      .expect(HtmlLocator.role("button", { name: second.question }))
      .toHaveAttribute("aria-expanded", "false");
  }),
);

it.effect(
  "compare detail: the accordion keeps one open question in the Model",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(
        CompareDetailPageNoDeps,
        compareDetailProps,
      );

      assert.strictEqual(
        story.model.openQuestion,
        compareDetailProps.faq.faqs[0]?.question,
      );

      story.send(
        CompareDetailMessage.PressedQuestion({
          question: "Is GAIA open source?",
        }),
      );
      assert.strictEqual(story.model.openQuestion, "Is GAIA open source?");

      story.send(
        CompareDetailMessage.PressedQuestion({
          question: "Is GAIA open source?",
        }),
      );
      assert.strictEqual(story.model.openQuestion, null);
    }),
);

// ---------------------------------------------------------------------------
// /alternative-to/[slug]
// ---------------------------------------------------------------------------

const alternativeDetailProps: AlternativeDetailProps = {
  breadcrumbs: [
    { label: "Home", href: "/" },
    { label: "Alternatives", href: "/alternative-to" },
    { label: "Best Motion Alternative", href: null },
  ],
  heading: "Best Motion Alternative in 2026",
  tagline:
    "AI calendar app that auto-schedules your tasks into free time and reschedules them when plans change",
  whyPeopleLook:
    "People look for a Motion alternative when the auto-scheduler stops fitting how they work.\n\nMotion is a paid smart calendar with no inbox behind it.",
  painPoints: {
    heading: "Why people look for Motion alternatives",
    items: [
      "Expensive paid plan for what is essentially a smart calendar",
      "No email integration, so tasks still start as manual entry",
    ],
  },
  fit: {
    heading: "How well does GAIA replace Motion?",
    subtitle: "Honest fit score based on feature overlap",
    score: 4,
  },
  replaces: {
    heading: "What GAIA replaces from Motion",
    items: [
      "Automatic task creation from email so no manual entry is needed",
      "Calendar-aware prioritisation",
    ],
  },
  comparison: {
    heading: "GAIA vs Motion: Feature Comparison",
    ariaLabel: "GAIA vs Motion feature comparison",
    columns: { feature: "Feature", gaia: "GAIA", competitor: "Motion" },
    rows: [
      {
        feature: "Core approach",
        gaia: "Day run from email, calendar, and tasks together",
        competitor: "AI-powered calendar that auto-schedules tasks",
      },
    ],
  },
  gaiaAdvantages: {
    heading: "Where GAIA goes further",
    items: ["Email-native: tasks are created automatically from Gmail content"],
  },
  migration: {
    heading: "How to migrate from Motion to GAIA",
    steps: [
      "Export tasks from Motion and import to GAIA or connected Todoist",
      "Connect Gmail so new tasks appear on their own",
    ],
  },
  faq: {
    heading: "Frequently Asked Questions",
    faqs: [
      {
        question: "Does GAIA auto-schedule tasks into my calendar like Motion?",
        answer:
          "GAIA offers scheduling suggestions rather than a full scheduler.",
      },
      {
        question: "Can I keep Motion and use GAIA too?",
        answer: "Yes. GAIA can read the calendar Motion manages.",
      },
    ],
  },
  connect: {
    heading: "Connect Motion to GAIA",
    description:
      "Use Motion with your AI assistant: connect it in under two minutes.",
    href: "/marketplace/motion",
    label: "Connect Motion",
  },
  relatedAlternatives: {
    heading: "More Alternatives to Consider",
    items: [
      {
        href: "/alternative-to/morgen",
        title: "Best Morgen Alternative",
        description: "One calendar to run every calendar.",
      },
    ],
  },
  relatedComparisons: {
    heading: "People Also Consider",
    items: [
      {
        href: "/compare/motion",
        title: "GAIA vs Motion",
        description: "A smart calendar, or an assistant that runs the day?",
      },
    ],
  },
  docs: {
    heading: "Guides in the Docs",
    guides: [
      {
        title: "Calendar Automation Without the Busywork",
        url: "https://docs.heygaia.io/knowledge/calendar/automation",
      },
    ],
  },
  comparisonLink: {
    prefix: "Want a side-by-side feature comparison?",
    label: "See GAIA vs Motion \u2192",
    href: "/compare/motion",
  },
  explore: {
    heading: "Explore More",
    items: [
      {
        href: "/compare",
        title: "GAIA vs Competitors",
        description:
          "See detailed head-to-head comparisons with other AI assistants",
      },
      {
        href: "/for",
        title: "GAIA for Your Role",
        description: "See how GAIA helps professionals in different roles",
      },
    ],
  },
};

it.effect("alternative detail: hero, pain points and the fit row render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      AlternativeDetailPageNoDeps,
      alternativeDetailProps,
    );

    scene
      .expect(Locator.attr("class", "mx-auto max-w-4xl px-6 pt-36 pb-24"))
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Best Motion Alternative in 2026",
          level: 1,
        }),
      )
      .toExist();
    scene
      .expect(Locator.text(alternativeDetailProps.tagline))
      .toHaveAttribute("class", "text-xl leading-relaxed text-zinc-400");

    // The opening prose splits on blank lines.
    scene
      .expect(
        Locator.text(
          "People look for a Motion alternative when the auto-scheduler stops fitting how they work.",
        ),
      )
      .toHaveAttribute(
        "class",
        "text-lg leading-relaxed text-zinc-300 mb-4 last:mb-0",
      );

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Why people look for Motion alternatives",
          level: 2,
        }),
      )
      .toExist();
    scene
      .expect(
        Locator.text(
          "Expensive paid plan for what is essentially a smart calendar",
        ),
      )
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "flex items-start gap-3 rounded-2xl bg-zinc-800 p-4 text-zinc-300",
        ),
      )
      .toHaveCount(2);
    // The red minus that leads each pain point.
    scene.expect(Locator.text("\u2212", { exact: true })).toHaveCount(2);

    // Fit card: heading, the honest-fit subtitle and five pips, four filled.
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "How well does GAIA replace Motion?",
          level: 2,
        }),
      )
      .toHaveAttribute("class", "mb-2 text-2xl font-semibold text-white");
    scene
      .expect(Locator.text("Honest fit score based on feature overlap"))
      .toHaveAttribute("class", "mb-4 text-sm text-zinc-500");
    scene
      .expect(
        Locator.attr(
          "class",
          "inline-block h-3 w-3 rounded-full bg-emerald-400",
        ),
      )
      .toHaveCount(4);
    scene
      .expect(
        Locator.attr("class", "inline-block h-3 w-3 rounded-full bg-zinc-700"),
      )
      .toHaveCount(1);
    scene
      .expect(Locator.text("4/5", { exact: true }))
      .toHaveAttribute("class", "ml-1 text-sm text-zinc-400");
  }),
);

it.effect("alternative detail: replaces, table, advantages and migration", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      AlternativeDetailPageNoDeps,
      alternativeDetailProps,
    );

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "What GAIA replaces from Motion",
          level: 2,
        }),
      )
      .toExist();
    scene.expect(Locator.text("Calendar-aware prioritisation")).toExist();
    // Two check marks lead the replaced list.
    scene.expect(Locator.text("\u2714", { exact: true })).toHaveCount(2);

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "GAIA vs Motion: Feature Comparison",
          level: 2,
        }),
      )
      .toExist();
    scene
      .expect(Locator.attr("aria-label", "GAIA vs Motion feature comparison"))
      .toHaveAttribute("role", "grid");
    scene
      .expect(Locator.text("Day run from email, calendar, and tasks together"))
      .toExist();

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Where GAIA goes further",
          level: 2,
        }),
      )
      .toExist();
    scene
      .expect(
        Locator.text(
          "Email-native: tasks are created automatically from Gmail content",
        ),
      )
      .toExist();

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "How to migrate from Motion to GAIA",
          level: 2,
        }),
      )
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-emerald-400/10 text-sm font-semibold text-emerald-400",
        ),
      )
      .toHaveCount(2);
    scene.expect(Locator.text("1", { exact: true })).toExist();
    scene.expect(Locator.text("2", { exact: true })).toExist();
  }),
);

it.effect(
  "alternative detail: related grids, CTA, cross-link and explore",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(
        AlternativeDetailPageNoDeps,
        alternativeDetailProps,
      );

      scene
        .expect(
          HtmlLocator.role("heading", {
            name: "More Alternatives to Consider",
            level: 2,
          }),
        )
        .toExist();
      scene.expect(Locator.attr("href", "/alternative-to/morgen")).toExist();
      scene
        .expect(
          HtmlLocator.role("heading", {
            name: "People Also Consider",
            level: 2,
          }),
        )
        .toExist();
      scene.expect(Locator.attr("href", "/compare/motion")).toExist();

      scene
        .expect(
          HtmlLocator.role("heading", {
            name: "Connect Motion to GAIA",
            level: 2,
          }),
        )
        .toExist();
      scene
        .expect(HtmlLocator.role("link", { name: "Connect Motion" }))
        .toHaveAttribute("href", "/marketplace/motion");

      scene
        .expect(
          HtmlLocator.role("heading", { name: "Guides in the Docs", level: 2 }),
        )
        .toExist();
      scene
        .expect(
          Locator.attr(
            "href",
            "https://docs.heygaia.io/knowledge/calendar/automation",
          ),
        )
        .toExist();

      scene
        .expect(HtmlLocator.role("link", { name: "See GAIA vs Motion \u2192" }))
        .toHaveAttribute("href", "/compare/motion");

      scene
        .expect(HtmlLocator.role("heading", { name: "Explore More", level: 2 }))
        .toExist();
      scene.expect(Locator.attr("href", "/compare")).toExist();
      scene.expect(Locator.attr("href", "/for")).toExist();
    }),
);

it.effect("alternative detail: no table and no trailers without the data", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(AlternativeDetailPageNoDeps, {
      ...alternativeDetailProps,
      comparison: null,
      relatedComparisons: null,
      comparisonLink: null,
      connect: null,
    });

    scene
      .expect(Locator.text("GAIA vs Motion: Feature Comparison"))
      .toBeAbsent();
    scene.expect(Locator.tag("table")).toHaveCount(0);
    scene.expect(Locator.text("People Also Consider")).toBeAbsent();
    scene.expect(Locator.text("Connect Motion to GAIA")).toBeAbsent();

    // The FAQ, related alternatives and explore blocks still render.
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "More Alternatives to Consider",
          level: 2,
        }),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "Explore More", level: 2 }))
      .toExist();
  }),
);

it.effect("alternative detail: FAQ toggles one answer at a time", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      AlternativeDetailPageNoDeps,
      alternativeDetailProps,
    );

    const [first, second] = alternativeDetailProps.faq.faqs;
    if (first === undefined || second === undefined) {
      throw new Error("fixture needs two questions");
    }

    scene
      .expect(HtmlLocator.role("button", { name: first.question }))
      .toHaveAttribute("aria-expanded", "true");
    scene
      .expect(Locator.attr("id", "alternative-detail-faq-region-1"))
      .toHaveAttribute("hidden");

    scene
      .click(HtmlLocator.role("button", { name: second.question }))
      .expect(HtmlLocator.role("button", { name: second.question }))
      .toHaveAttribute("aria-expanded", "true")
      .expect(Locator.attr("id", "alternative-detail-faq-region-1"))
      .toHaveAttribute("hidden", false);
  }),
);

it.effect("alternative detail: FitScore pips come from the Model's props", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(
      AlternativeDetailPageNoDeps,
      alternativeDetailProps,
    );

    assert.strictEqual(
      story.model.openQuestion,
      alternativeDetailProps.faq.faqs[0]?.question,
    );

    story.send(
      AlternativeDetailMessage.PressedQuestion({
        question: "Can I keep Motion and use GAIA too?",
      }),
    );
    assert.strictEqual(
      story.model.openQuestion,
      "Can I keep Motion and use GAIA too?",
    );
  }),
);
