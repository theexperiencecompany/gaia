import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  FAQPageNoDeps,
  type FaqItem,
  FaqMessage,
} from "../src/pages/marketing/FAQPage";
import { PrivacyPageNoDeps } from "../src/pages/marketing/PrivacyPage";
import { TermsPageNoDeps } from "../src/pages/marketing/TermsPage";
import { ThanksPageNoDeps } from "../src/pages/marketing/ThanksPage";

/**
 * The five marketing routes share one contract: a static resting render that
 * matches the React page's DOM, plus the accordion's single-selection toggle
 * on /faq. The legal pages' copy is pinned by landmarks, not every paragraph:
 * a mismatch in the words that changes layout fails the pixel gate.
 */

const faqs: readonly FaqItem[] = [
  {
    question: "Is this just another chatbot like ChatGPT?",
    answer: "No. ChatGPT waits for you to ask.",
  },
  {
    question: "Can GAIA really run my whole day?",
    answer: "Yes, that's the point.",
  },
  {
    question: "Is my personal data safe?",
    answer: "Yes. We never train on your data.",
  },
];

// ---------------------------------------------------------------------------
// /privacy
// ---------------------------------------------------------------------------

it.effect("privacy: the document's landmarks and links survive the port", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PrivacyPageNoDeps, {});
    scene.given({});

    scene
      .expect(
        Locator.attr(
          "class",
          "flex w-full flex-col items-center justify-center",
        ),
      )
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "privacy-policy w-full max-w-(--breakpoint-xl) px-4 pb-6 pt-24 sm:px-6 lg:px-8",
        ),
      )
      .toExist();

    scene
      .expect(HtmlLocator.role("heading", { name: "Privacy Policy", level: 1 }))
      .toHaveText("Privacy Policy");
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "3. Data Sharing and Disclosure",
          level: 2,
        }),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "3.2 Service Providers" }))
      .toHaveAttribute("id", "subprocessors");
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "16. Jurisdiction-Specific Provisions",
          level: 2,
        }),
      )
      .toExist();
    scene.expect(Locator.tag("h2")).toHaveCount(16);

    scene
      .expect(Locator.attr("href", "mailto:support@heygaia.io"))
      .toHaveCount(4);

    const googlePolicy = scene.expect(
      HtmlLocator.role("link", {
        name: "Google API Services User Data Policy",
      }),
    );
    googlePolicy.toHaveAttribute("target", "_blank");
    googlePolicy.toHaveAttribute("rel", "noopener noreferrer");
    // HeroUI's Link base classes matter: text-medium changes the font size.
    googlePolicy.toHaveAttribute(
      "class",
      /relative inline-flex items-center.*text-medium.*text-blue-500 underline/,
    );

    // SiteLink renders a plain anchor: no HeroUI base classes.
    scene
      .expect(HtmlLocator.role("link", { name: "contact page" }))
      .toHaveAttribute("href", "/contact");
    scene.expect(Locator.text("The Experience Company, Inc.")).toExist();
  }),
);

// ---------------------------------------------------------------------------
// /terms
// ---------------------------------------------------------------------------

it.effect("terms: the agreement's headings and contact block render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(TermsPageNoDeps, {});
    scene.given({});

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Terms of Service Agreement",
          level: 1,
        }),
      )
      .toHaveText("Terms of Service Agreement");
    scene.expect(Locator.text("Effective Date: August 14, 2026")).toExist();
    scene.expect(Locator.tag("h2")).toHaveCount(20);
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "18. Governing Law and Dispute Resolution",
        }),
      )
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "18.5 Thirty-Day Right to Opt Out",
        }),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("link", { name: "support@heygaia.io" }))
      .toHaveAttribute("href", "mailto:support@heygaia.io");

    // The LAB's binding arbitration warning is a <strong>, not a heading.
    scene
      .expect(
        Locator.text(
          "SECTION 18 CONTAINS A BINDING ARBITRATION AGREEMENT AND A CLASS ACTION WAIVER",
        ),
      )
      .toExist();
  }),
);

// ---------------------------------------------------------------------------
// /faq
// ---------------------------------------------------------------------------

it.effect("faq: the first question starts expanded and the rest closed", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(FAQPageNoDeps, { faqs });

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Frequently Asked Questions",
          level: 1,
        }),
      )
      .toHaveText("Frequently Asked Questions");
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: faqs[0].question,
          level: 2,
        }),
      )
      .toExist();
    scene.expect(Locator.tag("h2")).toHaveCount(faqs.length);
    scene.expect(Locator.tag("hr")).toHaveCount(faqs.length - 1);

    scene
      .expect(HtmlLocator.role("button", { name: faqs[0].question }))
      .toHaveAttribute("aria-expanded", "true");
    scene
      .expect(HtmlLocator.role("button", { name: faqs[1].question }))
      .toHaveAttribute("aria-expanded", "false");

    // A hidden region is not in the accessibility tree, so locate by id.
    scene
      .expect(Locator.attr("id", "faq-region-0"))
      .toHaveAttribute("hidden", false);
    scene.expect(Locator.attr("id", "faq-region-1")).toHaveAttribute("hidden");
  }),
);

it.effect(
  "faq: a press moves the open answer, and a second press closes it",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(FAQPageNoDeps, { faqs });

      scene
        .click(HtmlLocator.role("button", { name: faqs[1].question }))
        .expect(HtmlLocator.role("button", { name: faqs[1].question }))
        .toHaveAttribute("aria-expanded", "true")
        .expect(HtmlLocator.role("button", { name: faqs[0].question }))
        .toHaveAttribute("aria-expanded", "false")
        .expect(Locator.attr("id", "faq-region-1"))
        .toHaveAttribute("hidden", false);

      scene
        .click(HtmlLocator.role("button", { name: faqs[1].question }))
        .expect(HtmlLocator.role("button", { name: faqs[1].question }))
        .toHaveAttribute("aria-expanded", "false")
        .expect(Locator.attr("id", "faq-region-1"))
        .toHaveAttribute("hidden");
    }),
);

it.effect("faq: the toggle also lands in the Model", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(FAQPageNoDeps, { faqs });
    assert.strictEqual(story.model.openQuestion, faqs[0].question);

    story.send(FaqMessage.PressedQuestion({ question: faqs[2].question }));
    assert.strictEqual(story.model.openQuestion, faqs[2].question);

    story.send(FaqMessage.PressedQuestion({ question: faqs[2].question }));
    assert.strictEqual(story.model.openQuestion, null);
  }),
);

// ---------------------------------------------------------------------------
// /thanks
// ---------------------------------------------------------------------------

const tools = [
  {
    name: "Nx",
    url: "https://nx.dev",
    description: "Smart monorepo build system.",
    category: "Build & Development",
  },
  {
    name: "mise",
    url: "https://mise.jdx.dev",
    description: "Polyglot runtime manager.",
    category: "Build & Development",
  },
  {
    name: "React",
    url: "https://react.dev",
    description: "The library for web UIs.",
    category: "Frontend",
  },
] as const;

const metadata = {
  "https://nx.dev": {
    title: "Nx",
    description: "Smart monorepo build system.",
    favicon: "https://nx.dev/favicon.ico",
    website_name: "Nx",
    website_image: null,
    url: "https://nx.dev",
    extra_field: "ignored",
  },
};

it.effect("thanks: categories, cards and the missing-favicon fallback", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ThanksPageNoDeps, {
      tools: [...tools],
      categories: ["Build & Development", "Frontend", "Empty Category"],
      metadata,
    });

    scene
      .expect(HtmlLocator.role("heading", { name: "Tools We Love", level: 1 }))
      .toHaveText("Tools We Love");
    scene.expect(Locator.attr("src", "/images/logos/logo.webp")).toHaveCount(2);
    scene
      .expect(Locator.attr("alt", "GAIA Logo"))
      .toHaveAttribute("width", "80");
    scene
      .expect(Locator.attr("alt", "GAIA Logo"))
      .toHaveAttribute("style", /height:\s*78\.328125px/);
    scene.expect(Locator.text("Build & Development")).toExist();
    // Categories with no tools render nothing, as the React filter does.
    scene.expect(Locator.text("Empty Category")).toBeAbsent();

    const nx = scene.expect(Locator.attr("href", "https://nx.dev"));
    nx.toHaveAttribute("href", "https://nx.dev");
    nx.toHaveAttribute("target", "_blank");
    nx.toHaveAttribute("rel", "noopener noreferrer");
    nx.toHaveAttribute(
      "class",
      "group flex items-center gap-3 rounded-2xl bg-zinc-900 px-4 py-3 transition-colors duration-200 hover:border-primary/50 hover:bg-zinc-800/50",
    );

    scene
      .expect(Locator.attr("alt", "Nx favicon"))
      .toHaveAttribute("src", "https://nx.dev/favicon.ico");
    // mise has no metadata entry, so ToolCard draws the GlobalIcon.
    scene
      .expect(
        Locator.inside(
          Locator.attr("href", "https://mise.jdx.dev"),
          Locator.attr("class", "h-5 w-5 text-zinc-500"),
        ),
      )
      .toExist();
  }),
);
