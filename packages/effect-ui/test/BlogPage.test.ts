import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  BlogMessage,
  BlogPageNoDeps,
  type BlogPost,
} from "../src/pages/marketing/BlogPage";

/**
 * `/blog` reads its posts from props, so the tests pin the resting tree the
 * pixel gate compares: the hero, the derived category chips, the featured and
 * standard card grids, the author avatars and the optional image block. Then
 * they drive the two live controls — the category chips and the search field —
 * through to the filtered lists and the empty state.
 */

const author = (name: string): BlogPost["authors"][number] => ({
  name,
  role: "Founder",
  avatar: `https://example.com/${name}.png`,
});

const post = (overrides: Partial<BlogPost> & { slug: string }): BlogPost => {
  const { slug, ...rest } = overrides;

  return {
    slug,
    title: `Title ${slug}`,
    date: "2025-06-01",
    category: "Engineering",
    image: `/images/blog/${slug}.webp`,
    imageWidth: 1600,
    imageHeight: 900,
    featured: false,
    authors: [author("Ada Lovelace")],
    ...rest,
  };
};

/** Featured first, then newest, as `getAllBlogPosts` returns them. */
const posts: readonly BlogPost[] = [
  post({
    slug: "how-tool-calling-works",
    title: "How tool calling works",
    date: "2025-02-15",
    category: "Tech",
    featured: true,
    authors: [author("Ada Lovelace"), author("Grace Hopper")],
  }),
  post({
    slug: "why-open-source",
    title: "Why Open Source?",
    date: "2025-11-02",
    category: "Values",
    featured: true,
  }),
  post({ slug: "monorepo", title: "One repo, many apps", date: "2025-12-14" }),
  post({ slug: "desktop", title: "The desktop app", date: "2025-12-04" }),
  post({
    slug: "tool-calling-under-the-hood",
    title: "Tool calling under the hood",
    date: "2025-11-14",
  }),
  post({
    slug: "public-beta",
    title: "Public beta",
    date: "2025-08-02",
    category: "Product",
    authors: [author("Ada Lovelace"), author("Grace Hopper")],
  }),
  post({
    slug: "guides-post",
    title: "A practical guide",
    date: "2025-07-07",
    category: "Guides",
    authors: [
      author("Ada Lovelace"),
      author("Grace Hopper"),
      author("Alan Turing"),
      author("Katherine Johnson"),
    ],
  }),
  post({
    slug: "second-tech",
    title: "Second tech post",
    date: "2025-06-06",
    category: "Tech",
  }),
  post({
    slug: "culture-post",
    title: "How we work",
    date: "2025-05-05",
    category: "Culture",
    image: "",
  }),
];

const FILTER_CHIP_DEFAULT =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-transparent text-default-foreground cursor-pointer";
const FILTER_CHIP_SELECTED =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-transparent text-primary cursor-pointer";
const CHIP_ROW = "flex flex-wrap";
const GRID = "grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3";
const EMPTY_CLASS =
  "flex h-full items-center justify-center py-12 text-center text-zinc-400";

const SEARCH = HtmlLocator.placeholder("Search posts...");
const formatDate = (date: string) =>
  new Date(date).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });

it.effect(
  "the page starts on All with an empty search and asks for nothing",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(BlogPageNoDeps, { posts });

      assert.deepStrictEqual(story.model, {
        selectedCategory: "All",
        searchQuery: "",
      });
      assert.deepStrictEqual(story.queryInfo, []);
    }),
);

it.effect("resting render: the hero, filters and both card grids", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(BlogPageNoDeps, { posts });

    scene
      .expect(
        Locator.attr(
          "class",
          "flex min-h-screen w-full justify-center px-4 py-28 sm:px-6 lg:px-8",
        ),
      )
      .toExist();
    scene
      .expect(Locator.attr("class", "w-full max-w-(--breakpoint-lg) space-y-2"))
      .toExist();

    scene
      .expect(HtmlLocator.role("heading", { name: "Blog", level: 1 }))
      .toHaveAttribute("class", "font-serif text-4xl sm:text-6xl");
    scene
      .expect(
        Locator.text(
          "The GAIA blog is where the team writes about what we build and why.",
        ),
      )
      .toExist();

    // Five most-used categories after "All": Engineering (3), Tech (2), then
    // the three single-post categories in first-appearance order. Culture is
    // the sixth and is dropped.
    const inChips = (category: string) =>
      Locator.inside(Locator.attr("class", CHIP_ROW), Locator.text(category));
    for (const category of [
      "All",
      "Engineering",
      "Tech",
      "Values",
      "Product",
      "Guides",
    ]) {
      scene.expect(inChips(category)).toExist();
    }
    scene.expect(Locator.attr("class", FILTER_CHIP_SELECTED)).toHaveCount(1);
    scene.expect(Locator.attr("class", FILTER_CHIP_DEFAULT)).toHaveCount(5);
    scene.expect(inChips("Culture")).toHaveCount(0);

    scene
      .expect(
        Locator.attr(
          "class",
          "mb-5 flex flex-col gap-4 md:flex-row md:items-center md:justify-between",
        ),
      )
      .toExist();
    scene.expect(Locator.attr("class", "space-y-6")).toExist();
    scene
      .expect(Locator.attr("class", "grid grid-cols-1 gap-6 md:grid-cols-2"))
      .toExist();
    scene.expect(Locator.attr("class", GRID)).toExist();

    // Two featured cards and seven standard cards, each an anchor to its post.
    scene.expect(Locator.tag("a")).toHaveCount(posts.length);
    scene.expect(Locator.tag("h2")).toHaveCount(posts.length);
    scene.expect(Locator.text("Featured", { exact: true })).toHaveCount(2);

    scene
      .expect(Locator.attr("href", "/blog/how-tool-calling-works"))
      .toExist();
    scene.expect(Locator.attr("href", "/blog/culture-post")).toExist();
    scene.expect(Locator.text("One repo, many apps")).toExist();
  }),
);

it.effect("resting render: the card image, grain and featured chip", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(BlogPageNoDeps, { posts });

    const image = scene.expect(Locator.attr("alt", "How tool calling works"));
    image.toHaveAttribute("src", "/images/blog/how-tool-calling-works.webp");
    image.toHaveAttribute("width", "1600");
    image.toHaveAttribute("height", "900");
    image.toHaveAttribute(
      "sizes",
      "(min-width: 1024px) 33vw, (min-width: 640px) 50vw, 100vw",
    );
    image.toHaveAttribute(
      "class",
      "absolute inset-0 h-full w-full rounded-2xl object-cover",
    );

    // 8 of the 9 posts carry an image; the culture post renders no image box.
    scene
      .expect(
        Locator.attr(
          "class",
          "pointer-events-none absolute inset-0 opacity-[0.24] rounded-2xl",
        ),
      )
      .toHaveCount(8);
    scene.expect(Locator.attr("aria-hidden", "true")).toHaveCount(8);
    scene.expect(Locator.attr("alt", "How we work")).toHaveCount(0);
  }),
);

it.effect("resting render: author avatars and the small card's overflow", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(BlogPageNoDeps, { posts });

    // Featured cards show every author; small cards cap at three and count the
    // rest. Ada appears on all nine cards, Grace on the two-author cards.
    const ada = scene.expect(
      Locator.inside(
        Locator.attr("href", "/blog/how-tool-calling-works"),
        Locator.attr("alt", "Ada Lovelace, Founder"),
      ),
    );
    ada.toHaveAttribute("width", "32");
    ada.toHaveAttribute("height", "32");
    ada.toHaveAttribute("data-loaded", "true");

    scene
      .expect(Locator.attr("alt", "Katherine Johnson, Founder"))
      .toHaveCount(0);
    scene.expect(Locator.text("+1")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "flex h-6 w-6 items-center justify-center rounded-full border-2 border-zinc-700 bg-zinc-700 text-xs text-zinc-300",
        ),
      )
      .toHaveCount(1);

    // The large cards' avatars are h-8 w-8; the small cards' are h-6 w-6.
    scene
      .expect(
        Locator.attr(
          "class",
          "flex relative justify-center items-center box-border overflow-hidden align-middle z-0 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny bg-default text-default-foreground rounded-full h-8 w-8 cursor-help border-2 border-zinc-700",
        ),
      )
      .toHaveCount(3);
    scene
      .expect(
        Locator.attr(
          "class",
          "flex relative justify-center items-center box-border overflow-hidden align-middle z-0 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny bg-default text-default-foreground rounded-full h-6 w-6 cursor-help border-2 border-zinc-700",
        ),
      )
      .toHaveCount(10);
  }),
);

it.effect(
  "resting render: the category and date labels keep their classes",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(BlogPageNoDeps, { posts });

      scene
        .expect(
          Locator.attr(
            "class",
            "text-xs text-foreground-500 group-hover:text-foreground",
          ),
        )
        .toHaveCount(posts.length);
      scene
        .expect(
          Locator.attr(
            "class",
            "text-xs text-foreground-300 group-hover:text-foreground-500",
          ),
        )
        .toHaveCount(posts.length);
      scene.expect(Locator.text(formatDate("2025-12-14"))).toHaveCount(1);
    }),
);

it.effect("the search field starts empty with a placeholder and a glyph", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(BlogPageNoDeps, { posts });

    scene.expect(SEARCH).toHaveValue("");
    scene.expect(SEARCH).toHaveAttribute("type", "text");
    scene.expect(SEARCH).toHaveAccessibleName("Search posts...");
    scene.expect(SEARCH).toHaveAttribute("data-has-start-content", "true");
    scene.expect(Locator.attr("class", "size-5 text-default-400")).toExist();
  }),
);

it.effect("a category chip narrows the list and the chips restyle", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(BlogPageNoDeps, { posts });

    scene.click(
      Locator.inside(
        Locator.attr("class", CHIP_ROW),
        Locator.text("Engineering"),
      ),
    );

    scene.expect(Locator.tag("a")).toHaveCount(3);
    scene.expect(Locator.attr("href", "/blog/monorepo")).toExist();
    scene.expect(Locator.attr("href", "/blog/desktop")).toExist();
    scene
      .expect(Locator.attr("href", "/blog/tool-calling-under-the-hood"))
      .toExist();
    scene.expect(Locator.attr("href", "/blog/why-open-source")).toHaveCount(0);
    // Engineering has no featured post, so only the standard grid remains.
    scene
      .expect(Locator.attr("class", "grid grid-cols-1 gap-6 md:grid-cols-2"))
      .toHaveCount(0);
    scene.expect(Locator.attr("class", GRID)).toExist();

    scene.expect(Locator.attr("class", FILTER_CHIP_SELECTED)).toHaveCount(1);
    scene.expect(Locator.attr("class", FILTER_CHIP_DEFAULT)).toHaveCount(5);

    // Returning to All restores the featured grid and the full list.
    scene.click(
      Locator.inside(Locator.attr("class", CHIP_ROW), Locator.text("All")),
    );
    scene.expect(Locator.tag("a")).toHaveCount(posts.length);
  }),
);

it.effect("searching matches title, category and author, then empties", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(BlogPageNoDeps, { posts });

    scene.type(SEARCH, "repo");
    scene.expect(SEARCH).toHaveValue("repo");
    scene.expect(Locator.tag("a")).toHaveCount(1);
    scene.expect(Locator.text("One repo, many apps")).toExist();

    scene.type(SEARCH, "engineering");
    scene.expect(Locator.tag("a")).toHaveCount(3);

    // Matches every author, including the one a small card caps off its row.
    scene.type(SEARCH, "grace");
    scene.expect(Locator.tag("a")).toHaveCount(3);

    scene.type(SEARCH, "zzz");
    scene
      .expect(Locator.attr("class", EMPTY_CLASS))
      .toHaveText("No posts found matching your filters.");
    scene.expect(Locator.tag("a")).toHaveCount(0);

    scene.type(SEARCH, "");
    scene.expect(Locator.tag("a")).toHaveCount(posts.length);
  }),
);

it.effect("the category and search messages update the model only", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(BlogPageNoDeps, { posts });

    story.send(BlogMessage.SelectedCategory({ category: "Tech" }));
    assert.strictEqual(story.model.selectedCategory, "Tech");

    story.send(BlogMessage.UpdatedSearch({ value: "second" }));
    assert.strictEqual(story.model.searchQuery, "second");
    story.expectNone();
  }),
);
