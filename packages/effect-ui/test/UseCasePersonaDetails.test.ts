import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  PersonaDetailMessage,
  PersonaDetailPageNoDeps,
  type PersonaDetailProps,
} from "../src/pages/marketing/PersonaDetailPage";
import {
  CopyShareLink,
  UseCaseDetailMessage,
  UseCaseDetailPageNoDeps,
  type UseCaseDetailProps,
} from "../src/pages/marketing/UseCaseDetailPage";
import { ApiError } from "../src/services/Api";

/**
 * The two content detail templates. The use-case page is the loaded explore
 * card plus the one fetch it owns ("You might also like"); the persona page is
 * a static article whose only state is the FAQ accordion. Both routes resolve
 * their record server-side and call `notFound()` before rendering, so a
 * missing slug never reaches either page.
 */

// ---------------------------------------------------------------------------
// /use-cases/[slug]
// ---------------------------------------------------------------------------

const useCaseProps: UseCaseDetailProps = {
  title: "Morning Briefing",
  description: "Wake up to your day and your priorities, all in one message.",
  prompt:
    "Every morning at 7:30am, gather today's calendar events and anything important from memory, then send me a short briefing.",
  icon: "Sun01Icon",
  iconColor: "#f68001",
  slug: "morning-briefing",
  shareUrl: "https://heygaia.io/use-cases/morning-briefing",
  breadcrumbs: [
    { label: "Home", href: "/" },
    { label: "Use Cases", href: "/use-cases" },
    { label: "Home admin", href: null },
  ],
  creator: { name: "GAIA Team", avatar: "/brand/gaia_logo.svg" },
  tools: [{ category: "googlecalendar" }, { category: "gaia" }],
  sourceIntegration: null,
  runCount: "1.2k",
  trigger: null,
  steps: [
    {
      id: "step-0",
      title: "Gather today's events and urgent items",
      description:
        "Collect today's calendar events and anything time-sensitive.",
      category: "googlecalendar",
    },
    {
      id: "step-1",
      title: "Compile the briefing",
      description: "Write the short morning briefing from the gathered items.",
      category: "gaia",
    },
  ],
  categories: ["Home admin", "featured"],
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

const relatedWorkflow = {
  id: "wf_weekly_plan",
  title: "Plan my week",
  description: "Every Sunday, plan the week ahead.",
  slug: "weekly-plan",
  icon: null,
  icon_color: null,
  steps: [{ category: "gmail" }],
  categories: ["Home admin"],
  total_executions: 300,
  creator: {
    id: "user-1",
    name: "Ada",
    avatar: "https://example.com/ada.png",
  },
};

it.effect(
  "use-case: the hero, meta chips, prompt, steps and related cards render",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(
        UseCaseDetailPageNoDeps,
        useCaseProps,
      );
      scene.given(
        { copied: false },
        { related: { workflows: [relatedWorkflow] } },
      );

      scene
        .expect(
          Locator.attr(
            "class",
            "flex min-h-screen w-full justify-center overflow-y-auto pt-34 pb-20 relative z-[1]",
          ),
        )
        .toExist();
      scene
        .expect(
          HtmlLocator.role("heading", {
            name: "Morning Briefing",
            level: 1,
          }),
        )
        .toExist();
      scene.expect(Locator.text(useCaseProps.description ?? "")).toExist();

      // Breadcrumbs: the trail's links live on the anchors.
      scene.expect(Locator.attr("aria-label", "Breadcrumbs")).toExist();
      scene.expect(Locator.attr("href", "/use-cases")).toExist();
      scene.expect(Locator.text("Home admin")).toExist();

      // Meta row: the creator, the tool count, and the run count.
      scene.expect(Locator.text("Created by")).toExist();
      scene.expect(Locator.text("GAIA Team")).toExist();
      scene.expect(Locator.text("2 Tools")).toExist();
      scene.expect(Locator.text("Total runs")).toExist();
      scene.expect(Locator.text("1.2k")).toExist();

      // Prompt and steps.
      scene.expect(Locator.text("Prompt")).toExist();
      scene.expect(Locator.text(useCaseProps.prompt ?? "")).toExist();
      scene.expect(Locator.text("Steps")).toExist();
      scene
        .expect(Locator.text("Gather today's events and urgent items"))
        .toExist();
      scene.expect(Locator.text("Compile the briefing")).toExist();
      // A step names its tool the way getToolDisplayName does.
      scene.expect(Locator.text("Google Calendar")).toExist();
      scene.expect(Locator.text("GAIA", { exact: true })).toExist();
      // The step chip is the HeroUI flat/radius-md chip with its call-site classes.
      scene
        .expect(
          Locator.attr(
            "class",
            "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-7 rounded-medium bg-default/40 text-default-700 py-5! pl-2 space-x-1 truncate text-sm",
          ),
        )
        .toHaveCount(useCaseProps.steps.length);

      // Related cards: the byline, the run count and the use-case link.
      scene.expect(Locator.text("You might also like")).toExist();
      scene.expect(Locator.text("Plan my week")).toExist();
      scene.expect(Locator.text("Ada")).toExist();
      scene.expect(Locator.text("300 runs")).toExist();
      scene.expect(Locator.attr("href", "/use-cases/weekly-plan")).toExist();

      // The publish CTA is the shared blueprint card.
      scene.expect(Locator.text("Publish Your Own Workflow")).toExist();
      scene.expect(Locator.attr("alt", "Blueprint image")).toHaveCount(1);
    }),
);

it.effect("use-case: a non-manual trigger adds its chip", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(UseCaseDetailPageNoDeps, {
      ...useCaseProps,
      trigger: {
        type: "email",
        triggerName: "gmail_new_message",
        cronExpression: null,
      },
    });
    scene.given({ copied: false }, { related: { workflows: [] } });

    scene.expect(Locator.text("Trigger")).toExist();
    scene.expect(Locator.text("on new emails")).toExist();
  }),
);

it.effect(
  "use-case: the current record is dropped from its own related list",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(
        UseCaseDetailPageNoDeps,
        useCaseProps,
      );
      scene.given(
        { copied: false },
        {
          related: {
            workflows: [
              {
                ...relatedWorkflow,
                id: "morning-briefing",
                slug: "morning-briefing",
              },
              relatedWorkflow,
            ],
          },
        },
      );

      scene
        .expect(Locator.attr("href", "/use-cases/morning-briefing"))
        .toBeAbsent();
      scene.expect(Locator.attr("href", "/use-cases/weekly-plan")).toExist();
    }),
);

it.effect("use-case: a failed related fetch leaves the rest of the page", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(UseCaseDetailPageNoDeps, useCaseProps);
    scene.given(
      { copied: false },
      { related: { workflows: [relatedWorkflow] } },
    );
    scene.loadFailed("related", new ApiError({ status: 500, message: "boom" }));

    scene.expect(Locator.text("You might also like")).toBeAbsent();
    scene.expect(Locator.text("Morning Briefing")).toExist();
    scene.expect(Locator.text("Publish Your Own Workflow")).toExist();
  }),
);

it.effect("use-case: an empty explore list renders no related section", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(UseCaseDetailPageNoDeps, useCaseProps);
    scene.given({ copied: false }, { related: { workflows: [] } });

    scene.expect(Locator.text("You might also like")).toBeAbsent();
    scene.expect(Locator.text("Morning Briefing")).toExist();
  }),
);

it.effect("use-case: Share runs the copy command and shows Copied link", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(UseCaseDetailPageNoDeps, useCaseProps);
    scene.given({ copied: false }, { related: { workflows: [] } });

    scene.click(HtmlLocator.role("button", { name: "Share" }));
    scene.expectExact(CopyShareLink.make({ url: useCaseProps.shareUrl }));
    scene.resolve(CopyShareLink, UseCaseDetailMessage.CopiedShareLink());

    scene.expect(Locator.text("Copied link")).toExist();
    scene.expect(Locator.text("Share", { exact: true })).toBeAbsent();
  }),
);

it.effect("use-case: a copied flag lands in the Model", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(UseCaseDetailPageNoDeps, useCaseProps);
    story.given({ copied: false }, { related: { workflows: [] } });
    assert.strictEqual(story.model.copied, false);

    story.send(UseCaseDetailMessage.CopiedShareLink());
    assert.strictEqual(story.model.copied, true);
  }),
);

// ---------------------------------------------------------------------------
// /for/[persona]
// ---------------------------------------------------------------------------

const personaProps: PersonaDetailProps = {
  breadcrumbs: [
    { label: "Home", href: "/" },
    { label: "Roles", href: "/for" },
    { label: "AI Assistant for Consultants", href: null },
  ],
  heading: "AI Assistant for Consultants",
  metaDescription:
    "GAIA connects your client tools, then handles the status reports and follow-ups.",
  intro:
    "Consulting runs on context switching: every client brings its own tools, cadence and history.",
  challengesHeading: "Challenges Consultants Face Every Day",
  painPoints: [
    "Context switching between client tools.",
    "Manual weekly status reports.",
  ],
  helpsHeading: "How GAIA Helps Consultants",
  helps: [
    {
      title: "Client status reports",
      description: "Draft the weekly update from the project's own activity.",
    },
    {
      title: "Follow-ups that send themselves",
      description: "Draft and send the follow-up after every client call.",
    },
  ],
  integrationsHeading: "Integrations for Consultants",
  integrationsDescription:
    "GAIA connects with the tools Consultants rely on most. Here are the key integrations for your role.",
  integrations: [
    { slug: "gmail", id: "gmail", name: "Gmail", iconUrl: null },
    { slug: "notion", id: "notion", name: "Notion", iconUrl: null },
  ],
  faqHeading: "Frequently Asked Questions",
  faqs: [
    {
      question: "Does GAIA work with my CRM?",
      answer: "Yes. GAIA reads and writes the CRM you already use.",
    },
    {
      question: "Can I keep clients separate?",
      answer: "Each client gets its own project space and its own tools.",
    },
  ],
  comparisonsHeading: "Tools Consultants Often Compare",
  comparisons: [
    {
      href: "/compare/notion",
      title: "GAIA vs Notion",
      tagline: "A workspace that waits for you to file the update.",
    },
  ],
  relatedHeading: "Other Roles GAIA Helps",
  related: [
    {
      href: "/for/startup-founders",
      label: "AI Assistant for Startup Founders",
    },
    { href: "/for/agency-owners", label: "AI Assistant for Agency Owners" },
  ],
  exploreHeading: "Explore More",
  explore: [
    {
      href: "/compare",
      title: "See How GAIA Compares",
      description:
        "Compare GAIA with other AI productivity tools in detailed side-by-side comparisons",
    },
    {
      href: "/learn",
      title: "Learn About AI Concepts",
      description:
        "Explore the AI technology and concepts that power GAIA and modern productivity tools",
    },
  ],
};

it.effect(
  "persona: the hero, pain points, help cards, integrations and related cards render",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(
        PersonaDetailPageNoDeps,
        personaProps,
      );

      scene
        .expect(Locator.attr("class", "mx-auto max-w-4xl px-6 pt-36 pb-24"))
        .toExist();
      scene
        .expect(
          HtmlLocator.role("heading", {
            name: personaProps.heading,
            level: 1,
          }),
        )
        .toExist();
      scene.expect(Locator.text(personaProps.intro)).toExist();
      scene.expect(Locator.attr("aria-label", "Breadcrumbs")).toExist();
      scene.expect(Locator.attr("href", "/for")).toExist();

      // Pain points: one card per point, each with the minus glyph.
      scene
        .expect(
          Locator.attr(
            "class",
            "flex items-start gap-3 rounded-2xl bg-zinc-800 p-5",
          ),
        )
        .toHaveCount(personaProps.painPoints.length);
      scene
        .expect(Locator.text("−"))
        .toHaveCount(personaProps.painPoints.length);
      scene.expect(Locator.text("Manual weekly status reports.")).toExist();

      // Help cards.
      scene.expect(Locator.text("Client status reports")).toExist();
      scene
        .expect(
          Locator.text(
            "Draft the weekly update from the project's own activity.",
          ),
        )
        .toExist();

      // Integration chips link to the marketplace.
      scene.expect(Locator.attr("href", "/marketplace/gmail")).toExist();
      scene.expect(Locator.text("Gmail")).toExist();
      scene
        .expect(
          Locator.attr(
            "class",
            "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-7 text-small rounded-full bg-zinc-800 text-zinc-300",
          ),
        )
        .toHaveCount(personaProps.integrations.length);
      scene.expect(Locator.text("Notion")).toExist();

      // Related comparisons, sibling roles and the Explore More cards.
      scene.expect(Locator.attr("href", "/compare/notion")).toExist();
      scene.expect(Locator.text("GAIA vs Notion")).toExist();
      scene
        .expect(
          Locator.text("A workspace that waits for you to file the update."),
        )
        .toExist();
      scene.expect(Locator.attr("href", "/for/startup-founders")).toExist();
      scene.expect(Locator.text("AI Assistant for Agency Owners")).toExist();
      scene.expect(Locator.attr("href", "/learn")).toExist();
      scene.expect(Locator.text("See How GAIA Compares")).toExist();
    }),
);

it.effect(
  "persona: the first answer starts open and one is open at a time",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(
        PersonaDetailPageNoDeps,
        personaProps,
      );

      scene
        .expect(
          HtmlLocator.role("button", { name: personaProps.faqs[0].question }),
        )
        .toHaveAttribute("aria-expanded", "true");
      scene
        .expect(
          HtmlLocator.role("button", { name: personaProps.faqs[1].question }),
        )
        .toHaveAttribute("aria-expanded", "false");
      scene
        .expect(Locator.attr("id", "persona-faq-region-0"))
        .toHaveAttribute("hidden", false);
      scene
        .expect(Locator.attr("id", "persona-faq-region-1"))
        .toHaveAttribute("hidden");

      scene
        .click(
          HtmlLocator.role("button", { name: personaProps.faqs[1].question }),
        )
        .expect(
          HtmlLocator.role("button", { name: personaProps.faqs[1].question }),
        )
        .toHaveAttribute("aria-expanded", "true")
        .expect(Locator.attr("id", "persona-faq-region-1"))
        .toHaveAttribute("hidden", false);
      scene
        .expect(
          HtmlLocator.role("button", { name: personaProps.faqs[0].question }),
        )
        .toHaveAttribute("aria-expanded", "false");
    }),
);

it.effect("persona: the FAQ toggle lands in the Model", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(PersonaDetailPageNoDeps, personaProps);
    assert.strictEqual(story.model.openQuestion, personaProps.faqs[0].question);

    story.send(
      PersonaDetailMessage.PressedQuestion({
        question: personaProps.faqs[1].question,
      }),
    );
    assert.strictEqual(story.model.openQuestion, personaProps.faqs[1].question);

    story.send(
      PersonaDetailMessage.PressedQuestion({
        question: personaProps.faqs[1].question,
      }),
    );
    assert.strictEqual(story.model.openQuestion, null);
  }),
);
