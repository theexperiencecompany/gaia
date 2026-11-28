import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  ChiefOfStaffMessage,
  ChiefOfStaffPageNoDeps,
} from "../src/pages/marketing/ChiefOfStaffPage";
import {
  InboxZeroMessage,
  InboxZeroPageNoDeps,
} from "../src/pages/marketing/InboxZeroPage";
import {
  OpenSourceMessage,
  OpenSourcePageNoDeps,
} from "../src/pages/marketing/OpenSourcePage";

/**
 * The three bespoke long-tail landings (`/ai-chief-of-staff`,
 * `/inbox-zero-ai`, `/open-source-ai-assistant`) are static: their copy is a
 * module constant and they read no server data. These tests pin the resting
 * DOM the pixel gate compares — the hero or first section, a card, the CTA and
 * the FAQ — plus the accordion state each page owns.
 */

// ---------------------------------------------------------------------------
// /ai-chief-of-staff
// ---------------------------------------------------------------------------

it.effect("chief of staff: the resting page keeps the hero and sections", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ChiefOfStaffPageNoDeps, {});

    // Hero: chip, the two-line title, the copy and the black CTA.
    scene
      .expect(
        Locator.attr(
          "class",
          "relative flex min-h-screen flex-col items-center justify-center overflow-hidden px-6 pb-16 pt-24 text-center",
        ),
      )
      .toExist();
    scene
      .expect(Locator.text("For founders, executives & senior ICs"))
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { level: 1 }))
      .toHaveText("Your AI Chief of StaffRuns your day before you ask.");
    scene
      .expect(Locator.attr("src", "/images/wallpapers/bands_gradient_1.webp"))
      .toExist();
    scene
      .expect(Locator.attr("src", "/images/wallpapers/bands_gradient_1.png"))
      .toExist();

    // CTA links to /signup at the flat black style.
    const cta = scene.expect(
      HtmlLocator.role("link", { name: "See it in action" }),
    );
    cta.toHaveAttribute("href", "/signup");
    scene
      .expect(
        Locator.inside(Locator.attr("href", "/signup"), Locator.tag("button")),
      )
      .toHaveAttribute("class", /before:hidden/);

    // Section header: label, headline, copy and the integration strip.
    scene.expect(Locator.text("Chief of Staff")).toExist();
    scene
      .expect(
        HtmlLocator.role("heading", {
          level: 2,
          name: "How GAIA fills the chief of staff role.",
        }),
      )
      .toExist();
    scene.expect(Locator.attr("alt", "gmail Icon")).toExist();
    scene.expect(Locator.text("HubSpot")).toExist();

    // Capability cards, the who-its-for list and the day timeline.
    scene.expect(Locator.text("Reads your inbox at 7am")).toExist();
    scene.expect(Locator.text("Founders and early-stage CEOs")).toExist();
    scene.expect(Locator.text("7:00 AM")).toExist();
    scene.expect(Locator.text("Morning Briefing")).toExist();

    // FAQ: first answer open, the rest mounted and hidden.
    scene.expect(Locator.text("Frequently asked questions")).toExist();
    scene.expect(Locator.attr("hidden", "true")).toHaveCount(8);

    // Persona SEO: stats, pain points and related roles.
    scene.expect(Locator.text("70%")).toExist();
    scene.expect(Locator.text("operational work handled")).toExist();
    scene
      .expect(Locator.text("Challenges Founders & Executives Face Every Day"))
      .toExist();
    scene
      .expect(HtmlLocator.role("link", { name: /GAIA for Founders/ }))
      .toHaveAttribute("href", "/for/startup-founders");
  }),
);

it.effect("chief of staff: the two accordions keep separate state", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(ChiefOfStaffPageNoDeps, {});

    assert.strictEqual(
      story.model.openFaq,
      "Can GAIA really replace a human chief of staff?",
    );

    story.send(
      ChiefOfStaffMessage.PressedPersonaFaq({
        question: "How long does setup take?",
      }),
    );
    assert.strictEqual(story.model.openPersonaFaq, "How long does setup take?");
    assert.strictEqual(
      story.model.openFaq,
      "Can GAIA really replace a human chief of staff?",
    );
  }),
);

// ---------------------------------------------------------------------------
// /inbox-zero-ai
// ---------------------------------------------------------------------------

it.effect("inbox zero: the resting page keeps every section", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(InboxZeroPageNoDeps, {});

    scene.expect(Locator.text("Works with Gmail & Google Workspace")).toExist();
    scene
      .expect(HtmlLocator.role("heading", { level: 1 }))
      .toHaveText("Reach Inbox Zero with AI");

    // The problem list, the four numbered things and the before/after pair.
    scene.expect(Locator.text("The Problem")).toExist();
    scene
      .expect(
        Locator.text(
          "The average knowledge worker checks email 77 times per day and spends 2.5 hours in their inbox.",
        ),
      )
      .toExist();
    scene.expect(Locator.text("01")).toExist();
    scene.expect(Locator.text("Triages by urgency")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "rounded-2xl border border-red-900/30 bg-red-950/20 p-6 text-left",
        ),
      )
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "rounded-2xl border border-emerald-900/30 bg-emerald-950/20 p-6 text-left",
        ),
      )
      .toExist();
    scene.expect(Locator.text("847 unread emails, 12 tabs open")).toExist();

    // Setup steps, the integrations card and its pending Outlook chip.
    scene.expect(Locator.text("Connect your Gmail account")).toExist();
    scene
      .expect(Locator.text("Works with Gmail and everything around it."))
      .toExist();
    scene.expect(Locator.text("Gmail (personal)")).toExist();
    scene.expect(Locator.text("Outlook (coming soon)")).toExist();

    // FAQ and persona stats.
    scene
      .expect(Locator.text("Common questions about GAIA's AI email triage."))
      .toExist();
    scene.expect(Locator.text("2.5h")).toExist();
    scene
      .expect(HtmlLocator.role("link", { name: /AI Chief of Staff/ }))
      .toHaveAttribute("href", "/ai-chief-of-staff");
  }),
);

it.effect("inbox zero: the FAQ opens one answer at a time", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(InboxZeroPageNoDeps, {});

    scene.click(
      Locator.inside(
        Locator.attr("class", "mx-auto w-full max-w-3xl px-6 py-20 sm:py-28"),
        HtmlLocator.role("button", {
          name: /Does this work with Google Workspace\?/,
        }),
      ),
    );
    scene
      .expect(
        Locator.text(
          "Yes. GAIA connects to Gmail via the official Google OAuth integration",
        ),
      )
      .toExist();
    scene.expect(Locator.attr("hidden", "true")).toHaveCount(6);

    const story = yield* Story.make(InboxZeroPageNoDeps, {});
    story.send(
      InboxZeroMessage.PressedFaq({
        question: "Does GAIA read my emails?",
      }),
    );
    assert.strictEqual(story.model.openFaq, null);
  }),
);

// ---------------------------------------------------------------------------
// /open-source-ai-assistant
// ---------------------------------------------------------------------------

it.effect("open source: the resting page keeps every section", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(OpenSourcePageNoDeps, {});

    // Differentiators: the section header and its two-column card grid.
    scene
      .expect(
        HtmlLocator.role("heading", {
          level: 2,
          name: "A self-hosted AI assistant that does real work",
        }),
      )
      .toExist();
    scene.expect(Locator.text("Source-Available")).toExist();
    scene.expect(Locator.text("Self-Hostable via Docker")).toExist();
    scene.expect(Locator.attr("alt", "github Icon")).toExist();

    // Capabilities: the check-list glyphs.
    scene.expect(Locator.text("What GAIA actually does for you")).toExist();
    scene
      .expect(
        Locator.text(
          "Triages your inbox: labels emails by urgency, drafts replies, archives noise",
        ),
      )
      .toExist();

    // Why self-host, the fine print and the comparison table.
    scene
      .expect(
        Locator.text("Why public source code matters for an AI assistant"),
      )
      .toExist();
    scene.expect(Locator.text("No Vendor Lock-In")).toExist();
    scene
      .expect(Locator.text("What self-hosting GAIA actually means"))
      .toExist();
    scene
      .expect(
        Locator.attr("aria-label", "Self-hosted GAIA vs hosted AI assistants"),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("columnheader", { name: "Notion AI" }))
      .toExist();
    scene.expect(Locator.text("Databases on your server")).toExist();

    // Self-host steps and the three CTA buttons.
    scene.expect(Locator.text("Install the GAIA CLI")).toExist();
    scene
      .expect(HtmlLocator.role("link", { name: "Install guide" }))
      .toHaveAttribute("href", "/cli");
    const github = scene.expect(
      HtmlLocator.role("link", { name: /View on GitHub/ }),
    );
    github.toHaveAttribute(
      "href",
      "https://github.com/theexperiencecompany/gaia",
    );
    github.toHaveAttribute("target", "_blank");
    scene
      .expect(HtmlLocator.role("link", { name: /Read the docs/ }))
      .toHaveAttribute("href", "https://docs.heygaia.io");

    // FAQ and persona.
    scene
      .expect(Locator.text("Common questions about self-hosting GAIA."))
      .toExist();
    scene.expect(Locator.text("Public")).toExist();
    scene
      .expect(HtmlLocator.role("link", { name: /GAIA vs Competitors/ }))
      .toHaveAttribute("href", "/compare");
  }),
);

it.effect("open source: the FAQ opens one answer at a time", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(OpenSourcePageNoDeps, {});

    scene.click(
      Locator.inside(
        Locator.attr("class", "mx-auto w-full max-w-3xl px-6 py-20 sm:py-28"),
        HtmlLocator.role("button", { name: /Can I audit GAIA's code\?/ }),
      ),
    );
    scene
      .expect(
        Locator.text(
          "Yes. The full source is on GitHub at github.com/theexperiencecompany/gaia.",
        ),
      )
      .toExist();
    scene.expect(Locator.attr("hidden", "true")).toHaveCount(14);

    const story = yield* Story.make(OpenSourcePageNoDeps, {});
    story.send(
      OpenSourceMessage.PressedPersonaFaq({
        question: "Is GAIA an open source AI assistant?",
      }),
    );
    assert.strictEqual(story.model.openPersonaFaq, null);
  }),
);
