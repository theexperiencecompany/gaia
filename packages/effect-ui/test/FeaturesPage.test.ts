import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  FeaturesPageNoDeps,
  type FeaturesProps,
} from "../src/pages/marketing/FeaturesPage";

/**
 * `/features` is static: the catalogue, the at-a-glance groups, the limits and
 * the advertised price arrive as props from the React route's own data
 * modules, so the two branches share one source of truth. These tests pin the
 * resting DOM the pixel gate compares: the HeroUI Chip/Input/Kbd markup, every
 * card link and the closing list.
 */

const props: FeaturesProps = {
  categories: [
    {
      name: "AI Intelligence",
      iconColor: "#a855f7",
      iconBg: "rgba(168,85,247,0.12)",
      features: [
        {
          slug: "smart-chat",
          icon: "MessageMultiple02Icon",
          title: "Smart Chat",
          tagline: "Conversations that take real action, not just give answers",
        },
        {
          slug: "deep-research",
          icon: "Search01Icon",
          title: "Deep Research",
          tagline: "Multi-source research synthesized in seconds",
        },
      ],
    },
    {
      name: "Productivity",
      iconColor: "#22c55e",
      iconBg: "rgba(34,197,94,0.12)",
      features: [
        {
          slug: "todos",
          icon: "CheckListIcon",
          title: "Tasks & Todos",
          tagline: "Smart task management that understands natural language",
        },
      ],
    },
  ],
  groups: [
    {
      heading: "Email and calendar",
      items: [
        {
          text: "Reads, searches, drafts and sends email in Gmail and Outlook, and triages new Gmail on its own",
          href: "/features/email",
        },
        {
          text: "Checks your calendar, finds free slots, creates and moves events, and preps you for meetings",
          href: "/features/calendar",
        },
      ],
    },
  ],
  limits: [
    "It does not make or answer phone calls.",
    "It does not take over your mouse and keyboard to drive other desktop apps.",
  ],
  proMonthlyPrice: 30,
};

it.effect("the page starts on its empty Model and asks for nothing", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(FeaturesPageNoDeps, props);

    assert.deepStrictEqual(story.model, {});
    assert.deepStrictEqual(story.queryInfo, []);
  }),
);

it.effect("resting render: the hero, its chip and the sign-up button", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(FeaturesPageNoDeps, props);

    // The page's three blocks sit in a box-less wrapper; React renders them
    // side by side under <main>.
    scene.expect(Locator.attr("class", "contents")).toExist();

    scene
      .expect(
        Locator.attr(
          "class",
          "relative flex flex-col items-center justify-center overflow-hidden px-6 pb-20 pt-32 text-center",
        ),
      )
      .toExist();
    scene
      .expect(Locator.attr("src", "/images/wallpapers/bands_gradient_1.webp"))
      .toHaveCount(2);
    scene
      .expect(Locator.attr("alt", "Gradient background webp"))
      .toHaveAttribute("width", "1920");

    scene
      .expect(Locator.text("Features", { exact: true }))
      .toHaveAttribute("class", "flex-1 text-inherit font-normal px-2");
    scene
      .expect(HtmlLocator.role("heading", { level: 1 }))
      .toHaveText("Everything GAIA can do.");
    scene
      .expect(
        Locator.text(
          "Everything GAIA can do across AI intelligence, productivity, automation, integrations, and every platform you use.",
        ),
      )
      .toExist();

    scene
      .expect(HtmlLocator.role("link", { name: "Get started" }))
      .toHaveAttribute("href", "/signup");
    scene.expect(Locator.tag("button")).toHaveText("Get started");
    scene
      .expect(Locator.tag("button"))
      .toHaveAttribute("style", /linear-gradient\(to bottom, #444, #000\)/);
  }),
);

it.effect("resting render: HeroUI's search field at rest", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(FeaturesPageNoDeps, props);

    const input = scene.expect(
      Locator.attr("placeholder", "Search features..."),
    );
    input.toHaveAttribute("aria-label", "Search features...");
    input.toHaveAttribute("type", "text");
    input.toHaveAttribute("class", /data-\[has-start-content=true\]:ps-1\.5/);

    // The field's wrapper, with the empty value HeroUI reads at rest.
    scene
      .expect(
        Locator.attr(
          "class",
          "group flex flex-col data-[hidden=true]:hidden w-full relative justify-end data-[has-label=true]:mt-[calc(var(--heroui-font-size-small)_+_10px)] max-w-md",
        ),
      )
      .toHaveAttribute("data-has-value", "true");

    // The shortcut hint: a HeroUI Kbd showing the control key.
    scene
      .expect(Locator.tag("kbd"))
      .toHaveAttribute(
        "class",
        /bg-default-100 text-foreground-600 rounded-small text-xs/,
      );
    scene.expect(Locator.tag("abbr")).toHaveAttribute("title", "Control");
    scene.expect(Locator.tag("abbr")).toHaveText("\u2303");
    scene.expect(Locator.tag("input")).toHaveCount(1);
  }),
);

it.effect("resting render: every category label and card", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(FeaturesPageNoDeps, props);

    scene
      .expect(
        Locator.attr(
          "class",
          "mb-4 mt-12 text-xs font-medium uppercase tracking-widest text-primary",
        ),
      )
      .toHaveCount(props.categories.length);
    scene.expect(Locator.text("AI Intelligence")).toExist();
    scene.expect(Locator.text("Productivity")).toExist();

    // One card per feature, each linking to its detail page.
    const cards = scene.expect(
      Locator.attr(
        "class",
        "flex h-full flex-col rounded-2xl bg-zinc-800/50 p-5 transition-colors hover:bg-zinc-800",
      ),
    );
    cards.toHaveCount(3);

    scene
      .expect(Locator.text("Smart Chat"))
      .toHaveAttribute("class", "mt-3 text-sm font-medium text-zinc-100");
    scene
      .expect(
        Locator.text(
          "Conversations that take real action, not just give answers",
        ),
      )
      .toHaveAttribute(
        "class",
        "mt-1 text-xs font-light leading-relaxed text-zinc-400",
      );

    const smartChat = scene.expect(
      HtmlLocator.role("link", { name: /Smart Chat/ }),
    );
    smartChat.toHaveAttribute("href", "/features/smart-chat");
    scene
      .expect(HtmlLocator.role("link", { name: /Tasks & Todos/ }))
      .toHaveAttribute("href", "/features/todos");

    // The icon tile's colour is the category's, and the glyph is inlined.
    scene
      .expect(
        Locator.inside(
          Locator.attr("href", "/features/smart-chat"),
          Locator.attr(
            "class",
            "flex h-9 w-9 items-center justify-center rounded-xl",
          ),
        ),
      )
      .toHaveAttribute("style", "background:rgba(168,85,247,0.12)");
    // Search + one arrow and one glyph per card.
    scene.expect(Locator.tag("svg")).toHaveCount(1 + 2 * 3);
  }),
);

it.effect("resting render: the at-a-glance list, limits and price", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(FeaturesPageNoDeps, props);

    scene
      .expect(HtmlLocator.role("heading", { level: 2 }))
      .toHaveText("GAIA features at a glance");
    scene.expect(Locator.text("What GAIA does not do")).toExist();
    scene
      .expect(Locator.text("It does not make or answer phone calls."))
      .toExist();

    scene
      .expect(
        HtmlLocator.role("link", {
          name: /Reads, searches, drafts and sends email/,
        }),
      )
      .toHaveAttribute("href", "/features/email");
    scene
      .expect(Locator.text("Hosted GAIA is paid: Pro is $30 a month"))
      .toHaveAttribute(
        "class",
        "text-sm font-light leading-relaxed text-zinc-300",
      );
    scene
      .expect(HtmlLocator.role("link", { name: "See pricing" }))
      .toHaveAttribute("href", "/pricing");
  }),
);
