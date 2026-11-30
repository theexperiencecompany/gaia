import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  BotsPageNoDeps,
  type BotsProps,
} from "../src/pages/marketing/BotsPage";
import {
  BrandMessage,
  BrandPageNoDeps,
  CopyColor,
} from "../src/pages/marketing/BrandPage";
import {
  CliMessage,
  CliPageNoDeps,
  type CliProps,
  PositionTabCursor,
} from "../src/pages/marketing/CliPage";
import {
  type DesktopRelease,
  DownloadPageNoDeps,
} from "../src/pages/marketing/DownloadPage";
import {
  PaymentMessage,
  PaymentSuccessPageNoDeps,
  receiptDetails,
  retryDelays,
  VerifyOnMount,
} from "../src/pages/marketing/PaymentSuccessPage";

/**
 * The utility pages' contract: a static resting render that matches the React
 * page's DOM, plus the one control each page owns. Copy is pinned by landmarks
 * and a representative paragraph, not every sentence: a wording change that
 * moves layout fails the pixel gate.
 */

it("receipt details read the verified subscription rows", () => {
  assert.deepStrictEqual(
    receiptDetails({
      current_plan: null,
      is_subscribed: true,
      subscription: {
        dodo_subscription_id: "sub_fixture_0001",
        recurring_pre_tax_amount: 3000,
        currency: "USD",
        next_billing_date: "2027-12-01T00:00:00.000Z",
        previous_billing_date: "2026-12-01T00:00:00.000Z",
        quantity: 1,
      },
    }),
    {
      planName: undefined,
      amount: 3000,
      currency: "USD",
      billingPeriod: undefined,
      nextBillingDate: "2027-12-01T00:00:00.000Z",
      subscriptionRef: "sub_fixture_0001",
      purchasedAt: "2026-12-01T00:00:00.000Z",
      quantity: 1,
    },
  );
  assert.deepStrictEqual(receiptDetails({ is_subscribed: false }), {
    planName: undefined,
    amount: null,
    currency: undefined,
    billingPeriod: undefined,
    nextBillingDate: null,
    subscriptionRef: null,
    purchasedAt: null,
    quantity: undefined,
  });
});

const RELEASE: DesktopRelease = {
  tag: "desktop-v0.3.0",
  html_url: "https://github.com/theexperiencecompany/gaia/releases/tag/v0.3.0",
  name: "GAIA Desktop 0.3.0",
  published_at: "2026-11-01T00:00:00.000Z",
  assets: [
    {
      name: "GAIA-x64.dmg",
      download_url: "https://example.test/GAIA-x64.dmg",
      size: 1,
    },
    {
      name: "GAIA-arm64.dmg",
      download_url: "https://example.test/GAIA-arm64.dmg",
      size: 1,
    },
    {
      name: "GAIA-x64.exe",
      download_url: "https://example.test/GAIA-x64.exe",
      size: 1,
    },
    {
      name: "GAIA-arm64.exe",
      download_url: "https://example.test/GAIA-arm64.exe",
      size: 1,
    },
    {
      name: "GAIA-x86_64.AppImage",
      download_url: "https://example.test/GAIA-x86_64.AppImage",
      size: 1,
    },
  ],
};

const CLI_PROPS: CliProps = {
  installCommands: {
    npm: "npm install -g @heygaia/cli",
    pnpm: "pnpm add -g @heygaia/cli",
    bun: "bun add -g @heygaia/cli",
  },
  requirements: [
    {
      label: "Docker",
      detail: "If it's missing, gaia up offers to install it.",
    },
    {
      label: "8 GB RAM, 2+ CPU cores, 20 GB free disk",
      detail: "The images alone take about 13 GB.",
    },
    { label: "One AI provider", detail: "A key from OpenAI." },
  ],
  faqs: [
    {
      question: "Is self-hosting GAIA free?",
      answer: "For personal use, yes.",
    },
    { question: "Do I need an API key?", answer: "You need one AI provider." },
  ],
  selfHostDocsUrl: "https://docs.heygaia.io/self-hosting/walkthrough",
  cliReferenceUrl: "https://docs.heygaia.io/self-hosting/cli-reference",
  repoUrl: "https://github.com/theexperiencecompany/gaia",
};

const BOTS_PROPS: BotsProps = {
  hosted: true,
  bots: [
    {
      id: "discord",
      icon: "/images/icons/macos/discord.webp",
      name: "Discord",
      description: "Add GAIA to any server or chat one-on-one.",
      reach: "DMs, plus @mentions and slash commands in servers.",
      primaryAction: {
        label: "Add to Server",
        href: "https://heygaia.io/discord-bot",
        external: true,
      },
      secondaryAction: {
        label: "Join Discord server",
        href: "https://discord.heygaia.io",
        external: true,
      },
    },
    {
      id: "telegram",
      icon: "/images/icons/macos/telegram.webp",
      name: "Telegram",
      description: "Just open a chat with @heygaia_bot and start talking.",
      reach: "Private chats, plus @mentions in groups.",
      primaryAction: {
        label: "Open in Telegram",
        href: "https://t.me/heygaia_bot",
        external: true,
      },
    },
    {
      id: "slack",
      icon: "/images/icons/macos/slack.webp",
      name: "Slack",
      description: "Bring GAIA into your workspace.",
      reach: "DMs, @mentions in channels and /gaia.",
      primaryAction: { label: "Add to Workspace", href: "/slack-bot" },
    },
    {
      id: "whatsapp",
      icon: "/images/icons/macos/whatsapp.webp",
      name: "WhatsApp",
      description: "Talk to GAIA on the app already on your phone.",
      reach: "One-on-one chats.",
      primaryAction: {
        label: "Open in WhatsApp",
        href: "https://wa.me/12762088737",
        external: true,
      },
    },
    {
      id: "imessage",
      icon: "/images/icons/macos/imessage.webp",
      name: "iMessage",
      description: "Text GAIA from the Messages app already on your iPhone.",
      reach: "One-on-one chats.",
      primaryAction: {
        label: "Connect Your Number",
        href: "/settings/linked-accounts",
      },
      secondaryAction: {
        label: "iMessage docs",
        href: "https://docs.heygaia.io/guides/imessage-bot",
        external: true,
      },
    },
  ],
  commandGroups: [
    {
      commands: ["/gaia"],
      description: "Ask GAIA anything as a slash command",
    },
    { commands: ["/status"], description: "Check whether this chat is linked" },
  ],
  faqs: [
    {
      question: "Does GAIA read every message in my group?",
      answer: "No. It only responds to messages that @mention it.",
    },
    {
      question: "Do I need a GAIA account?",
      answer: "Yes. Send /auth in a chat with GAIA to link it.",
    },
  ],
};

const PAYMENT_USER = { user_id: "u1", email: "ada@heygaia.io" };

const NO_SUBSCRIPTION = {
  current_plan: null,
  is_subscribed: false,
  subscription: null,
};

// ---------------------------------------------------------------------------
// /brand
// ---------------------------------------------------------------------------

it.effect(
  "brand: the page starts on its empty Model and asks for nothing",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(BrandPageNoDeps, {});

      assert.deepStrictEqual(story.model, { copiedHex: "" });
      assert.deepStrictEqual(story.queryInfo, []);
    }),
);

it.effect("brand: the hero, the download control and every asset group", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(BrandPageNoDeps, {});

    scene
      .expect(
        Locator.attr("class", "flex min-h-screen w-full justify-center py-28"),
      )
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "GAIA Logo and Brand Assets",
          level: 1,
        }),
      )
      .toHaveText("GAIA Logo and Brand Assets");

    // The one control above the fold: the same HeroUI primary button as an
    // anchor that downloads the archive React's handler pointed at.
    const downloadAll = scene.expect(
      HtmlLocator.role("link", { name: "Download All Assets" }),
    );
    downloadAll.toHaveAttribute("href", "/brand/brand-assets.zip");
    downloadAll.toHaveAttribute(
      "download",
      "the-experience-company-brand-assets.zip",
    );
    downloadAll.toHaveAttribute(
      "class",
      /bg-primary text-primary-foreground data-\[hover=true\]:opacity-hover/,
    );

    for (const heading of [
      "GAIA Logo",
      "GAIA Wordmarks",
      "The Experience Company Logo",
      "Experience Wordmarks",
      "The Experience Company Full Wordmarks",
    ]) {
      scene
        .expect(HtmlLocator.role("heading", { name: heading, level: 2 }))
        .toExist();
    }

    // Nine previews: one logo, two wordmarks, two company logos and four more.
    scene
      .expect(
        Locator.inside(Locator.attr("class", "space-y-24"), Locator.tag("img")),
      )
      .toHaveCount(9);
    scene.expect(Locator.attr("src", "/brand/gaia_logo.svg")).toHaveCount(1);
    scene
      .expect(Locator.attr("alt", "The GAIA logo mark on a dark background"))
      .toHaveAttribute("width", "800");
    scene
      .expect(
        Locator.attr(
          "class",
          "relative aspect-[4/3] overflow-hidden rounded-3xl bg-foreground-950 outline-1 outline-zinc-700",
        ),
      )
      .toExist();

    // Every format button keeps its hover-only box, and each is the
    // `<a download>` React's handler minted.
    scene
      .expect(
        Locator.attr(
          "class",
          "absolute bottom-4 right-4 flex gap-2 transition-opacity duration-300 opacity-0 group-hover:opacity-100 group-focus-within:opacity-100",
        ),
      )
      .toHaveCount(9);
    const svg = scene.expect(Locator.attr("href", "/brand/gaia_logo.svg"));
    svg.toHaveAttribute("download", "gaia_logo.svg");
    svg.toHaveAttribute("class", /bg-default text-default-foreground/);
    scene
      .expect(Locator.attr("href", "/brand/experience_logo_black.svg"))
      .toHaveAttribute("download", "experience_logo_black.svg");
    scene
      .expect(Locator.attr("href", "/brand/experience_logo_white.svg"))
      .toHaveAttribute("download", "experience_logo_white.svg");
    // One PNG link per raster asset, each named after its file.
    scene
      .expect(Locator.attr("download", "gaia_logo.png"))
      .toHaveAttribute("href", "/brand/gaia_logo.png");
    scene
      .expect(Locator.attr("download", "experience_full_wordmark_white.png"))
      .toHaveAttribute("href", "/brand/experience_full_wordmark_white.png");

    // Colour swatches are painted cards, not HeroUI buttons.
    scene
      .expect(HtmlLocator.role("button", { name: /Primary Blue/ }))
      .toHaveAttribute("style", /background-color:#00BBFF/);
    scene
      .expect(HtmlLocator.role("button", { name: /^White/ }))
      .toHaveAttribute("style", /background-color:#FFFFFF/);

    scene
      .expect(HtmlLocator.role("link", { name: "contact us" }))
      .toHaveAttribute("href", "/contact");
  }),
);

it.effect("brand: a colour card copies its hex and ticks for two seconds", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(BrandPageNoDeps, {});
    const primary = HtmlLocator.role("button", { name: /Primary Blue/ });

    scene.click(primary);

    scene.expectExact(CopyColor);
    assert.deepStrictEqual(scene.pending[0]?.command.args, { hex: "#00BBFF" });

    scene.resolve(CopyColor, BrandMessage.CopiedColor({ hex: "#00BBFF" }));

    // The vanished "Copy" is the tick, as React's `copied` state swaps them.
    scene.expect(Locator.attr("class", "h-4 w-4 text-success")).toHaveCount(1);
    scene.expect(Locator.text("Copy", { exact: true })).toHaveCount(2);
  }),
);

it.effect("brand: the copy tick lapses back to the resting copy", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(BrandPageNoDeps, {});
    story.send(BrandMessage.CopiedColor({ hex: "#00BBFF" }));
    assert.strictEqual(story.model.copiedHex, "#00BBFF");

    story.send(BrandMessage.CopyLapsed());
    assert.strictEqual(story.model.copiedHex, "");
  }),
);

it.effect("brand: a refused copy leaves the card alone for the toast", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(BrandPageNoDeps, {});
    story.send(BrandMessage.FailedCopy());
    assert.strictEqual(story.model.copiedHex, "");
  }),
);

// ---------------------------------------------------------------------------
// /download
// ---------------------------------------------------------------------------

it.effect("download: the loading frame before the release resolves", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(DownloadPageNoDeps, {});
    scene.keepPending("release");

    scene
      .expect(HtmlLocator.role("heading", { name: "Download GAIA", level: 1 }))
      .toExist();

    // Node has no window, so the platform is unknown and macOS leads.
    scene.expect(Locator.attr("data-loading", "true")).toHaveCount(3);
    scene
      .expect(HtmlLocator.role("button", { name: /Download for macOS/ }))
      .toHaveAttribute("class", /opacity-disabled pointer-events-none/);
    scene.expect(Locator.text("Download for macOS", { exact: true })).toExist();
  }),
);

it.effect(
  "download: the released binaries, arch labels and releases links",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(DownloadPageNoDeps, {});
      scene.loaded("release", RELEASE);

      // macOS is primary, so its two binaries get the arch chooser.
      scene
        .expect(
          HtmlLocator.role("link", { name: "Download for macOS (Intel)" }),
        )
        .toHaveAttribute("href", "https://example.test/GAIA-x64.dmg");
      scene
        .expect(Locator.attr("aria-label", "macOS architecture options"))
        .toExist();
      scene
        .expect(
          Locator.attr(
            "class",
            "inline-flex items-center justify-center h-auto",
          ),
        )
        .toExist();

      // Windows ships both binaries; Linux publishes only x64 in this release.
      scene
        .expect(HtmlLocator.role("link", { name: "Windows (x64)" }))
        .toHaveAttribute("href", "https://example.test/GAIA-x64.exe");
      scene
        .expect(HtmlLocator.role("link", { name: "Linux" }))
        .toHaveAttribute("href", "https://example.test/GAIA-x86_64.AppImage");

      for (const heading of [
        "Download for Desktop",
        "Mobile Apps",
        "Get Started on the Web",
      ]) {
        scene
          .expect(HtmlLocator.role("heading", { name: heading, level: 2 }))
          .toExist();
      }
      scene
        .expect(Locator.attr("src", "/images/screenshots/desktop_dock.webp"))
        .toExist();
      scene.expect(Locator.attr("alt", "GAIA Desktop App png")).toExist();

      scene
        .expect(HtmlLocator.role("link", { name: /All releases/ }))
        .toHaveAttribute(
          "href",
          "https://github.com/theexperiencecompany/gaia/releases",
        );
      scene
        .expect(HtmlLocator.role("link", { name: /Release Notes/ }))
        .toHaveCount(3);
      scene
        .expect(HtmlLocator.role("link", { name: "Get Started" }))
        .toHaveAttribute("href", "/signup");

      // The mobile app buttons stay disabled with their store glyphs.
      scene.expect(Locator.attr("aria-disabled", "true")).toHaveCount(2);
    }),
);

// ---------------------------------------------------------------------------
// /cli
// ---------------------------------------------------------------------------

it.effect("cli: the page starts on the installer tab", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(CliPageNoDeps, CLI_PROPS);

    assert.deepStrictEqual(story.model, { tab: "installer" });
    assert.deepStrictEqual(story.queryInfo, []);
  }),
);

it.effect("cli: the hero, the three steps and the install command", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(CliPageNoDeps, CLI_PROPS);
    scene.expectMount(PositionTabCursor({ tab: "installer" }));

    scene
      .expect(
        Locator.attr(
          "class",
          "relative flex min-h-screen w-full flex-col items-center",
        ),
      )
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Your own GAIA, on your own machine",
          level: 1,
        }),
      )
      .toExist();
    scene
      .expect(Locator.attr("src", "/images/readme/self-host-installer.webp"))
      .toHaveAttribute("width", "2400");

    // `SectionHeader`'s settled frame: the label, headline and description.
    scene
      .expect(Locator.text("Self-hosting", { exact: true }))
      .toHaveAttribute(
        "class",
        "mb-4 flex items-center gap-1.5 text-xs font-medium uppercase tracking-widest text-primary",
      );
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Three steps to a running GAIA",
          level: 2,
        }),
      )
      .toExist();

    // Three numbered steps, the second holding the install tabs.
    scene
      .expect(
        Locator.attr(
          "class",
          "flex items-start gap-4 rounded-2xl bg-zinc-800/60 p-5",
        ),
      )
      .toHaveCount(3);
    for (const name of [
      "Check what you need",
      "Run one command",
      "Open GAIA and finish setup",
    ]) {
      scene.expect(HtmlLocator.role("heading", { name, level: 3 })).toExist();
    }

    scene
      .expect(Locator.text("curl -fsSL https://heygaia.io/install.sh | sh"))
      .toExist();
    scene
      .expect(Locator.attr("class", "flex-1 cursor-pointer text-left"))
      .toExist();
  }),
);

it.effect("cli: the tabs and the first answer open", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(CliPageNoDeps, CLI_PROPS);
    scene.expectMount(PositionTabCursor({ tab: "installer" }));

    scene
      .expect(Locator.attr("aria-label", "Install methods"))
      .toHaveAttribute("role", "tablist");
    scene.expect(Locator.attr("role", "tab")).toHaveCount(4);
    scene
      .expect(Locator.attr("aria-selected", "true"))
      .toHaveAttribute("data-key", "installer");
    scene.expect(Locator.text("Installer", { exact: true })).toExist();
    scene.expect(Locator.attr("class", "inline-flex pb-0 mb-0")).toExist();

    // Four panels, three of them collapsed by the theme's inert rule.
    scene.expect(Locator.attr("data-slot", "panel")).toHaveCount(4);
    scene.expect(Locator.attr("data-inert", "true")).toHaveCount(3);

    // The FAQ's first row is expanded; the rest render collapsed.
    scene.expect(Locator.attr("data-slot", "heading")).toHaveCount(2);
    scene.expect(Locator.attr("aria-expanded", "true")).toHaveCount(1);
    scene.expect(Locator.text("Is self-hosting GAIA free?")).toExist();
    scene.expect(Locator.text("For personal use, yes.")).toExist();

    scene
      .expect(HtmlLocator.role("link", { name: "Read the self-hosting guide" }))
      .toHaveAttribute("href", CLI_PROPS.selfHostDocsUrl);
    scene
      .expect(HtmlLocator.role("link", { name: "View on GitHub" }))
      .toHaveAttribute("href", CLI_PROPS.repoUrl);
    scene
      .expect(HtmlLocator.role("link", { name: "Why self-host GAIA" }))
      .toHaveAttribute("href", "/open-source-ai-assistant");
    scene
      .expect(HtmlLocator.role("link", { name: "CLI reference" }))
      .toHaveAttribute("href", CLI_PROPS.cliReferenceUrl);
  }),
);

it.effect("cli: choosing a package manager swaps the command", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(CliPageNoDeps, CLI_PROPS);
    story.send(CliMessage.SelectedTab({ tab: "pnpm" }));

    assert.deepStrictEqual(story.model, { tab: "pnpm" });

    const scene = yield* HtmlScene.make(CliPageNoDeps, CLI_PROPS);
    scene.expectMount(PositionTabCursor({ tab: "installer" }));
    scene.given({ tab: "pnpm" });
    scene.expectMount(PositionTabCursor({ tab: "pnpm" }));

    scene
      .expect(Locator.attr("aria-selected", "true"))
      .toHaveAttribute("data-key", "pnpm");
    scene.expect(Locator.text("pnpm add -g @heygaia/cli")).toExist();
  }),
);

// ---------------------------------------------------------------------------
// /bots
// ---------------------------------------------------------------------------

it.effect("bots: the stacked icons, every card and the guide", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(BotsPageNoDeps, BOTS_PROPS);
    assert.deepStrictEqual(story.model, {
      openQuestion: BOTS_PROPS.faqs[0].question,
    });
    assert.deepStrictEqual(story.queryInfo, []);

    const scene = yield* HtmlScene.make(BotsPageNoDeps, BOTS_PROPS);

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Your AI, Where You Already Work",
          level: 1,
        }),
      )
      .toExist();
    // Five rotated glyphs over the hero.
    scene.expect(Locator.attr("class", "flex -space-x-4")).toExist();
    scene
      .expect(
        Locator.inside(
          Locator.attr("class", "flex -space-x-4"),
          Locator.tag("img"),
        ),
      )
      .toHaveCount(5);
    scene
      .expect(Locator.attr("src", "/images/icons/macos/discord.webp"))
      .toExist();

    for (const name of [
      "Discord",
      "Telegram",
      "Slack",
      "WhatsApp",
      "iMessage",
    ]) {
      scene.expect(HtmlLocator.role("heading", { name, level: 2 })).toExist();
    }

    // Hosted cards link to the bots; the internal one stays in the app.
    scene
      .expect(HtmlLocator.role("link", { name: "Add to Server" }))
      .toHaveAttribute("href", "https://heygaia.io/discord-bot");
    scene
      .expect(HtmlLocator.role("link", { name: "Add to Workspace" }))
      .toHaveAttribute("href", "/slack-bot");
    scene
      .expect(HtmlLocator.role("link", { name: "Connect Your Number" }))
      .toHaveAttribute("href", "/settings/linked-accounts");

    // No setup command on a hosted deployment.
    scene
      .expect(Locator.text("Not set up on this instance. On the server, run:"))
      .toHaveCount(0);

    for (const title of ["Link your account", "Commands", "Questions"]) {
      scene
        .expect(HtmlLocator.role("heading", { name: title, level: 2 }))
        .toExist();
    }
    scene
      .expect(
        HtmlLocator.role("link", {
          name: "What GAIA can do on WhatsApp, Telegram and iMessage",
        }),
      )
      .toHaveAttribute("href", "/ai-assistant-whatsapp-telegram-imessage");

    // The guide appends the GAIA Pro sentence on a hosted deployment.
    scene
      .expect(Locator.text("Chatting through the bots needs GAIA Pro."))
      .toExist();
  }),
);

it.effect("bots: a self-hosted card offers the command that adds its bot", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(BotsPageNoDeps, {
      ...BOTS_PROPS,
      hosted: false,
      bots: [
        {
          id: "telegram",
          icon: "/images/icons/macos/telegram.webp",
          name: "Telegram",
          description:
            "Chat with your GAIA from Telegram, one-on-one with your instance's bot.",
          reach: "Private chats, plus @mentions in groups.",
          secondaryAction: {
            label: "Read the Docs",
            href: "https://docs.heygaia.io/self-hosting/bots",
            external: true,
          },
          setupCommand: "gaia bots add telegram",
        },
      ],
    });

    scene
      .expect(Locator.text("Not set up on this instance. On the server, run:"))
      .toExist();
    scene.expect(Locator.text("gaia bots add telegram")).toExist();
    scene
      .expect(Locator.text("Chatting through the bots needs GAIA Pro."))
      .toHaveCount(0);
  }),
);

// ---------------------------------------------------------------------------
// /payment/success
// ---------------------------------------------------------------------------

it("payment: verification keeps React's retry schedule", () => {
  const delays = retryDelays(5 * 60_000);

  // 2.5s, 4s, 5.5s, each a step longer, then clipped to fill the budget.
  assert.deepStrictEqual(delays.slice(0, 3), [2_500, 4_000, 5_500]);
  assert.strictEqual(
    delays.reduce((total, delay) => total + delay, 0),
    5 * 60_000,
  );
});

it.effect("payment: the verifying card while Dodo is checked", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PaymentSuccessPageNoDeps, {
      subscriptionId: null,
    });
    scene.given(
      { status: "verifying", errorMessage: null },
      {
        subscription: NO_SUBSCRIPTION,
        user: PAYMENT_USER,
      },
    );
    scene.expectMount(VerifyOnMount());

    scene
      .expect(
        Locator.attr(
          "class",
          "relative flex min-h-screen items-center justify-center px-4 pt-24 pb-16",
        ),
      )
      .toExist();
    scene
      .expect(Locator.attr("src", "/images/wallpapers/bands_gradient_1.webp"))
      .toHaveAttribute("width", "1536");
    scene
      .expect(
        Locator.attr(
          "class",
          "rounded-3xl bg-zinc-900/60 p-8 text-center backdrop-blur-2xl",
        ),
      )
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", { name: "Verifying payment", level: 1 }),
      )
      .toExist();
    scene
      .expect(
        Locator.text("Hang tight while we confirm your payment with Dodo."),
      )
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "absolute w-full h-full rounded-full border-3 border-b-primary animate-spinner-ease-spin border-solid border-t-transparent border-l-transparent border-r-transparent",
        ),
      )
      .toExist();
  }),
);

it.effect("payment: a confirmed payment offers the chat link", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(PaymentSuccessPageNoDeps, {
      subscriptionId: null,
    });
    story.keepPending("subscription");
    story.keepPending("user");

    story.send(PaymentMessage.Verified());

    assert.strictEqual(story.model.status, "success");

    const scene = yield* HtmlScene.make(PaymentSuccessPageNoDeps, {
      subscriptionId: null,
    });
    scene.given(
      { status: "success", errorMessage: null },
      {
        subscription: NO_SUBSCRIPTION,
        user: PAYMENT_USER,
      },
    );
    scene.expectMount(VerifyOnMount());

    scene
      .expect(
        HtmlLocator.role("heading", { name: "Welcome to GAIA", level: 1 }),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("link", { name: /Continue to chat/ }))
      .toHaveAttribute("href", "/c");
  }),
);

it.effect("payment: a confirmed subscription prints the receipt", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PaymentSuccessPageNoDeps, {
      subscriptionId: "sub_1",
    });
    scene.given(
      { status: "success", errorMessage: null },
      {
        subscription: {
          current_plan: null,
          is_subscribed: true,
          subscription: {
            dodo_subscription_id: "sub_fixture_0001",
            recurring_pre_tax_amount: 3000,
            currency: "USD",
            next_billing_date: "2027-12-01T00:00:00.000Z",
            previous_billing_date: "2026-12-01T00:00:00.000Z",
            quantity: 1,
          },
        },
        user: PAYMENT_USER,
      },
    );
    scene.expectMount(VerifyOnMount());

    scene
      .expect(
        HtmlLocator.role("heading", { name: "Welcome to GAIA", level: 1 }),
      )
      .toExist();
    scene
      .expect(Locator.attr("aria-label", "Receipt printer"))
      .toHaveAttribute("data-stage", "complete");
    scene.expect(Locator.text("Order complete")).toExist();
    scene.expect(Locator.text("$30.00")).toExist();
    scene.expect(Locator.text("sub_fixture_0001")).toExist();
    scene.expect(Locator.text("Dec 1, 2026")).toExist();
    scene.expect(Locator.text("Dec 1, 2027")).toExist();
  }),
);

it.effect("payment: an unfinished onboarding sends the buyer to it", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PaymentSuccessPageNoDeps, {
      subscriptionId: null,
    });
    scene.given(
      { status: "success", errorMessage: null },
      {
        subscription: NO_SUBSCRIPTION,
        user: { ...PAYMENT_USER, onboarding: { completed: false } },
      },
    );
    scene.expectMount(VerifyOnMount());

    scene
      .expect(HtmlLocator.role("link", { name: /Continue to chat/ }))
      .toHaveAttribute("href", "/onboarding");
  }),
);

it.effect(
  "payment: a failed verification names the reason and offers a retry",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(PaymentSuccessPageNoDeps, {
        subscriptionId: "sub_1",
      });
      scene.given(
        {
          status: "error",
          errorMessage:
            "We couldn't verify your payment. Please try checking out again.",
        },
        { subscription: NO_SUBSCRIPTION, user: PAYMENT_USER },
      );
      scene.expectMount(VerifyOnMount());

      scene
        .expect(
          HtmlLocator.role("heading", {
            name: "Payment not completed",
            level: 1,
          }),
        )
        .toExist();
      scene
        .expect(
          Locator.text(
            "We couldn't verify your payment. Please try checking out again.",
          ),
        )
        .toExist();
      scene
        .expect(
          Locator.attr(
            "class",
            "mx-auto mb-5 flex size-16 items-center justify-center rounded-full bg-red-500/15",
          ),
        )
        .toExist();
      scene
        .expect(HtmlLocator.role("link", { name: /Try again/ }))
        .toHaveAttribute("href", "/pricing");
      scene
        .expect(HtmlLocator.role("link", { name: "Back to pricing" }))
        .toHaveAttribute("href", "/pricing");
    }),
);
