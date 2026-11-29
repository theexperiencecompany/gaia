import { Command, Component, UiSchema } from "@effect/ui";
import { Html, Markdown, MarkdownParser } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Option, Schema } from "effect";
import { BlogCard, type BlogPost, GRAIN_TILE } from "./BlogPage";
import { detailGlyph } from "./detailIcons";
import { heroBreadcrumbs } from "./heroBreadcrumbs";

/**
 * `/blog/[slug]`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/blog/[slug]/page.tsx` and
 * `blog/client.tsx` plus its children: `PageBreadcrumbs`, `BlogMetadata`,
 * `AuthorTooltip` (resting avatars), `CopyLinkButton`, `MarkdownWrapper`,
 * `TableOfContents`, `parseHeadings` and the small `BlogCard` grid.
 *
 * The React route loads the post from the generated blog JSON on the server,
 * so the branch hands the same post over as props: no query, and the two
 * branches cannot drift. `suggestedPosts` is the route's
 * `circularNeighbours` slice, already carrying each card image's intrinsic
 * size; `imageDimensions` is `getImageDimensions` for every inline image the
 * markdown embeds, resolved on the route because it reads the web app's
 * generated dimension map.
 *
 * `next/image` is a plain `<img>` at the same `src`, `width`, `height`,
 * `sizes` and classes; `next/link` is the `<a href>` it renders;
 * `SearchedImageDialog` and `FinalSection` stay React in the route.
 *
 * Not ported, all listed in the route report: the markdown pipeline's
 * prism/react-syntax-highlighter output (fenced code keeps the block's
 * toolbar and line numbers but not its token colours), KaTeX, smartypants,
 * supersub, `rehypeSplitMarkdownSections`, the image dialog on inline
 * images, the Copy Link toast and the table of contents' scroll spy.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const BlogDetailAuthor = Schema.Struct({
  name: Schema.String,
  role: Schema.String,
  avatar: Schema.String,
  linkedin: Schema.optional(Schema.String),
  twitter: Schema.optional(Schema.String),
  github: Schema.optional(Schema.String),
});

const BlogDetailPost = Schema.Struct({
  slug: Schema.String,
  title: Schema.String,
  date: Schema.String,
  /** Frontmatter revision date; `formatRelativeDate`'s "(Updated ...)" label. */
  updated: Schema.optional(Schema.String),
  authors: Schema.Array(BlogDetailAuthor),
  category: Schema.String,
  image: Schema.String,
  content: Schema.String,
});

const SuggestedAuthor = Schema.Struct({
  name: Schema.String,
  role: Schema.String,
  avatar: Schema.String,
});

/** `BlogPostMeta` as `BlogCard` reads it, image intrinsic size included. */
const SuggestedPost = Schema.Struct({
  slug: Schema.String,
  title: Schema.String,
  date: Schema.String,
  category: Schema.String,
  image: Schema.String,
  imageWidth: Schema.Number,
  imageHeight: Schema.Number,
  featured: Schema.Boolean,
  authors: Schema.Array(SuggestedAuthor),
}) as unknown as Schema.Codec<BlogPost>;

const ImageSize = Schema.Struct({
  width: Schema.Number,
  height: Schema.Number,
});

const BlogDetailProps = Schema.Struct({
  /** `getBlogPost(slug)`; null is the client's own "not found" branch. */
  blog: Schema.NullOr(BlogDetailPost),
  /** The next three posts in listing order, content already stripped. */
  suggestedPosts: Schema.Array(SuggestedPost),
  /** `getImageDimensions` for the images the post's markdown embeds. */
  imageDimensions: Schema.Record(Schema.String, ImageSize),
  /** `window.location.href`'s canonical form: `siteConfig.url` + `/blog/{slug}`. */
  shareUrl: Schema.String,
});

export type BlogDetailAuthor = typeof BlogDetailAuthor.Type;
export type BlogDetailPost = typeof BlogDetailPost.Type;
export type BlogDetailProps = typeof BlogDetailProps.Type;

const BlogDetailModel = Schema.Struct({
  copied: Schema.Boolean,
  /** The heading the table of contents highlights, as a press leaves it. */
  activeHeading: Schema.String,
});

export type BlogDetailModel = typeof BlogDetailModel.Type;

export const BlogDetailMessage = UiSchema.TaggedEnum({
  PressedCopy: {},
  PressedHeading: { id: Schema.String },
  CopiedLink: {},
  CopyFailed: {},
});

type BlogDetailH = H<typeof BlogDetailMessage.Type>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const PATH = "min-h-screen w-full pt-28";
const HEADER =
  "mx-auto mb-10 flex max-w-3xl flex-col items-center space-y-10 px-5";
const HERO_WRAP = "relative w-full";
const HERO_IMAGE = "w-full rounded-2xl bg-zinc-900 object-cover";
const TITLE = "text-center text-4xl font-medium tracking-tight sm:text-5xl";

const META_AVATARS = "flex -space-x-2";
// `avatar({ size: "md" })` merged with BlogMetadata's
// "h-10 w-10 cursor-help border-2 border-background".
const AVATAR_DETAIL =
  "flex relative justify-center items-center box-border overflow-hidden align-middle z-0 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny bg-default text-default-foreground rounded-full h-10 w-10 cursor-help border-2 border-background";
const AVATAR_IMG =
  "flex object-cover w-full h-full transition-opacity !duration-500 opacity-0 data-[loaded=true]:opacity-100";
const META_DATE = "text-muted-foreground flex items-center text-sm";
const META_DATE_TEXT = "text-foreground-500";

// `Button({ variant: "light", size: "sm", radius: "sm" })`, @heroui/theme's
// resolved output for the call site.
const COPY_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 text-tiny gap-2 rounded-small [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-transparent text-default-foreground data-[hover=true]:bg-default/40";

const CONTENT_ROW = "mx-auto flex max-w-5xl justify-center gap-16 px-5";
const ARTICLE = "w-full max-w-3xl";

const TOC_NAV = "sticky top-28 w-56";
const TOC_TITLE =
  "mb-3 text-[11px] font-medium uppercase tracking-widest text-zinc-600";
const TOC_LIST = "space-y-0.5";
const tocLinkClass = (level: number, active: boolean) =>
  `block border-l py-1 text-[13px] leading-snug transition-colors duration-150 ${level <= 2 ? "pl-3" : "pl-6"} ${
    active
      ? "border-l-zinc-400 text-zinc-100"
      : "border-l-transparent text-zinc-500 hover:border-l-zinc-700 hover:text-zinc-300"
  }`;

const SUGGESTED = "mx-auto max-w-5xl px-5 my-16";
const SUGGESTED_TITLE = "mb-8 text-2xl font-medium";
const SUGGESTED_GRID = "grid grid-cols-1 gap-6 md:grid-cols-3";

const MISSING =
  "flex h-screen items-center justify-center text-medium font-medium text-foreground-500";

// `MarkdownWrapper`'s prose box, then the per-element overrides it passes to
// ReactMarkdown.
const PROSE =
  "prose dark:prose-invert max-w-none text-[17px] leading-relaxed font-light text-zinc-300";
const MD_H1 =
  "mt-14 mb-5 text-5xl font-semibold tracking-tight text-zinc-100 scroll-mt-28";
const MD_H2 =
  "mt-12 mb-4 text-4xl font-semibold tracking-tight text-zinc-100 scroll-mt-28";
const MD_H3 =
  "mt-10 mb-3 text-3xl font-semibold tracking-tight text-zinc-200 scroll-mt-28";
const MD_UL = "my-6 list-disc space-y-2 pl-6";
const MD_OL = "my-6 list-decimal space-y-2 pl-6";
const MD_LI = "leading-[1.7]";
const MD_QUOTE =
  "my-6 border-l-2 border-t-0 border-gray-300 bg-gray-300/10 py-4 pl-5 not-italic";
const MD_HR = "my-12 border-t border-zinc-800";
const MD_P = "my-5 leading-[1.8] first:mt-0 last:mb-0";
const MD_IMG =
  "mx-auto my-8 h-[500px] w-[500px] cursor-pointer rounded-xl bg-zinc-900 object-contain transition hover:opacity-80";
const MD_PRE = "my-8 font-serif! text-wrap";
const MD_TABLE_WRAP = "my-8 overflow-x-auto";
const MD_TABLE = "min-w-full border-collapse border-zinc-600";
const MD_THEAD = "bg-opacity-20 border border-zinc-700 bg-zinc-700";
const MD_TR = "border-b border-zinc-600";
const MD_TH = "border border-zinc-600 px-4 py-2 text-left font-bold";
const MD_TD = "border border-zinc-700 px-4 py-2";

// `CustomAnchor`'s resting link: the website preview only exists on hover.
const MD_ANCHOR =
  "inline-flex cursor-pointer items-center gap-1 rounded-sm px-1 text-sm font-medium transition-all bg-primary/20 text-primary hover:text-white hover:underline";

// `CodeBlock`'s inline branch: `/language-(\w+)/` misses, so no block.
const MD_INLINE_CODE =
  "undefined rounded-md bg-zinc-900 px-2 py-1 text-sm text-zinc-400";

// `StandardCodeBlock`'s resting shell, as the client paints it after hydration.
const CODE_BLOCK = "relative my-2 flex flex-col gap-0 rounded-xl";
const CODE_TOOLBAR =
  "sticky! top-0 mb-[-0.5em] flex items-center justify-between rounded-t-xl! rounded-b-none! bg-zinc-900 px-4 py-1 text-white";
const CODE_LANG = "monospace flex items-center gap-2 font-mono text-xs";
const CODE_ACTIONS = "flex items-center gap-1";
const CODE_PRE = "overflow-x-auto rounded-b-xl";
// `react-syntax-highlighter`'s vscDarkPlus `code[class*="language-"]` metrics:
// the 13px/1.5 Menlo stack and 1em padding are what size the block in React.
const CODE_PRE_STYLE = {
  fontFamily:
    'Menlo, Monaco, Consolas, "Andale Mono", "Ubuntu Mono", "Courier New", monospace',
  fontSize: "13px",
  lineHeight: "1.5",
  padding: "13px",
  margin: "6.5px 0",
  backgroundColor: "#1e1e1e",
  tabSize: "4",
} as const;
// `Button({ variant: "light", size: "sm", isIconOnly: true })` with the
// toolbar's "text-xs text-zinc-400 hover:text-gray-300".
const CODE_COPY_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 gap-2 rounded-small px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-transparent data-[hover=true]:bg-default/40 min-w-8 w-8 h-8 text-xs text-zinc-400 hover:text-gray-300";

// `getLanguageIcon` from features/chat/components/code-block/languageIcons.ts.
const LANGUAGE_ICONS: Readonly<Record<string, string>> = {
  javascript: "devicon-javascript-plain",
  typescript: "devicon-typescript-plain",
  python: "devicon-python-plain",
  java: "devicon-java-plain",
  cpp: "devicon-cplusplus-plain",
  c: "devicon-c-plain",
  csharp: "devicon-csharp-plain",
  php: "devicon-php-plain",
  ruby: "devicon-ruby-plain",
  go: "devicon-go-plain",
  rust: "devicon-rust-plain",
  swift: "devicon-swift-plain",
  kotlin: "devicon-kotlin-plain",
  scala: "devicon-scala-plain",
  html: "devicon-html5-plain",
  css: "devicon-css3-plain",
  scss: "devicon-sass-plain",
  sass: "devicon-sass-plain",
  json: "devicon-json-plain",
  yaml: "devicon-yaml-plain",
  yml: "devicon-yaml-plain",
  markdown: "devicon-markdown-plain",
  sql: "devicon-postgresql-plain",
  shell: "devicon-bash-plain",
  bash: "devicon-bash-plain",
  zsh: "devicon-bash-plain",
  powershell: "devicon-powershell-plain",
  dockerfile: "devicon-docker-plain",
  jsx: "devicon-react-plain",
  tsx: "devicon-react-plain",
  vue: "devicon-vuejs-plain",
  svelte: "devicon-svelte-plain",
  react: "devicon-react-plain",
  node: "devicon-nodejs-plain",
  nodejs: "devicon-nodejs-plain",
  graphql: "devicon-graphql-plain",
};

// ---------------------------------------------------------------------------
// Copy link
// ---------------------------------------------------------------------------

/**
 * `copyText(window.location.href)`. React also resets the label after 2s and
 * toasts; the port has no timer, so the label stays until the next press.
 */
export class CopyPostLink extends Command.Service<CopyPostLink>()(
  "Marketing/CopyPostLink",
  {
    args: { url: Schema.String },
    success: BlogDetailMessage,
  },
) {
  static readonly layer = this.toLayer(({ url }: { readonly url: string }) =>
    Effect.tryPromise({
      try: () => navigator.clipboard.writeText(url),
      catch: () => undefined,
    }).pipe(
      Effect.match({
        onSuccess: () => BlogDetailMessage.CopiedLink(),
        onFailure: () => BlogDetailMessage.CopyFailed(),
      }),
    ),
  );
}

// ---------------------------------------------------------------------------
// Dates and headings
// ---------------------------------------------------------------------------

/**
 * `formatRelativeDate`: `parseISO` for a date-only string (local midnight, so
 * the printed day does not shift west of UTC), `new Date` otherwise, then the
 * en-US long form. An unparseable value prints as it arrived.
 */
const formatBlogDate = (value: string): string => {
  const date = /^\d{4}-\d{2}-\d{2}$/.test(value)
    ? new Date(
        Number(value.slice(0, 4)),
        Number(value.slice(5, 7)) - 1,
        Number(value.slice(8, 10)),
      )
    : new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleDateString("en-US", {
    year: "numeric",
    month: "long",
    day: "numeric",
  });
};

/** `slugifyHeading` from features/blog/utils/parseHeadings.ts. */
export const slugifyHeading = (text: string): string =>
  text
    .toLowerCase()
    .replace(/[^\w\s-]/g, "")
    .replace(/\s+/g, "-")
    .replace(/--+/g, "-")
    .trim();

// `remark-smartypants`' typographic replacements, applied to the text nodes
// `react-markdown` would have smartened. Without them the port prints straight
// quotes, which are narrower than the curly ones and re-wrap every paragraph.
const OPENING = /(^|[\s([{<"'\u2018\u201c\u2013\u2014])$/;

/** `smartypants`' dash/ellipsis pass plus its opening/closing quote rules. */
export const smartText = (text: string): string => {
  const replaced = text
    .replace(/---/g, "\u2014")
    .replace(/--/g, "\u2013")
    .replace(/\.\.\./g, "\u2026");

  let output = "";
  for (const character of replaced) {
    const previous = output.at(-1) ?? "";
    if (character === '"') {
      output += OPENING.test(previous) ? "\u201c" : "\u201d";
    } else if (character === "'") {
      // Inside a word ("it's", "can't") the quote is always an apostrophe.
      output += OPENING.test(previous) ? "\u2018" : "\u2019";
    } else {
      output += character;
    }
  }
  return output;
};

/** `mdast-util-to-string` over an inline node's content. */
const inlineText = (content: readonly Markdown.Inline[]): string =>
  content
    .map((node) => {
      switch (node._tag) {
        case "Text":
        case "InlineCode":
          return node.value;
        case "HardBreak":
          return "";
        case "Image":
          return node.alt;
        default:
          return inlineText(node.content);
      }
    })
    .join("");

export interface Heading {
  readonly id: string;
  readonly text: string;
  readonly level: number;
}

/**
 * `parseHeadings`' result, read off the parsed document instead of a second
 * mdast pass: depth 1–3, in document order, including headings nested in
 * quotes, lists and islands the way `visit` finds them.
 */
export const headingsOf = (
  blocks: readonly Markdown.Block[],
  found: Heading[] = [],
): Heading[] => {
  for (const block of blocks) {
    switch (block._tag) {
      case "Heading": {
        if (block.level > 3) break;
        const text = inlineText(block.content);
        found.push({ id: slugifyHeading(text), text, level: block.level });
        break;
      }
      case "Blockquote":
      case "Island":
        headingsOf(block.blocks, found);
        break;
      case "List":
        for (const item of block.items) headingsOf(item.blocks, found);
        break;
      default:
        break;
    }
  }
  return found;
};

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const AuthorAvatar = (h: BlogDetailH, author: BlogDetailAuthor) =>
  h.span
    .key(author.name)
    .class(AVATAR_DETAIL)
    .attr("tabindex", "-1")
    .children(
      h.img
        .attr(
          "src",
          author.avatar === ""
            ? `https://api.pravatar.cc/40?u=${author.name}`
            : author.avatar,
        )
        .class(AVATAR_IMG)
        // HeroUI's AvatarImage flips `data-loaded` once the image decodes,
        // which is the only thing that lifts the slot's `opacity-0`.
        .attr("data-loaded", "true")
        .attr("width", "32")
        .attr("height", "32")
        .attr("loading", "lazy")
        .attr("decoding", "async")
        .attr(
          "alt",
          author.role === "" ? author.name : `${author.name}, ${author.role}`,
        ),
    );

const CopyLinkButton = (h: BlogDetailH, copied: boolean) =>
  h.button
    .attr("type", "button")
    .attr("tabindex", "0")
    .attr("data-react-aria-pressable", "true")
    .attr("aria-label", "Copy link to this post")
    .class(COPY_BUTTON)
    .on("click", BlogDetailMessage.PressedCopy())
    .children(h.span.children(copied ? "Copied!" : "Copy Link"));

/** `BlogMetadata`: avatars, the date (and revision), then Copy Link. */
const BlogMetadata = (
  h: BlogDetailH,
  post: Pick<BlogDetailPost, "authors" | "date" | "updated">,
  copied: boolean,
  className = "",
) => {
  const showUpdated = post.updated !== undefined && post.updated !== post.date;

  return h.div
    .class(`flex items-center justify-center space-x-4 ${className}`)
    .children(
      h.div
        .class(META_AVATARS)
        .children(post.authors.map((author) => AuthorAvatar(h, author))),
      h.div.children("·"),
      h.div.children(
        h.div
          .class(META_DATE)
          .children(
            h.span.class(META_DATE_TEXT).children(formatBlogDate(post.date)),
            showUpdated
              ? h.span
                  .class(META_DATE_TEXT)
                  .children(
                    `\u00a0(Updated ${formatBlogDate(post.updated ?? "")})`,
                  )
              : null,
          ),
      ),
      h.div.children("·"),
      CopyLinkButton(h, copied),
    );
};

const TableOfContents = (
  h: BlogDetailH,
  headings: readonly Heading[],
  activeHeading: string,
) =>
  h.aside.class("hidden shrink-0 xl:block").children(
    h.nav
      .attr("aria-label", "Table of contents")
      .class(TOC_NAV)
      .children(
        h.p.class(TOC_TITLE).children("On this page"),
        h.ul.class(TOC_LIST).children(
          headings.map((heading) =>
            h.li.key(heading.id).children(
              h.a
                .attr("href", `#${heading.id}`)
                .class(
                  tocLinkClass(heading.level, activeHeading === heading.id),
                )
                .on(
                  "click",
                  BlogDetailMessage.PressedHeading({ id: heading.id }),
                )
                .children(heading.text),
            ),
          ),
        ),
      ),
  );

// ---------------------------------------------------------------------------
// Markdown
// ---------------------------------------------------------------------------

const languageIcon = (language: string): string | null =>
  LANGUAGE_ICONS[language] ?? null;

const CodeBlockView = (
  h: BlogDetailH,
  block: Markdown.CodeBlock,
  occurrenceIndex: number,
) => {
  void occurrenceIndex;
  const language = Option.getOrNull(block.language);
  const iconClass = language === null ? null : languageIcon(language);
  const lines = block.value.replace(/\n$/, "").split("\n");

  const toolbar = h.div.class(CODE_TOOLBAR).children(
    h.span
      .class(CODE_LANG)
      .children(
        h.div
          .class("text-base")
          .children(
            iconClass === null ? null : h.i.class(`${iconClass} colored`),
          ),
        language ?? "",
      ),
    h.div.class(CODE_ACTIONS).children(
      h.button
        .attr("type", "button")
        .attr("aria-label", "Download code")
        .attr("tabindex", "0")
        .attr("data-react-aria-pressable", "true")
        .class(CODE_COPY_BUTTON)
        .children(detailGlyph(h, "Download01Icon", 18)),
      h.button
        .attr("type", "button")
        .attr("aria-label", "Copy code")
        .attr("tabindex", "0")
        .attr("data-react-aria-pressable", "true")
        .class(CODE_COPY_BUTTON)
        .children(detailGlyph(h, "Copy01Icon", 18)),
    ),
  );

  const code = h.pre
    .class(CODE_PRE)
    .style(CODE_PRE_STYLE)
    .children(
      h.code.children(
        lines.map((line, index) =>
          h.span
            .key(String(index))
            .class("linenumber react-syntax-highlighter-line-number")
            .children(`${line}\n`),
        ),
      ),
    );

  // `MarkdownWrapper`'s `pre` override still wraps the block component.
  return h.pre
    .class(MD_PRE)
    .children(h.div.class(CODE_BLOCK).children(toolbar, code));
};

const markdownViews = (
  imageDimensions: BlogDetailProps["imageDimensions"],
): Partial<Markdown.Views<typeof BlogDetailMessage.Type>> => ({
  Text: (_hh, text) => smartText(text.value),
  Heading: (hh, heading, content) => {
    const id = slugifyHeading(inlineText(heading.content));

    switch (heading.level) {
      case 1:
        return hh.h1.attr("id", id).class(MD_H1).children(content);
      case 2:
        return hh.h2.attr("id", id).class(MD_H2).children(content);
      case 3:
        return hh.h3.attr("id", id).class(MD_H3).children(content);
      case 4:
        return hh.h4.attr("id", id).children(content);
      case 5:
        return hh.h5.attr("id", id).children(content);
      default:
        return hh.h6.attr("id", id).children(content);
    }
  },
  Paragraph: (hh, _paragraph, content) => hh.p.class(MD_P).children(content),
  List: (hh, list, items) => {
    const element = list.isOrdered ? hh.ol : hh.ul;
    return element.class(list.isOrdered ? MD_OL : MD_UL).children(items);
  },
  ListItem: (hh, _item, blocks) => hh.li.class(MD_LI).children(blocks),
  Blockquote: (hh, _blockquote, blocks) =>
    hh.blockquote.class(MD_QUOTE).children(blocks),
  ThematicBreak: (hh) => hh.hr.class(MD_HR),
  Link: (hh, link, content) =>
    hh.a
      .attr("href", link.url)
      .class(MD_ANCHOR)
      .attr("rel", "noopener noreferrer")
      .attr("target", "_blank")
      .children(content),
  InlineCode: (hh, code) => hh.code.class(MD_INLINE_CODE).children(code.value),
  Image: (hh, image) => {
    const size = imageDimensions[image.url] ?? { width: 1200, height: 630 };
    return hh.img
      .attr("src", image.url)
      .attr("width", String(size.width))
      .attr("height", String(size.height))
      .attr("alt", image.alt)
      .attr("title", Option.getOrNull(image.title) ?? undefined)
      .class(MD_IMG);
  },
  Emphasis: (hh, _emphasis, content) => hh.em.children(content),
  Strong: (hh, _strong, content) => hh.strong.children(content),
  Strikethrough: (hh, _strikethrough, content) => hh.del.children(content),
  HardBreak: (hh) => hh.br,
  CodeBlock: (hh, codeBlock, occurrenceIndex) =>
    CodeBlockView(hh, codeBlock, occurrenceIndex),
  Table: (hh, _table, headerRow, bodyRows) =>
    hh.div
      .class(MD_TABLE_WRAP)
      .children(
        hh.table
          .class(MD_TABLE)
          .children(
            hh.thead.class(MD_THEAD).children(headerRow),
            hh.tbody.children(bodyRows),
          ),
      ),
  TableRow: (hh, _row, cells) => hh.tr.class(MD_TR).children(cells),
  TableCell: (hh, _cell, content, _alignment, isHeader) =>
    isHeader
      ? hh.th.class(MD_TH).children(content)
      : hh.td.class(MD_TD).children(content),
});

/**
 * `MarkdownWrapper`: `react-markdown` with the component overrides above, plus
 * the `pre` wrapper it leaves around every code block.
 */
const MarkdownBody = (
  h: BlogDetailH,
  content: string,
  imageDimensions: BlogDetailProps["imageDimensions"],
) => {
  const document = MarkdownParser.parseMarkdown(content);

  return Markdown.view(h, document, {
    views: markdownViews(imageDimensions),
  }).class(PROSE);
};

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const BlogDetailPageDef = Html.component({
  name: "MarketingBlogDetailPage",
  props: BlogDetailProps,
  model: BlogDetailModel,
  message: BlogDetailMessage,
});

export const BlogDetailPageNoDeps = BlogDetailPageDef.make({
  init: () => ({ copied: false, activeHeading: "" }),

  update: {
    PressedCopy: ($) =>
      $.evolve({ copied: true }).run(
        CopyPostLink.make({ url: $.props.shareUrl }),
      ),
    CopiedLink: ($) => $.evolve({ copied: true }),
    CopyFailed: ($) => $.evolve({ copied: false }),
    PressedHeading: ($, { id }) => $.evolve({ activeHeading: id }),
  },

  view: (h, model) => {
    const post = h.props.blog;
    if (post === null) {
      return h.div.class(MISSING).children("Blog post not found.");
    }

    const document = MarkdownParser.parseMarkdown(post.content);
    const headings = headingsOf(document.blocks);

    return h.div
      .class(PATH)
      .children(
        h.div
          .class(HEADER)
          .children(
            heroBreadcrumbs(
              h,
              [{ label: "Blog", href: "/blog" }, { label: post.category }],
              "flex w-full justify-center",
            ),
            post.image === ""
              ? null
              : h.div
                  .class(HERO_WRAP)
                  .children(
                    h.img
                      .attr("src", post.image)
                      .attr("alt", post.title)
                      .attr("width", "1920")
                      .attr("height", "1080")
                      .class(HERO_IMAGE),
                    h.div
                      .attr("aria-hidden", "true")
                      .class(
                        "pointer-events-none absolute inset-0 opacity-[0.24] rounded-2xl",
                      )
                      .style({ backgroundImage: GRAIN_TILE }),
                  ),
            h.h1.class(TITLE).children(post.title),
            BlogMetadata(h, post, model.copied),
          ),
        h.div
          .class(CONTENT_ROW)
          .children(
            h.article
              .class(ARTICLE)
              .children(
                MarkdownBody(h, post.content, h.props.imageDimensions),
                BlogMetadata(
                  h,
                  post,
                  model.copied,
                  "my-10 border-t border-zinc-800 pt-10",
                ),
              ),
            headings.length > 0
              ? TableOfContents(h, headings, model.activeHeading)
              : null,
          ),
        h.props.suggestedPosts.length > 0
          ? h.div
              .class(SUGGESTED)
              .children(
                h.h2.class(SUGGESTED_TITLE).children("Suggested Posts"),
                h.div
                  .class(SUGGESTED_GRID)
                  .children(
                    h.props.suggestedPosts.map((suggested) =>
                      BlogCard(h, suggested, false, "h3"),
                    ),
                  ),
              )
          : null,
      );
  },
});

export const BlogDetailPage = BlogDetailPageNoDeps.pipe(
  Component.provide([CopyPostLink.layer]),
);
