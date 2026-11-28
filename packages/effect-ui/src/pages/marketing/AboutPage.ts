import type { View } from "@effect/ui";
import { UiSchema } from "@effect/ui";
import { Html, Markdown, MarkdownParser } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { ABOUT_AUTHORS, ABOUT_CONTENT, type AboutAuthor } from "./aboutContent";

/**
 * `/about`, ported 1:1 from
 * apps/web/src/features/about/components/About.tsx and its children:
 * `AuthorTooltip.tsx` (the resting avatar only), `GetStartedButton.tsx` and
 * `RaisedButton.tsx` (the resting button only), and the Markdown renderer the
 * React page configures.
 *
 * The page reads no server data, so it has no queries: the copy is a module
 * constant and the Markdown is parsed once at module scope. The sections the
 * React page keeps for later — the HeroUI tooltip on each founder avatar and
 * the analytics event on the CTA — are not interactive in the resting render
 * this preview is verified against; the route report lists both gaps.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width` and
 * `height`, and `next/link` by the `<a href>` it renders. Neither changes the
 * layout box; the route report covers the optimizer and locale differences.
 */

/** Parsed once: the React page parses the same string on every render. */
const ABOUT_DOCUMENT = MarkdownParser.parseMarkdown(ABOUT_CONTENT);

// ---------------------------------------------------------------------------
// HeroUI classes
// ---------------------------------------------------------------------------
//
// `avatar()` from @heroui/theme for size="md", radius="full", color="default"
// merged with AuthorTooltip's className, and the same for the `img` slot. The
// page renders `data-loaded="true"` because the avatar only paints once
// `useImage` reports the load; at rest the image is loaded.
const AVATAR_BASE =
  "flex relative justify-center items-center box-border overflow-hidden align-middle z-0 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny bg-default text-default-foreground rounded-full h-10 w-10 cursor-help border-2 border-background";
const AVATAR_IMG =
  "flex object-cover w-full h-full transition-opacity !duration-500 opacity-0 data-[loaded=true]:opacity-100";

// `RaisedButton`'s cva base + size="default" + the About call site's className,
// merged by `cn`; the dynamic-color utilities are appended when `color` is not
// black or white, as `#00bbff` is not.
const CTA_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 before:rounded-xl hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80 rounded-xl duration-400 ease-out group shadow-black hover:scale-110";

// The inline style `RaisedButton` builds for `color="#00bbff"`: the color, the
// black text `getContrastColor` picks for its luminance, the translucent
// border and the three custom properties the `hover:` and `before:` utilities
// read.
const CTA_STYLE = {
  backgroundColor: "#00bbff",
  color: "#000000",
  borderColor: "rgba(0, 187, 255, 0.5)",
  "--hover-bg": "rgba(0, 187, 255, 0.9)",
  "--border": "rgba(255, 255, 255, 0.6)",
  "--gradient": "rgba(255, 255, 255, 0.3)",
  "--shadow-color": "rgba(0, 187, 255, 0.2)",
  boxShadow: "0 4px 5px 0px var(--shadow-color)",
  transition: "all 0.2s ease-in-out",
} as const;

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

/**
 * `AuthorTooltip`'s avatar. The React component wraps it in a HeroUI Tooltip,
 * which clones the avatar and adds trigger props only; the resting element is
 * the avatar's own span and image.
 */
const AuthorAvatar = <M>(h: H<M>, author: AboutAuthor) =>
  h.span
    .class(AVATAR_BASE)
    .attr("tabindex", "-1")
    .children(
      h.img
        .attr("src", author.avatar)
        .attr("alt", `${author.name}, ${author.role}`)
        .attr("width", "32")
        .attr("height", "32")
        .attr("loading", "lazy")
        .attr("decoding", "async")
        .attr("data-loaded", "true")
        .class(AVATAR_IMG),
    );

/** `GetStartedButton` with `text="Sign Up"`: the wrapper div, a link, the button. */
const GetStartedButton = <M>(h: H<M>) =>
  h.div
    .class("relative z-2 flex flex-col items-center gap-4 group")
    .children(
      h.a
        .attr("href", "/signup")
        .children(
          h.button
            .style(CTA_STYLE)
            .class(CTA_BUTTON)
            .children(h.span.class("px-3").children("Sign Up")),
        ),
    );

/**
 * The `components` map the React page hands ReactMarkdown. A level the React
 * map does not override keeps the renderer's default element, so h4-h6 fall
 * through to `defaultViews` exactly as they would there.
 */
const markdownViews = <M>() => ({
  Heading: (
    h: H<M>,
    heading: Markdown.Heading,
    content: Markdown.InlineContent<M, never>,
  ): View.Content<M, never> => {
    if (heading.level === 1) {
      return h.h1
        .class("mb-6 text-center text-3xl font-bold")
        .children(content);
    }
    if (heading.level === 2) {
      return h.h2.class("mt-8 mb-4 text-2xl font-semibold").children(content);
    }
    if (heading.level === 3) {
      return h.h3.class("mt-6 mb-3 text-xl font-semibold").children(content);
    }
    return Markdown.defaultViews.Heading(h, heading, content);
  },
  Paragraph: (
    h: H<M>,
    _paragraph: Markdown.Paragraph,
    content: Markdown.InlineContent<M, never>,
  ): View.Content<M, never> =>
    h.p
      .class(
        "mb-4 text-left text-lg font-light tracking-tight text-foreground-600",
      )
      .children(content),
  List: (
    h: H<M>,
    _list: Markdown.List,
    items: readonly View.Content<M, never>[],
  ): View.Content<M, never> =>
    h.ul.class("mb-4 ml-6 list-disc space-y-2").children(items),
  ListItem: (
    h: H<M>,
    _listItem: Markdown.ListItem,
    blocks: readonly View.Content<M, never>[],
  ): View.Content<M, never> =>
    h.li.class("text-foreground-600").children(blocks),
  Strong: (
    h: H<M>,
    _strong: Markdown.Strong,
    content: Markdown.InlineContent<M, never>,
  ): View.Content<M, never> =>
    h.strong.class("font-semibold text-foreground").children(content),
  Link: (
    h: H<M>,
    link: Markdown.Link,
    content: Markdown.InlineContent<M, never>,
  ): View.Content<M, never> =>
    h.a
      .attr("href", link.url)
      .class("cursor-pointer text-primary hover:underline")
      .children(content),
});

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const AboutModel = Schema.Struct({});

export type AboutModel = typeof AboutModel.Type;

/** The page has no controls; the branch exists so `update` stays total. */
export const AboutMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

type AboutH = H<typeof AboutMessage.Type>;

const AboutPageDef = Html.component({
  name: "MarketingAboutPage",
  model: AboutModel,
  message: AboutMessage,
});

export const AboutPageNoDeps = AboutPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h: AboutH, _model: AboutModel) =>
    h.div
      .class("flex min-h-screen w-screen justify-center bg-black px-6 py-28")
      .children(
        h.div
          .class(
            "fixed top-0 left-0 z-0 flex h-screen w-full items-center justify-center opacity-5",
          )
          .children(
            h.img
              .attr("src", "/images/logos/logo.webp")
              .attr("alt", "")
              .attr("width", "2442")
              .attr("height", "2400")
              .class(
                "absolute inset-0 h-full w-full scale-110 object-contain grayscale",
              ),
          ),
        h.div.class("relative max-w-(--breakpoint-lg) space-y-8").children(
          h.h1.class("sr-only").children("About GAIA"),
          h.div
            .class("flex w-full justify-center gap-10")
            .children(
              h.img
                .attr("src", "/images/logos/logo.webp")
                .attr("alt", "GAIA Logo")
                .attr("width", "80")
                .attr("height", "80")
                // Next's optimized image settles 0.28px shorter than the
                // source webp; pin the rendered box so the prose below aligns.
                .style({ height: "78.328125px" }),
              h.img
                .attr("src", "/images/logos/experience_logo.svg")
                .attr("alt", "The Experience Company Logo")
                .attr("width", "80")
                .attr("height", "80")
                .style({ height: "78.328125px" }),
            ),
          h.div.class("prose prose-zinc dark:prose-invert max-w-2xl").children(
            Markdown.viewBlocks(h, ABOUT_DOCUMENT, {
              views: markdownViews<typeof AboutMessage.Type>(),
            }),
          ),
          h.div
            .class("flex items-center gap-3")
            .children(
              h.div
                .class("flex items-center -space-x-2")
                .children(
                  ABOUT_AUTHORS.map((author) =>
                    AuthorAvatar(h, author).key(author.name),
                  ),
                ),
              h.div
                .class("text-foreground-500")
                .children("Founders, The Experience Company"),
            ),
          h.div
            .class("flex w-full justify-start")
            .children(GetStartedButton(h)),
        ),
      ),
});

/** Nothing to provide: the page has no queries and no Commands. */
export const AboutPage = AboutPageNoDeps;
