import { Component } from "@effect/ui";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  LiveViewMessage,
  LiveViewPageNoDeps,
  PostLiveDecision,
  WatchLiveBrowser,
} from "../src/pages/live/LiveViewPage";
import {
  BlogCreateMessage,
  BlogCreatePageNoDeps,
  ListTeamMembers,
  slugFromTitle,
} from "../src/pages/marketing/BlogCreatePage";
import {
  CompareCategoryPageNoDeps,
  type CompareCategoryProps,
} from "../src/pages/marketing/CompareCategoryPage";
import {
  MarketplaceDirectoryPageNoDeps,
  type MarketplaceDirectoryPageProps,
} from "../src/pages/marketing/MarketplaceDirectoryPage";
import { NotifyToast } from "../src/services/Toast";

/**
 * The listing routes ported after the hubs: a comparison category, a later
 * marketplace directory page, the create-post form and the live browser view.
 * Each test pins the resting DOM the pixel gate compares, plus the one
 * interaction that page owns.
 */

// ---------------------------------------------------------------------------
// /compare/category/[category]
// ---------------------------------------------------------------------------

const categoryProps: CompareCategoryProps = {
  title: "AI Assistants Comparisons",
  subtitle:
    "How GAIA compares with 2 AI Assistants tools, head to head, so you can see where each one fits.",
  breadcrumbs: [
    { label: "Home", href: "/" },
    { label: "Comparisons", href: "/compare" },
    { label: "AI Assistants" },
  ],
  comparisons: [
    {
      slug: "chatgpt",
      name: "ChatGPT",
      title: "GAIA vs ChatGPT",
      tagline: "Conversational AI chatbot by OpenAI",
      description:
        "ChatGPT is a general-purpose conversational AI that answers questions.",
      domain: "chat.openai.com",
    },
    {
      slug: "claude",
      name: "Claude",
      title: "GAIA vs Claude",
      tagline: "Long documents, or a long to-do list?",
      description: "Claude is a careful reader; GAIA files the follow-ups.",
      domain: "claude.ai",
    },
  ],
};

it.effect("compare category: breadcrumbs, header and cards render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      CompareCategoryPageNoDeps,
      categoryProps,
    );

    scene
      .expect(Locator.attr("class", "mx-auto max-w-5xl px-6 pt-36 pb-24"))
      .toExist();
    scene
      .expect(Locator.attr("class", "mb-8"))
      .toHaveAttribute("aria-label", "Breadcrumbs");

    // The trail links Home and the hub, and marks the category current.
    scene.expect(Locator.attr("href", "/")).toExist();
    scene.expect(Locator.attr("href", "/compare")).toExist();
    scene
      .expect(Locator.attr("aria-current", "page"))
      .toHaveText("AI Assistants");

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: categoryProps.title,
          level: 1,
        }),
      )
      .toExist();
    scene.expect(Locator.text(categoryProps.subtitle)).toExist();
    scene.expect(Locator.text("GAIA vs ChatGPT")).toExist();
    scene.expect(Locator.attr("href", "/compare/chatgpt")).toExist();
    scene.expect(Locator.attr("href", "/compare/claude")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "group flex flex-col gap-3 rounded-3xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50",
        ),
      )
      .toHaveCount(2);
    scene
      .expect(Locator.attr("src", "/images/logos/macos.webp"))
      .toHaveCount(2);
    scene
      .expect(
        Locator.attr(
          "src",
          "https://www.google.com/s2/favicons?domain=chat.openai.com&sz=128",
        ),
      )
      .toExist();
  }),
);

// ---------------------------------------------------------------------------
// /marketplace/page/[page]
// ---------------------------------------------------------------------------

const directoryProps: MarketplaceDirectoryPageProps = {
  page: 2,
  totalPages: 2,
  sections: [
    {
      id: "directory-community",
      label: "Community",
      items: [
        { slug: "adspo-mcp-other", name: "Adspo" },
        { slug: "granola-mcp-productivity", name: "Granola" },
      ],
    },
  ],
};

it.effect("marketplace page: the directory and its pager render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(
      MarketplaceDirectoryPageNoDeps,
      directoryProps,
    );

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Integration Marketplace",
          level: 1,
        }),
      )
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", { name: "All integrations", level: 2 }),
      )
      .toExist();
    scene.expect(Locator.attr("class", "mt-24")).toExist();
    scene.expect(Locator.attr("id", "directory-community")).toExist();
    scene.expect(Locator.text("Community", { exact: true })).toExist();
    scene
      .expect(Locator.attr("href", "/marketplace/granola-mcp-productivity"))
      .toExist();

    // Page 2 links back to the hub and marks itself current.
    scene
      .expect(Locator.attr("aria-label", "Integration directory pages"))
      .toExist();
    scene
      .expect(Locator.attr("aria-label", "Integration directory, page 1"))
      .toExist();
    scene
      .expect(Locator.attr("href", "/marketplace"))
      .toHaveAttribute("aria-label", "Integration directory, page 1");
    scene.expect(Locator.attr("aria-current", "page")).toHaveText("2");
  }),
);

// ---------------------------------------------------------------------------
// /blog/create
// ---------------------------------------------------------------------------

const today = (): string => new Date().toISOString().split("T")[0] ?? "";

const TITLE = HtmlLocator.placeholder("Enter blog post title");
const SLUG = HtmlLocator.placeholder("auto-generated-from-title");
const CONTENT = HtmlLocator.placeholder(
  "Write your blog post content in Markdown...",
);

it.effect("blog create: the resting form and its sample preview render", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(BlogCreatePageNoDeps, {});
    // The author roster load fails in the fixture-free scene, as it does on
    // the route (there is no /team endpoint yet).
    scene.resolve(ListTeamMembers, BlogCreateMessage.FailedLoadTeamMembers());
    scene.resolve(NotifyToast, Component.noop);

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Create New Blog Post",
          level: 1,
        }),
      )
      .toExist();
    scene
      .expect(
        Locator.text("Write and publish a new blog post for your audience"),
      )
      .toExist();

    // The five fields, with the date defaulted and the sample content loaded.
    scene.expect(Locator.text("Title")).toExist();
    scene.expect(Locator.text("Slug")).toExist();
    scene.expect(Locator.text("Category")).toExist();
    scene.expect(Locator.text("Date")).toExist();
    scene.expect(Locator.attr("id", "blog-date")).toHaveValue(today());
    scene
      .expect(Locator.attr("id", "blog-date"))
      .toHaveAttribute("data-filled", "true");
    scene.expect(CONTENT).toExist();
    scene
      .expect(Locator.attr("id", "textarea-blogpost"))
      .toHaveAttribute("data-hide-scroll", "true");

    // The closed author autocomplete and the upload dropzone.
    scene.expect(Locator.attr("id", "blog-author-autocomplete")).toExist();
    scene
      .expect(Locator.attr("placeholder", "Search and select authors"))
      .toExist();
    scene.expect(Locator.text("Click to upload image")).toExist();
    scene.expect(Locator.text("PNG, JPG, WebP or GIF up to 10MB")).toExist();

    // The preview renders the sample markdown through the card's overrides.
    scene
      .expect(Locator.attr("class", "mb-3 text-xl font-bold text-foreground"))
      .toHaveText("Welcome to our blog");
    scene
      .expect(
        Locator.attr(
          "class",
          "mt-4 mb-2 text-lg font-semibold text-foreground",
        ),
      )
      .toHaveText("Features");
    scene
      .expect(
        Locator.attr(
          "class",
          "mt-3 mb-2 text-base font-semibold text-foreground",
        ),
      )
      .toHaveText("Code Example");
    scene.expect(Locator.attr("class", "hljs-keyword")).toHaveCount(2);
    scene
      .expect(Locator.attr("class", "hljs-title function_"))
      .toHaveText("greet");
    scene.expect(Locator.attr("class", "hljs-params")).toHaveText("name");
    scene
      .expect(Locator.attr("class", "hljs-subst"))
      .toHaveText(`$${"{name}"}`);

    scene.expect(HtmlLocator.role("button", { name: "Cancel" })).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Create Blog Post" }))
      .toExist();
  }),
);

it.effect("blog create: a title writes the slug and the preview follows", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(BlogCreatePageNoDeps, {});
    scene.resolve(ListTeamMembers, BlogCreateMessage.FailedLoadTeamMembers());
    scene.resolve(NotifyToast, Component.noop);

    scene.type(TITLE, "Hello, World!");
    scene.expect(SLUG).toHaveValue("hello-world");
    // Both the field and the preview title show it; the field's value is not text.
    scene.expect(Locator.text("Hello, World!")).toHaveCount(1);

    scene.type(CONTENT, "# Hi there\n\nA short post.");
    scene
      .expect(Locator.attr("class", "mb-3 text-xl font-bold text-foreground"))
      .toHaveText("Hi there");
    scene.expect(Locator.text("Welcome to our blog")).toBeAbsent();
    scene.expect(Locator.text("A short post.")).toExist();
  }),
);

it("blog create: slug generation matches the route's effect", () => {
  assert.strictEqual(
    slugFromTitle("Posts, Notes & Ideas!"),
    "posts-notes-ideas",
  );
  assert.strictEqual(slugFromTitle("2026 Roadmap"), "2026-roadmap");
});

// ---------------------------------------------------------------------------
// /live/[code]
// ---------------------------------------------------------------------------

const liveProps = {
  socketUrl: "ws://localhost:8740/live/sample-code",
  decisionUrl: "http://localhost:8740/live/sample-code/decision",
  hasToken: false,
};

it.effect(
  "live: the connecting screen, canvas and handoff choices render",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(LiveViewPageNoDeps, liveProps);
      scene.expectMount(WatchLiveBrowser({ socketUrl: liveProps.socketUrl }));

      scene
        .expect(
          Locator.attr(
            "class",
            "flex h-dvh flex-col bg-zinc-950 text-zinc-200",
          ),
        )
        .toExist();
      scene
        .expect(Locator.attr("src", "/brand/gaia_wordmark_white.png"))
        .toExist();
      // The header and the screen both say it is still connecting.
      scene.expect(Locator.text("Connecting…")).toHaveCount(2);
      scene
        .expect(Locator.attr("class", "size-2 rounded-full bg-amber-500"))
        .toExist();
      scene.expect(Locator.tag("canvas")).toHaveAttribute("width", "1280");
      scene.expect(Locator.tag("canvas")).toHaveAttribute("height", "800");
      scene.expect(HtmlLocator.role("button", { name: "I’m done" })).toExist();
      scene.expect(HtmlLocator.role("button", { name: "Stop task" })).toExist();
    }),
);

it.effect("live: a token hides the handoff choices", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LiveViewPageNoDeps, {
      ...liveProps,
      hasToken: true,
    });
    scene.expectMount(WatchLiveBrowser({ socketUrl: liveProps.socketUrl }));

    scene.expect(HtmlLocator.role("button", { name: "I’m done" })).toBeAbsent();
    scene
      .expect(HtmlLocator.role("button", { name: "Stop task" }))
      .toBeAbsent();
  }),
);

it.effect("live: frames flip the status to live and back to ended", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LiveViewPageNoDeps, liveProps);
    const mount = WatchLiveBrowser({ socketUrl: liveProps.socketUrl });
    scene.expectMount(mount);

    scene.mounted(mount, "live");
    scene.expect(Locator.text("Live, you're in control")).toExist();
    scene
      .expect(Locator.attr("class", "size-2 rounded-full bg-emerald-500"))
      .toExist();
    scene.expect(Locator.text("Connecting…")).toBeAbsent();

    scene.mounted(mount, "closed");
    scene.expect(Locator.text("Session ended")).toExist();
    scene.expect(Locator.text("This browser session has ended")).toExist();
    scene
      .expect(Locator.attr("class", "size-2 rounded-full bg-red-500"))
      .toExist();
    // React withdraws the handoff choices once the session is gone.
    scene.expect(HtmlLocator.role("button", { name: "I’m done" })).toBeAbsent();
  }),
);

it.effect("live: a decision posts and shows the server's answer", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LiveViewPageNoDeps, liveProps);
    scene.expectMount(WatchLiveBrowser({ socketUrl: liveProps.socketUrl }));

    scene.click(HtmlLocator.role("button", { name: "I’m done" })).expectExact(
      PostLiveDecision.make({
        url: liveProps.decisionUrl,
        decision: "continue",
      }),
    );
    scene.expect(Locator.text("Continuing…")).toExist();

    scene.resolve(
      PostLiveDecision,
      LiveViewMessage.SettledDecision({ status: "completed" }),
    );
    scene.expect(Locator.text("Done, resuming the task.")).toExist();
    scene.expect(HtmlLocator.role("button", { name: "I’m done" })).toBeAbsent();
  }),
);

it.effect("live: a failed decision leaves the choice open", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LiveViewPageNoDeps, liveProps);
    scene.expectMount(WatchLiveBrowser({ socketUrl: liveProps.socketUrl }));

    scene.click(HtmlLocator.role("button", { name: "Stop task" })).expectExact(
      PostLiveDecision.make({
        url: liveProps.decisionUrl,
        decision: "cancel",
      }),
    );
    scene.resolve(
      PostLiveDecision,
      LiveViewMessage.FailedDecision({ decision: "cancel" }),
    );
    scene.expect(HtmlLocator.role("button", { name: "Stop task" })).toExist();
  }),
);
