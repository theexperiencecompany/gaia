import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

/**
 * `/blog`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/blog/page.tsx` and its children:
 * `apps/web/src/features/blog/components/BlogList.tsx`, `BlogFilters.tsx`,
 * `BlogCard.tsx`, `AuthorTooltip.tsx` (the resting avatar only) and
 * `GrainOverlay.tsx`.
 *
 * The React page loads posts on the server, so the branch hands the same
 * metadata over as props: no query, and the two branches cannot drift. The
 * card image's intrinsic size comes from the route too, because
 * `getImageDimensions` reads the web app's generated dimension map.
 *
 * Every HeroUI class is `@heroui/theme`'s resolved output for the call site's
 * props: the featured `Chip` (flat/primary/sm), the filter `Chip`s
 * (light/default|primary/lg) and the search `Input` (flat/default/md/full).
 * The category filter and the search field are live; the author tooltip's
 * content and `next/image`'s optimizer are not ported, which the route report
 * lists.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width`,
 * `height`, `sizes` and classes; `next/link` becomes the `<a href>` it renders.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const BlogAuthorSchema = Schema.Struct({
  name: Schema.String,
  role: Schema.String,
  avatar: Schema.String,
});

const BlogPostSchema = Schema.Struct({
  slug: Schema.String,
  title: Schema.String,
  /** The frontmatter date string, formatted by the card as React formats it. */
  date: Schema.String,
  category: Schema.String,
  image: Schema.String,
  /** `getImageDimensions(image)`, resolved on the route. */
  imageWidth: Schema.Number,
  imageHeight: Schema.Number,
  featured: Schema.Boolean,
  authors: Schema.Array(BlogAuthorSchema),
});

const BlogProps = Schema.Struct({
  /** `getAllBlogPosts()`'s order: featured first, then newest. */
  posts: Schema.Array(BlogPostSchema),
});

export type BlogAuthor = typeof BlogAuthorSchema.Type;
export type BlogPost = typeof BlogPostSchema.Type;
export type BlogProps = typeof BlogProps.Type;

const BlogModel = Schema.Struct({
  selectedCategory: Schema.String,
  searchQuery: Schema.String,
});

export type BlogModel = typeof BlogModel.Type;

export const BlogMessage = UiSchema.TaggedEnum({
  SelectedCategory: { category: Schema.String },
  UpdatedSearch: { value: Schema.String },
});

type BlogH = H<typeof BlogMessage.Type>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const PAGE =
  "flex min-h-screen w-full justify-center px-4 py-28 sm:px-6 lg:px-8";
const INNER = "w-full max-w-(--breakpoint-lg) space-y-2";
const HEADING = "font-serif text-4xl sm:text-6xl";
const INTRO = "max-w-2xl text-base leading-relaxed text-zinc-400";
const INTRO_COPY =
  "The GAIA blog is where the team writes about what we build and why. Posts cover product releases, engineering decisions, and practical guides to AI assistants, automation, email, calendars, and tasks. Some entries announce a new feature; others explain how it works, the tradeoffs behind it, and what it changes in a working day. Use the category filters to narrow the list by topic, or start with the featured posts if you are new. Every post is dated, so you can tell what is current. The archive goes back to early 2025, so older posts also show how the product and its thinking have changed. Read it to follow the product's direction, not just its changelog.";

const FILTERS =
  "mb-5 flex flex-col gap-4 md:flex-row md:items-center md:justify-between";
const CHIP_ROW = "flex flex-wrap";

// `chip({ variant: "flat", color: "primary", size: "sm" })` with the call
// site's "absolute top-3 right-3 text-primary"; tailwind-merge drops the base
// `relative` and replaces `text-primary-600` with the call site's `text-primary`.
const FEATURED_CHIP =
  "max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-primary/20 absolute top-3 right-3 text-primary";

// `chip({ variant: "light", color: "default"|"primary", size: "lg" })` plus
// the call site's "cursor-pointer".
const FILTER_CHIP =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-transparent text-default-foreground cursor-pointer";
const FILTER_CHIP_SELECTED =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-transparent text-primary cursor-pointer";

const CHIP_CONTENT = "flex-1 text-inherit font-normal px-1";
const CHIP_CONTENT_LG = "flex-1 text-inherit font-normal px-2";

// `avatar({ color: "default", radius: "full", size: "sm" })` merged with
// BlogCard's `avatarClassName` for each variant; both avatar sizes are "sm",
// so the call site's height and width are what separate them.
const AVATAR_LARGE =
  "flex relative justify-center items-center box-border overflow-hidden align-middle z-0 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny bg-default text-default-foreground rounded-full h-8 w-8 cursor-help border-2 border-zinc-700";
const AVATAR_SMALL =
  "flex relative justify-center items-center box-border overflow-hidden align-middle z-0 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny bg-default text-default-foreground rounded-full h-6 w-6 cursor-help border-2 border-zinc-700";
const AVATAR_IMG =
  "flex object-cover w-full h-full transition-opacity !duration-500 opacity-0 data-[loaded=true]:opacity-100";

// `input({ variant: "flat", color: "default", size: "md", radius: "full" })`
// for an Input with no label (HeroUI resolves labelPlacement "outside"),
// merged with the call site's "w-full max-w-sm".
const INPUT_BASE =
  "group flex flex-col data-[hidden=true]:hidden relative justify-end data-[has-label=true]:mt-[calc(var(--heroui-font-size-small)_+_10px)] w-full max-w-sm";
const INPUT_MAIN_WRAPPER = "h-full flex flex-col";
const INPUT_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent flex-row items-center shadow-xs gap-3 bg-default-100 data-[hover=true]:bg-default-200 group-data-[focus=true]:bg-default-100 h-10 min-h-10 rounded-full transition-background motion-reduce:transition-none !duration-150 px-4 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background";
const INPUT_INNER_WRAPPER = "inline-flex w-full items-center h-full box-border";
const INPUT_FIELD =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small group-data-[has-value=true]:text-default-foreground";

// `GrainOverlay`'s tile and class, copied from `components/ui/GrainOverlay`.
export const GRAIN_TILE =
  "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160' viewBox='0 0 160 160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='1' stitchTiles='stitch'/%3E%3CfeColorMatrix type='saturate' values='0'/%3E%3C/filter%3E%3Crect width='160' height='160' filter='url(%23n)'/%3E%3C/svg%3E\")";
const GRAIN = "pointer-events-none absolute inset-0 opacity-[0.24] rounded-2xl";

const EMPTY =
  "flex h-full items-center justify-center py-12 text-center text-zinc-400";

const FEATURED_GRID = "grid grid-cols-1 gap-6 md:grid-cols-2";
const GRID = "grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3";
const CARDS = "space-y-6";

const CARD_IMAGE_WRAPPER = "relative mb-6 aspect-video";
const CARD_IMAGE = "absolute inset-0 h-full w-full rounded-2xl object-cover";
const CARD_AUTHORS = "flex items-center -space-x-2";
const CARD_AUTHOR_OVERFLOW =
  "flex h-6 w-6 items-center justify-center rounded-full border-2 border-zinc-700 bg-zinc-700 text-xs text-zinc-300";
const CARD_META = "mb-1 flex items-center gap-3";
const CARD_CATEGORY = "text-xs text-foreground-500 group-hover:text-foreground";
const CARD_DATE = "text-xs text-foreground-300 group-hover:text-foreground-500";

/**
 * `BlogCard`'s outer div. The React template emits the base `p-5` beside the
 * variant's `p-1`/`p-0` (and a trailing space); the class list is copied as-is
 * so the cascade resolves exactly as it does there.
 */
const cardClass = (isLarge: boolean) =>
  `group flex h-full flex-col overflow-hidden rounded-3xl bg-zinc-900/70 p-5 transition-all hover:bg-zinc-900 ${isLarge ? "p-1" : "p-0"} `;

const cardBodyClass = (isLarge: boolean) =>
  `${isLarge ? "space-y-3" : "space-y-2"} flex flex-1 flex-col justify-start`;

const cardTitleClass = (isLarge: boolean) =>
  `font-medium text-white transition-colors ${isLarge ? "text-lg" : "line-clamp-2 text-sm"}`;

// `SearchIcon` from gaia-icons (`@icons`), the startContent the React filter
// passes: width/height 24 at the icon's default size and `size-5` on the svg.
const SEARCH_PATH =
  "M11 2C6.02944 2 2 6.02944 2 11C2 15.9706 6.02944 20 11 20C13.125 20 15.078 19.2635 16.6177 18.0319L20.2929 21.7071C20.6834 22.0976 21.3166 22.0976 21.7071 21.7071C22.0976 21.3166 22.0976 20.6834 21.7071 20.2929L18.0319 16.6177C19.2635 15.078 20 13.125 20 11C20 6.02944 15.9706 2 11 2ZM4 11C4 7.13401 7.13401 4 11 4C14.866 4 18 7.13401 18 11C18 14.866 14.866 18 11 18C7.13401 18 4 14.866 4 11Z";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const SearchGlyph = (h: BlogH) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "24")
    .attr("height", "24")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class("size-5 text-default-400")
    .children(
      h.path
        .attr("d", SEARCH_PATH)
        .attr("fill", "currentColor")
        .attr("fill-rule", "evenodd"),
    );

/**
 * `AuthorTooltip`'s resting avatar. The React component wraps the `Avatar` in
 * a HeroUI `Tooltip`, which clones the trigger with event handlers only; no
 * attribute reaches the DOM until the tooltip opens.
 */
const AuthorAvatar = <Msg>(h: H<Msg>, author: BlogAuthor, isLarge: boolean) =>
  h.span
    .key(author.name)
    .class(isLarge ? AVATAR_LARGE : AVATAR_SMALL)
    .attr("tabindex", "-1")
    .children(
      h.img
        .attr("src", author.avatar)
        .attr(
          "alt",
          author.role === "" ? author.name : `${author.name}, ${author.role}`,
        )
        .attr("width", "32")
        .attr("height", "32")
        .attr("loading", "lazy")
        .attr("decoding", "async")
        .attr("data-loaded", "true")
        .class(AVATAR_IMG),
    );

const AuthorRow = <Msg>(h: H<Msg>, post: BlogPost, isLarge: boolean) =>
  h.div.class(CARD_AUTHORS).children(
    (isLarge ? post.authors : post.authors.slice(0, 3)).map((author) =>
      AuthorAvatar(h, author, isLarge),
    ),
    !isLarge && post.authors.length > 3
      ? h.div
          .class(CARD_AUTHOR_OVERFLOW)
          .children(`+${post.authors.length - 3}`)
      : null,
  );

/** The card image block: the image, `GrainOverlay`, then the featured chip. */
const CardImage = <Msg>(h: H<Msg>, post: BlogPost) =>
  h.div
    .class(CARD_IMAGE_WRAPPER)
    .children(
      h.img
        .attr("src", post.image)
        .attr("alt", post.title)
        .attr("width", String(post.imageWidth))
        .attr("height", String(post.imageHeight))
        .attr(
          "sizes",
          "(min-width: 1024px) 33vw, (min-width: 640px) 50vw, 100vw",
        )
        .attr("loading", "lazy")
        .attr("decoding", "async")
        .class(CARD_IMAGE),
      h.div
        .attr("aria-hidden", "true")
        .class(GRAIN)
        .style({ backgroundImage: GRAIN_TILE }),
      post.featured
        ? h.div
            .class(FEATURED_CHIP)
            .children(h.span.class(CHIP_CONTENT).children("Featured"))
        : null,
    );

/**
 * `BlogCard`, titled `h2` by default (the list page) and `h3` under a section
 * heading (the detail page's "Suggested Posts").
 */
export const BlogCard = <Msg>(
  h: H<Msg>,
  post: BlogPost,
  isLarge: boolean,
  titleTag: "h2" | "h3" = "h2",
) => {
  const title =
    titleTag === "h3"
      ? h.h3.class(cardTitleClass(isLarge)).children(post.title)
      : h.h2.class(cardTitleClass(isLarge)).children(post.title);

  return h.a
    .attr("href", `/blog/${post.slug}`)
    .class("block")
    .children(
      h.div
        .class(cardClass(isLarge))
        .children(
          post.image === "" ? null : CardImage(h, post),
          h.div
            .class(cardBodyClass(isLarge))
            .children(
              AuthorRow(h, post, isLarge),
              h.div
                .class(CARD_META)
                .children(
                  h.span.class(CARD_CATEGORY).children(post.category),
                  h.span.class(CARD_DATE).children(formatPostDate(post.date)),
                ),
              title,
            ),
        ),
    );
};

/**
 * `BlogCard`'s date label: `toLocaleDateString("en-US", { month: "short",
 * day: "numeric", year: "numeric" })`. Kept identical, so both branches read
 * the host's timezone the same way.
 */
const formatPostDate = (date: string): string =>
  new Date(date).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });

// ---------------------------------------------------------------------------
// Filters
// ---------------------------------------------------------------------------

/**
 * `BlogFilters`' category list: counts by category, five most used, "All"
 * first. The object accumulator keeps React's insertion order for ties.
 */
const categoryNames = (posts: readonly BlogPost[]): readonly string[] => {
  const counts: Record<string, number> = {};
  for (const post of posts) {
    counts[post.category] = (counts[post.category] ?? 0) + 1;
  }
  const top = Object.entries(counts)
    .sort(([, a], [, b]) => b - a)
    .slice(0, 5)
    .map(([category]) => category);
  return ["All", ...top];
};

/** `filterBlogs`: category equality, then a case-insensitive text match. */
const filterPosts = (
  posts: readonly BlogPost[],
  category: string,
  query: string,
): readonly BlogPost[] => {
  let filtered = posts;
  if (category !== "All") {
    filtered = filtered.filter((post) => post.category === category);
  }
  if (query.trim() !== "") {
    const lower = query.toLowerCase();
    filtered = filtered.filter(
      (post) =>
        post.title.toLowerCase().includes(lower) ||
        post.category.toLowerCase().includes(lower) ||
        post.authors.some((author) =>
          author.name.toLowerCase().includes(lower),
        ),
    );
  }
  return filtered;
};

const FilterChip = (h: BlogH, category: string, selected: boolean) =>
  h.div
    .key(category)
    .class(selected ? FILTER_CHIP_SELECTED : FILTER_CHIP)
    .on("click", () => BlogMessage.SelectedCategory({ category }))
    .children(h.span.class(CHIP_CONTENT_LG).children(category));

const SearchField = (h: BlogH, model: BlogModel) => {
  const filled = model.searchQuery !== "";

  return h.div
    .class(INPUT_BASE)
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-filled-within", "true")
    .attr("data-has-value", "true")
    .children(
      h.div
        .class(INPUT_MAIN_WRAPPER)
        .attr("data-slot", "main-wrapper")
        .children(
          h.div
            .class(filled ? `${INPUT_WRAPPER} is-filled` : INPUT_WRAPPER)
            .attr("data-slot", "input-wrapper")
            .style({ cursor: "text" })
            .children(
              h.div
                .class(INPUT_INNER_WRAPPER)
                .attr("data-slot", "inner-wrapper")
                .children(
                  SearchGlyph(h),
                  h.input
                    .attr("data-slot", "input")
                    .attr("data-filled", filled ? "true" : undefined)
                    .attr("data-filled-within", filled ? "true" : undefined)
                    .attr("data-has-start-content", "true")
                    .attr("type", "text")
                    .attr("aria-label", "Search posts...")
                    .attr("placeholder", "Search posts...")
                    .attr("tabindex", "0")
                    .class(filled ? `${INPUT_FIELD} is-filled` : INPUT_FIELD)
                    .value(model.searchQuery)
                    .on("input", ({ value }) =>
                      BlogMessage.UpdatedSearch({ value }),
                    ),
                ),
            ),
        ),
    );
};

// ---------------------------------------------------------------------------
// Blog list
// ---------------------------------------------------------------------------

const BlogCards = (h: BlogH, posts: readonly BlogPost[]) => {
  if (posts.length === 0) {
    return h.p.class(EMPTY).children("No posts found matching your filters.");
  }

  const featured = posts.filter((post) => post.featured);
  const rest = posts.filter((post) => !post.featured);

  return h.div
    .class(CARDS)
    .children(
      featured.length > 0
        ? h.div
            .class(FEATURED_GRID)
            .children(featured.map((post) => BlogCard(h, post, true)))
        : null,
      rest.length > 0
        ? h.div
            .class(GRID)
            .children(rest.map((post) => BlogCard(h, post, false)))
        : null,
    );
};

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const BlogPageDef = Html.component({
  name: "MarketingBlogPage",
  props: BlogProps,
  model: BlogModel,
  message: BlogMessage,
});

export const BlogPageNoDeps = BlogPageDef.make({
  init: () => ({ selectedCategory: "All", searchQuery: "" }),

  update: {
    SelectedCategory: ($, { category }) =>
      $.evolve({ selectedCategory: category }),
    UpdatedSearch: ($, { value }) => $.evolve({ searchQuery: value }),
  },

  view: (h, model) => {
    const filtered = filterPosts(
      h.props.posts,
      model.selectedCategory,
      model.searchQuery,
    );

    return h.div
      .class(PAGE)
      .children(
        h.div
          .class(INNER)
          .children(
            h.h1.class(HEADING).children("Blog"),
            h.p.class(INTRO).children(INTRO_COPY),
            h.div
              .class(FILTERS)
              .children(
                h.div
                  .class(CHIP_ROW)
                  .children(
                    categoryNames(h.props.posts).map((category) =>
                      FilterChip(
                        h,
                        category,
                        model.selectedCategory === category,
                      ),
                    ),
                  ),
                SearchField(h, model),
              ),
            BlogCards(h, filtered),
          ),
      );
  },
});

/** Nothing to provide: the page reads its posts from props. */
export const BlogPage = BlogPageNoDeps;
