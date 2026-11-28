import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect, Schema } from "effect";
import {
  BestAssistantHubMessage,
  BestAssistantHubPageNoDeps,
  type BestAssistantHubProps,
  BestAssistantHubProps as BestAssistantHubPropsSchema,
} from "../src/pages/marketing/BestAssistantHubPage";
import {
  type GuideData,
  GuideDataSchema,
  GuideLandingPageNoDeps,
  GuideMessage,
} from "../src/pages/marketing/GuideLandingPage";

/**
 * The long-tail marketing routes come in two shared templates: the guide
 * (`GuideLanding`) and the buyer's guide (`BestAssistantHub`). Both are
 * server-loaded, so both branches render from props. These tests pin the
 * resting DOM the pixel gate compares — breadcrumb, header, body blocks and
 * cross-links — plus the one live control each page owns (its FAQ accordion).
 */

// ---------------------------------------------------------------------------
// Guide landing
// ---------------------------------------------------------------------------

const guideProps = (overrides: Partial<GuideData> = {}): GuideData => ({
  breadcrumbName: "AI Assistant Like Jarvis",
  heading: "An AI assistant like Jarvis, minus the movie magic",
  answer: "The closest thing to Jarvis you can use today is an assistant.",
  sections: [
    {
      heading: "What made Jarvis feel real",
      paragraphs: [
        "It noticed things without being asked.",
        "GAIA is built around that list.",
      ],
      bullets: ["Take a screenshot", "Read the clipboard"],
    },
    {
      heading: "It works across your tools",
      paragraphs: ["Connect Gmail or Outlook and GAIA works inside them."],
    },
  ],
  steps: {
    heading: "How to set up GAIA",
    items: [{ name: "Create your account", text: "Sign up at heygaia.io." }],
  },
  limits: {
    heading: "Where GAIA is not Jarvis",
    items: ["It does not control smart-home devices."],
  },
  faqs: [
    {
      question: "What is the closest real AI assistant?",
      answer: "One that acts.",
    },
    { question: "Can I talk to GAIA like Jarvis?", answer: "Yes, voice mode." },
  ],
  related: [
    {
      href: "/ai-assistant-that-uses-your-computer",
      label: "An AI assistant that uses your computer",
      description: "Exactly which desktop actions GAIA can take.",
    },
  ],
  ...overrides,
});

it.effect("guide landing: the resting page keeps every block", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(GuideLandingPageNoDeps, guideProps());

    scene
      .expect(Locator.attr("class", "mx-auto max-w-4xl px-6 pt-36 pb-24"))
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { level: 1 }))
      .toHaveText("An AI assistant like Jarvis, minus the movie magic");

    // Breadcrumb: Home links back, the guide is the current crumb.
    scene
      .expect(HtmlLocator.role("link", { name: "Home" }))
      .toHaveAttribute("href", "/");
    scene
      .expect(Locator.attr("aria-current", "page"))
      .toHaveText("AI Assistant Like Jarvis");

    // The answer sits in the tinted box above the first section.
    scene
      .expect(Locator.attr("class", "rounded-3xl bg-zinc-800 p-8"))
      .toHaveText(
        "The closest thing to Jarvis you can use today is an assistant.",
      );

    // Section body, paragraphs and the bullet list.
    scene
      .expect(
        HtmlLocator.role("heading", {
          level: 2,
          name: "What made Jarvis feel real",
        }),
      )
      .toExist();
    scene
      .expect(Locator.text("It noticed things without being asked."))
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "mt-6 list-disc space-y-2 pl-6 text-lg leading-relaxed text-zinc-300",
        ),
      )
      .toExist();
    scene.expect(Locator.text("Read the clipboard")).toExist();

    // Numbered steps, the limits panel and the FAQ heading.
    scene.expect(Locator.text("1. Create your account")).toExist();
    scene.expect(Locator.text("Sign up at heygaia.io.")).toExist();
    scene
      .expect(Locator.attr("class", "mb-16 rounded-3xl bg-zinc-800 p-8"))
      .toExist();
    scene.expect(Locator.text("Where GAIA is not Jarvis")).toExist();
    scene.expect(Locator.text("Common questions")).toExist();

    // The first answer is open; the second is mounted but hidden.
    scene.expect(Locator.text("One that acts.")).toExist();
    scene.expect(Locator.attr("hidden", "true")).toHaveCount(1);

    // Keep reading: the related card links to the sibling guide.
    scene.expect(Locator.text("Keep reading")).toExist();
    scene
      .expect(
        HtmlLocator.role("link", {
          name: /An AI assistant that uses your computer/,
        }),
      )
      .toHaveAttribute("href", "/ai-assistant-that-uses-your-computer");
  }),
);

it.effect("guide landing: the FAQ opens one answer at a time", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(GuideLandingPageNoDeps, guideProps());
    assert.strictEqual(
      story.model.openFaq,
      "What is the closest real AI assistant?",
    );

    story.send(
      GuideMessage.PressedFaq({ question: "Can I talk to GAIA like Jarvis?" }),
    );
    assert.strictEqual(story.model.openFaq, "Can I talk to GAIA like Jarvis?");

    story.send(
      GuideMessage.PressedFaq({ question: "Can I talk to GAIA like Jarvis?" }),
    );
    assert.strictEqual(story.model.openFaq, null);
  }),
);

it.effect("guide landing: a guide without steps or limits omits both", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      GuideLandingPageNoDeps,
      guideProps({ steps: undefined, limits: undefined, sections: [] }),
    );

    scene.expect(Locator.text("How to set up GAIA")).toBeAbsent();
    scene.expect(Locator.text("Where GAIA is not Jarvis")).toBeAbsent();
    scene.expect(Locator.text("Keep reading")).toExist();
  }),
);

// ---------------------------------------------------------------------------
// Best-of buyer's guides
// ---------------------------------------------------------------------------

const bestHubProps = (
  overrides: Partial<BestAssistantHubProps> = {},
): BestAssistantHubProps => ({
  breadcrumbName: "Best AI Assistant",
  heading: "Best AI Assistant: Our Top 3 for 2026",
  subheading:
    "Ranked by how much real work each assistant takes off your plate.",
  intro: [
    { runs: [{ text: "We built GAIA because chatbots wait." }] },
    {
      runs: [
        { text: "Read the " },
        {
          href: "/ai-assistant-with-memory",
          label: "memory guide",
          className:
            "text-zinc-200 underline underline-offset-2 hover:text-white",
        },
        { text: " for the rest." },
      ],
    },
  ],
  tableTitle: "The top 3 at a glance",
  tableAriaLabel: "Top 3 AI assistants ranked",
  tableRows: [
    {
      rank: "1",
      assistant: "GAIA (our pick)",
      bestFor: "Proactive daily work",
      take: "Acts before you ask.",
    },
    {
      rank: "2",
      assistant: "ChatGPT",
      bestFor: "On-demand answers",
      take: "The most recognized chatbot.",
    },
    {
      rank: "3",
      assistant: "Claude",
      bestFor: "Reasoning",
      take: "Excels at long-form writing.",
    },
  ],
  pickBody: "GAIA is a proactive personal AI assistant.",
  pickLinks: [
    { href: "/compare/chatgpt", label: "See GAIA vs ChatGPT head-to-head" },
    {
      href: "/alternative-to/chatgpt",
      label: "Best ChatGPT alternative guide",
    },
  ],
  useCaseSections: [
    {
      heading: "Best AI assistant for personal use",
      paragraphs: [
        {
          runs: [
            { text: "Text it on " },
            {
              href: "/ai-assistant-whatsapp-telegram-imessage",
              label: "WhatsApp, Telegram or iMessage",
              className:
                "text-zinc-200 underline underline-offset-2 hover:text-white",
            },
            { text: "." },
          ],
        },
      ],
    },
  ],
  runnersUp: [
    {
      slug: "chatgpt",
      name: "ChatGPT",
      tagline: "A chat window, or an assistant that acts?",
      description: "ChatGPT waits for a prompt.",
      verdict: "Excellent for answers, not for running your day.",
      compareHref: "/compare/chatgpt",
      alternativeHref: "/alternative-to/chatgpt",
    },
    {
      slug: "claude",
      name: "Claude",
      tagline: "Careful reader.",
      description: "Claude reads long documents.",
      verdict: "A writing partner.",
      compareHref: "/compare/claude",
    },
  ],
  faqs: [
    { question: "What is the best AI assistant?", answer: "It depends." },
    { question: "Is GAIA open source?", answer: "Source-available." },
  ],
  comparisonsTitle: "Compare GAIA with each assistant",
  comparisonOrder: ["AI Assistants", "Email"],
  comparisons: [
    {
      slug: "chatgpt",
      name: "ChatGPT",
      tagline: "Reactive chatbot",
      category: "AI Assistants",
    },
    { slug: "claude", name: "Claude", category: "AI Assistants" },
    { slug: "superhuman", name: "Superhuman", category: "Email" },
    { slug: "unknown", name: "Unknown", category: "Other" },
  ],
  alternativesTitle: "Alternative guides for each assistant",
  alternativeOrder: ["AI Assistants"],
  alternatives: [
    { slug: "chatgpt", name: "ChatGPT", category: "AI Assistants" },
  ],
  siblings: [
    {
      path: "/best-ai-calendar-assistant",
      title: "Best AI Calendar Assistant",
      description: "Scheduling busywork removed.",
    },
  ],
  ...overrides,
});

it.effect("best hub: the resting page keeps every section", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      BestAssistantHubPageNoDeps,
      bestHubProps(),
    );

    scene
      .expect(Locator.attr("class", "mx-auto max-w-4xl px-6 pt-36 pb-24"))
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { level: 1 }))
      .toHaveText("Best AI Assistant: Our Top 3 for 2026");
    scene
      .expect(
        Locator.text(
          "Ranked by how much real work each assistant takes off your plate.",
        ),
      )
      .toExist();

    // Breadcrumb and the intro's inline links.
    scene
      .expect(HtmlLocator.role("link", { name: "Home" }))
      .toHaveAttribute("href", "/");
    scene
      .expect(Locator.attr("aria-current", "page"))
      .toHaveText("Best AI Assistant");
    scene
      .expect(HtmlLocator.role("link", { name: "memory guide" }))
      .toHaveAttribute("href", "/ai-assistant-with-memory");

    // The comparison table: four columns, every row.
    scene
      .expect(Locator.attr("aria-label", "Top 3 AI assistants ranked"))
      .toExist();
    scene
      .expect(HtmlLocator.role("columnheader", { name: "Assistant" }))
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "group/th px-3 h-10 align-middle whitespace-nowrap first:rounded-s-lg last:rounded-e-lg data-[sortable=true]:cursor-pointer data-[hover=true]:text-foreground-400 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-start bg-zinc-800 text-sm font-medium text-primary",
        ),
      )
      .toExist();
    scene.expect(Locator.text("GAIA (our pick)")).toExist();
    scene.expect(Locator.text("Excels at long-form writing.")).toExist();

    // Our pick, with its two canonical links.
    scene.expect(Locator.text("Our pick: GAIA")).toExist();
    scene
      .expect(
        HtmlLocator.role("link", { name: "See GAIA vs ChatGPT head-to-head" }),
      )
      .toHaveAttribute("href", "/compare/chatgpt");

    // Use-case section and the anchor list of runners-up.
    scene
      .expect(
        HtmlLocator.role("heading", {
          level: 2,
          name: "Best AI assistant for personal use",
        }),
      )
      .toExist();
    scene
      .expect(
        HtmlLocator.role("link", { name: "WhatsApp, Telegram or iMessage" }),
      )
      .toHaveAttribute("href", "/ai-assistant-whatsapp-telegram-imessage");
    scene.expect(Locator.text("The 2 runners-up, in order")).toExist();
    scene
      .expect(HtmlLocator.role("link", { name: "ChatGPT" }))
      .toHaveAttribute("href", "#pick-chatgpt");

    // Runner-up cards keep their rank, byline and links.
    scene.expect(Locator.attr("id", "pick-chatgpt")).toExist();
    scene.expect(Locator.text("#2 of 3")).toExist();
    scene.expect(Locator.text("ChatGPT waits for a prompt.")).toExist();
    scene
      .expect(
        HtmlLocator.role("link", { name: "GAIA vs ChatGPT: full comparison" }),
      )
      .toHaveAttribute("href", "/compare/chatgpt");
    scene.expect(Locator.text("Best ChatGPT alternative guide")).toExist();
    // A pick with no alternative guide keeps only its comparison link.
    scene.expect(Locator.attr("id", "pick-claude")).toExist();
    scene.expect(Locator.text("Best Claude alternative guide")).toBeAbsent();

    // FAQ, the grouped guide links and the sibling rankings.
    scene.expect(Locator.text("Common questions")).toExist();
    scene.expect(Locator.text("It depends.")).toExist();
    scene.expect(Locator.text("Compare GAIA with each assistant")).toExist();
    scene
      .expect(
        HtmlLocator.role("link", { name: "GAIA vs ChatGPT: Reactive chatbot" }),
      )
      .toHaveAttribute("href", "/compare/chatgpt");
    scene
      .expect(Locator.text("Alternative guides for each assistant"))
      .toExist();
    scene
      .expect(HtmlLocator.role("link", { name: "ChatGPT alternatives guide" }))
      .toHaveAttribute("href", "/alternative-to/chatgpt");
    scene.expect(Locator.text("More buyer's guides")).toExist();
    scene
      .expect(HtmlLocator.role("link", { name: "Best AI Calendar Assistant" }))
      .toHaveAttribute("href", "/best-ai-calendar-assistant");
    scene.expect(Locator.text(": Scheduling busywork removed.")).toExist();
  }),
);

it.effect("best hub: the FAQ opens one answer at a time", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      BestAssistantHubPageNoDeps,
      bestHubProps(),
    );

    scene.click(HtmlLocator.role("button", { name: /Is GAIA open source\?/ }));
    scene.expect(Locator.text("Source-available.")).toExist();
    scene.expect(Locator.attr("hidden", "true")).toHaveCount(1);
  }),
);

it.effect("best hub: the accordion toggles closed and back", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(BestAssistantHubPageNoDeps, bestHubProps());

    story.send(
      BestAssistantHubMessage.PressedFaq({
        question: "What is the best AI assistant?",
      }),
    );
    assert.strictEqual(story.model.openFaq, null);

    story.send(
      BestAssistantHubMessage.PressedFaq({
        question: "What is the best AI assistant?",
      }),
    );
    assert.strictEqual(story.model.openFaq, "What is the best AI assistant?");
  }),
);

// ---------------------------------------------------------------------------
// Mount contract
// ---------------------------------------------------------------------------

/**
 * `BrowserHost.mount` decodes the props against the page's Schema before it
 * renders, so the objects the routes build have to decode exactly as written.
 */
it.effect(
  "long-tail pages: the route-built props decode against the schemas",
  () =>
    Effect.sync(() => {
      const guide = Schema.decodeUnknownSync(GuideDataSchema)(guideProps());
      assert.strictEqual(guide.faqs.length, 2);

      const withoutOptional = Schema.decodeUnknownSync(GuideDataSchema)(
        guideProps({ steps: undefined, limits: undefined }),
      );
      assert.strictEqual(withoutOptional.steps, undefined);

      const hub = Schema.decodeUnknownSync(BestAssistantHubPropsSchema)(
        bestHubProps(),
      );
      assert.strictEqual(hub.runnersUp[1]?.alternativeHref, undefined);
      assert.strictEqual(hub.comparisons[0]?.category, "AI Assistants");
    }),
);
