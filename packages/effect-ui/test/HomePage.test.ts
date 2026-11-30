import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  HomePageNoDeps,
  type HomeProps,
} from "../src/pages/marketing/HomePage";

/**
 * `/` is the landing page: the hero, the demo window, three split showcases,
 * the integrations constellation, the bots showcase, the use-case grid, the
 * open-source card, the pricing card and the FAQ. Every value the React route
 * reads from a module or an API arrives as a prop, so these tests pin the
 * resting DOM both branches paint for one snapshot.
 */

const props: HomeProps = {
  latestRelease: { headline: "Memory that spans every conversation" },
  heroWallpaper: {
    src: "/images/wallpapers/ethereal_alpine_valley.webp",
    srcSet: null,
    sizes: null,
  },
  heroBotIcons: [
    { src: "/images/icons/macos/whatsapp.webp", srcSet: null, sizes: null },
    { src: "/images/icons/macos/slack.webp", srcSet: null, sizes: null },
    { src: "/images/icons/macos/discord.webp", srcSet: null, sizes: null },
    { src: "/images/icons/macos/telegram.webp", srcSet: null, sizes: null },
  ],
  plans: [
    {
      name: "Pro",
      plan_type: "pro",
      description: "Everything GAIA can do, for one person.",
      amount: 3000,
      currency: "USD",
      duration: "monthly",
      features: ["Unlimited messages", "All integrations"],
    },
    {
      name: "Pro",
      plan_type: "pro",
      description: "Everything GAIA can do, for one person.",
      amount: 30000,
      currency: "USD",
      duration: "yearly",
      features: ["Unlimited messages", "All integrations"],
    },
  ],
  faqs: [
    {
      question: "Is this just another chatbot like ChatGPT?",
      answer: "No. GAIA acts before you ask.",
    },
    {
      question: "Is my personal data safe?",
      answer: "Yes. We never train on your data.",
    },
  ],
  useCases: [
    {
      id: "uc-1",
      title: "Morning briefing",
      description: "A briefing that arrives before your first meeting.",
      href: "/use-cases/morning-briefing",
      categories: ["featured", "productivity"],
      accent: null,
      stepIcons: [
        {
          src: "/images/integrations/gmail.webp",
          paths: [],
          color: "#e4e4e7",
          background: "#3f3f46",
        },
        {
          src: null,
          paths: [
            {
              d: "M4 4h16v16H4z",
            },
          ],
          color: "#e4e4e7",
          background: "#3f3f46",
        },
      ],
      overflow: 0,
      executions: 1240,
    },
    {
      id: "uc-2",
      title: "Weekly retro",
      description: "It writes the retro from the week's threads.",
      href: "/use-cases/weekly-retro",
      categories: ["featured"],
      accent: null,
      stepIcons: [],
      overflow: 0,
      executions: 0,
    },
  ],
  contributors: {
    avatars: [
      {
        login: "octocat",
        avatarUrl: "https://avatars.githubusercontent.com/u/1?v=4",
        href: "https://github.com/octocat",
      },
      {
        login: "aryan",
        avatarUrl: "https://avatars.githubusercontent.com/u/2?v=4",
        href: "https://github.com/aryan",
      },
    ],
    total: 42,
  },
  advertisedMonthly: { amount: 3000, currency: "USD" },
};

it.effect("the page starts on its empty Model and asks for nothing", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(HomePageNoDeps, props);

    assert.deepStrictEqual(story.model, {});
    assert.deepStrictEqual(story.queryInfo, []);
  }),
);

it.effect(
  "resting render: the hero, its release pill and the sign-up CTA",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(HomePageNoDeps, props);

      scene
        .expect(Locator.tag("h1"))
        .toHaveAttribute("aria-label", "Get a workday back every week");
      // The heading splits into per-character spans, with the full string kept
      // in an sr-only copy for assistive tech.
      scene.expect(Locator.text("Get a workday back")).toExist();
      scene.expect(Locator.text("every week")).toExist();

      scene
        .expect(Locator.text("Memory that spans every conversation"))
        .toExist();
      scene
        .expect(
          Locator.attr(
            "class",
            "inline-flex items-center rounded-full px-2 py-0.5 text-xs font-semibold uppercase tracking-[0.12em] bg-white text-black",
          ),
        )
        .toHaveText("New");

      scene
        .expect(
          Locator.attr("src", "/images/wallpapers/ethereal_alpine_valley.webp"),
        )
        .toHaveCount(2);

      const signup = scene.expect(
        HtmlLocator.role("link", { name: /Sign Up/ }),
      );
      signup.toHaveAttribute("href", "/signup");
      scene
        .expect(
          Locator.inside(
            Locator.attr("href", "/signup"),
            Locator.text("Sign Up"),
          ),
        )
        .toHaveText("Sign Up");

      scene
        .expect(
          Locator.text(
            "GAIA watches your inbox, calendar, and tools and acts before you ask.",
          ),
        )
        .toExist();
      scene
        .expect(Locator.attr("src", "/images/icons/macos/whatsapp.webp"))
        .toExist();
    }),
);

it.effect("resting render: the demo window in its idle chat state", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(HomePageNoDeps, props);

    scene
      .expect(Locator.text("GAIA: heygaia.io"))
      .toHaveAttribute("href", "https://heygaia.io");
    scene
      .expect(Locator.attr("src", "/images/wallpapers/bands_gradient_1.webp"))
      .toExist();

    // The sidebar's nav and the first chat group: open at the lg breakpoint,
    // collapsed by the width utilities below it.
    scene
      .expect(
        Locator.attr(
          "class",
          "relative flex shrink-0 flex-col overflow-hidden backdrop-blur-2xl w-0 opacity-0 lg:w-60 lg:opacity-100",
        ),
      )
      .toHaveAttribute("style", "background-color:#1a1a1abb");
    scene.expect(Locator.text("Tasks")).toExist();
    scene.expect(Locator.text("Chats")).toExist();
    scene.expect(Locator.text("HN + email digest")).toExist();
    scene
      .expect(Locator.attr("placeholder", "What can I do for you today?"))
      .toExist();
    scene.expect(Locator.text("for tools")).toExist();

    scene
      .expect(
        Locator.attr(
          "class",
          "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full shadow-lg shadow-default/50 bg-default text-default-foreground cursor-pointer select-none",
        ),
      )
      .toHaveText("Founder");
    scene.expect(Locator.text("Developer", { exact: true })).toExist();
  }),
);

it.effect("resting render: the three split showcases", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(HomePageNoDeps, props);

    scene
      .expect(HtmlLocator.role("heading", { name: "Your day runs itself" }))
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", { name: "Put your life on autopilot." }),
      )
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", { name: "It remembers, so you don't" }),
      )
      .toExist();

    // Empty threads at rest, so each tile is its chrome and composer.
    scene.expect(Locator.attr("placeholder", "Message on WhatsApp")).toExist();
    scene.expect(Locator.attr("placeholder", "Message on Telegram")).toExist();
    scene.expect(Locator.attr("placeholder", "iMessage")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "flex items-center gap-0.5 rounded-full bg-black/5 p-0.5",
        ),
      )
      .toExist();
    scene
      .expect(Locator.text("Scheduled"))
      .toHaveAttribute("aria-pressed", "true");
  }),
);

it.effect("resting render: the constellation, bots and use-case grid", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(HomePageNoDeps, props);

    scene
      .expect(
        HtmlLocator.role("heading", { name: "Every tool. One assistant." }),
      )
      .toExist();
    scene
      .expect(Locator.attr("alt", "Mail logo"))
      .toHaveAttribute("width", "66");
    scene.expect(Locator.text("See All Integrations")).toExist();

    scene
      .expect(HtmlLocator.role("heading", { name: "Reach GAIA from anywhere" }))
      .toExist();
    scene
      .expect(Locator.attr("aria-label", "Choose a platform"))
      .toHaveAttribute("role", "tablist");
    scene
      .expect(
        Locator.inside(
          Locator.attr("aria-label", "Choose a platform"),
          Locator.text("WhatsApp", { exact: true }),
        ),
      )
      .toExist();
    scene
      .expect(Locator.text("Message on WhatsApp", { exact: true }))
      .toExist();
    // One resting message in the phone.
    scene
      .expect(
        Locator.text(
          "morning ☀️ you've got 4 back to back from 9.30, plus that investor draft you flagged yesterday",
        ),
      )
      .toExist();

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "If you do it, GAIA can automate it",
        }),
      )
      .toExist();
    scene.expect(Locator.text("Featured", { exact: true })).toExist();
    scene
      .expect(HtmlLocator.role("link", { name: "Morning briefing" }))
      .toHaveAttribute("href", "/use-cases/morning-briefing");
    scene
      .expect(Locator.text("Morning briefing"))
      .toHaveAttribute("class", "line-clamp-2 text-lg font-medium");
    scene.expect(Locator.text("1.2k runs")).toExist();
    scene.expect(Locator.text("Create", { exact: true })).toHaveCount(2);
  }),
);

it.effect(
  "resting render: the open-source and pricing cards, then the FAQ",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(HomePageNoDeps, props);

      scene
        .expect(HtmlLocator.role("heading", { name: "Your data stays yours" }))
        .toExist();
      scene
        .expect(Locator.attr("src", "/images/icons/docker3d.webp"))
        .toExist();
      scene
        .expect(Locator.text("Built by engineers who use it every day"))
        .toExist();
      scene.expect(Locator.text("+42 others")).toExist();
      scene
        .expect(HtmlLocator.role("link", { name: /Read Docs/ }))
        .toHaveAttribute("href", "https://docs.heygaia.io");

      scene.expect(Locator.text("$1 a day to never work again.")).toExist();
      scene.expect(Locator.text("$30", { exact: true })).toExist();
      scene.expect(Locator.text("/ month")).toExist();
      scene.expect(Locator.text("Billed monthly")).toExist();
      // The Yearly tab carries the two-plan savings chip.
      scene.expect(Locator.text("2 months free")).toExist();
      scene
        .expect(Locator.attr("id", "billing-tab-monthly"))
        .toHaveAttribute("aria-selected", "true");
      scene.expect(Locator.text("Subscribe")).toExist();
      const compare = scene.expect(
        HtmlLocator.role("link", { name: /Compare plans in detail/ }),
      );
      compare.toHaveAttribute("href", "/pricing");

      scene.expect(Locator.text("FAQ")).toExist();
      const first = scene.expect(
        Locator.text("Is this just another chatbot like ChatGPT?"),
      );
      first.toHaveAttribute("data-open", "true");
      scene
        .expect(Locator.attr("id", "home-faq-trigger-0"))
        .toHaveAttribute("data-state", "open");
      scene.expect(Locator.text("No. GAIA acts before you ask.")).toExist();
      scene.expect(Locator.text("Is my personal data safe?")).toExist();
      scene.expect(Locator.attr("hidden", "true")).toHaveCount(1);
    }),
);

it.effect("fallbacks: no contributors yet and no plan catalogue", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(HomePageNoDeps, {
      ...props,
      plans: [],
      contributors: null,
    });

    scene.expect(Locator.text("Loading contributors...")).toExist();
    scene
      .expect(Locator.text("No pricing plans available at the moment."))
      .toExist();
    scene.expect(Locator.text("Subscribe")).toHaveCount(0);
  }),
);
