import type { View } from "@effect/ui";
import { Command, Component, UiSchema } from "@effect/ui";
import { Html, type Markdown, MarkdownParser } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Option, Schema } from "effect";
import { Api } from "../../services/Api";
import { NotifyToast } from "../../services/Toast";
import { highlightedCode } from "./blogCodeHighlight";
import { formGlyph } from "./blogFormIcons";

/**
 * `/blog/create`, ported 1:1 from
 * `apps/web/src/features/blog/components/CreateBlogPage.tsx` and its
 * `MarkdownPreview.tsx`.
 *
 * The React page is a `react-hook-form` form. The resting render is what this
 * port reproduces: the two Cards, the five HeroUI fields, the author
 * autocomplete's closed input, the upload dropzone and the markdown preview of
 * the sample content. Title edits regenerate the slug as React's effect does,
 * and the preview rerenders from the textarea; the class lists are HeroUI's
 * own resolved output, copied from the rendered page.
 *
 * Not ported, all listed in the route report: author selection and its chips,
 * the featured-image picker's selected-file card, and the submit that posts
 * multipart to `/blogs` and navigates back to `/blog`. The preview's code
 * highlighting covers the JavaScript the sample uses, in the `hljs-*` spans
 * `rehype-highlight` emits; other languages render unhighlighted.
 */

const DEFAULT_CONTENT = `# Welcome to our blog

This is a sample blog post to demonstrate the markdown capabilities.

## Features

- **Bold text** and *italic text*
- Code blocks and \`inline code\`
- Lists and links

### Code Example

\`\`\`javascript
function greet(name) {
  return \`Hello, \${name}!\`;
}
\`\`\`

> This is a blockquote to showcase the styling.

Happy writing! 🚀`;

// ---------------------------------------------------------------------------
// HeroUI classes
// ---------------------------------------------------------------------------

const PAGE = "container mx-auto max-w-4xl px-4 py-8";

// `card({ shadow: "lg" })`, `card({})` for the preview card, plus the call
// sites' "shadow-lg" / "max-h-96 overflow-hidden".
const CARD =
  "flex flex-col relative overflow-hidden h-auto text-foreground box-border bg-content1 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 rounded-large transition-transform-background motion-reduce:transition-none shadow-lg";
const CARD_HEADER =
  "flex p-3 z-10 w-full justify-start items-center shrink-0 overflow-inherit color-inherit subpixel-antialiased rounded-t-large pb-6";
const CARD_BODY =
  "relative flex w-full p-3 flex-auto flex-col place-content-inherit align-items-inherit h-auto break-words text-left overflow-y-auto subpixel-antialiased";

const PREVIEW_CARD =
  "flex flex-col relative h-auto text-foreground box-border bg-content1 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 shadow-medium rounded-large transition-transform-background motion-reduce:transition-none max-h-96 overflow-hidden";
const PREVIEW_HEADER =
  "flex p-3 z-10 w-full justify-start items-center shrink-0 overflow-inherit color-inherit subpixel-antialiased rounded-t-large pb-3";
const PREVIEW_HEADER_ROW = "flex items-center gap-2";
const PREVIEW_BODY =
  "relative flex w-full p-3 flex-auto flex-col place-content-inherit align-items-inherit h-auto break-words text-left subpixel-antialiased overflow-y-auto pt-0";

const FIELD = "group flex flex-col data-[hidden=true]:hidden w-full";
const INPUT_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent shadow-xs px-3 bg-default-100 data-[hover=true]:bg-default-200 group-data-[focus=true]:bg-default-100 min-h-10 rounded-medium flex-col items-start justify-center gap-0 transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background h-14 py-2";
const INPUT_LABEL =
  "absolute z-10 pointer-events-none origin-top-left shrink-0 rtl:origin-top-right subpixel-antialiased block text-foreground-500 cursor-text will-change-auto !duration-200 !ease-out motion-reduce:transition-none transition-[transform,color,left,opacity,translate,scale] group-data-[filled-within=true]:text-default-600 group-data-[filled-within=true]:pointer-events-auto group-data-[filled-within=true]:scale-85 text-small group-data-[filled-within=true]:-translate-y-[calc(50%_+_var(--heroui-font-size-small)/2_-_6px)] pe-2 max-w-full text-ellipsis overflow-hidden";
const REQUIRED_MARK = "after:content-['*'] after:text-danger after:ms-0.5";
const INNER_WRAPPER =
  "inline-flex w-full items-center h-full box-border group-data-[has-label=true]:items-end pb-0.5";
const INPUT_FIELD =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small group-data-[has-value=true]:text-default-foreground";
const HELPER_WRAPPER =
  "hidden group-data-[has-helper=true]:flex p-1 relative flex-col gap-1.5";
const DESCRIPTION = "text-tiny text-foreground-400";

const TEXTAREA_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent flex-row items-center shadow-xs px-3 gap-3 bg-default-100 data-[hover=true]:bg-default-200 group-data-[focus=true]:bg-default-100 h-10 min-h-10 rounded-medium transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background";

// The HeroUI textarea HeroUI renders for the content field adds `!h-auto py-2`
// so the 12-row textarea sets the box height; the autocomplete above uses the
// one-line wrapper unchanged.
const CONTENT_TEXTAREA_WRAPPER = `${TEXTAREA_WRAPPER} !h-auto py-2`;
const TEXTAREA_INNER =
  "inline-flex w-full h-full box-border items-start group-data-[has-label=true]:items-start";
const TEXTAREA_FIELD =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small resize-none data-[hide-scroll=true]:scrollbar-hide group-data-[has-value=true]:text-default-foreground transition-height !duration-100 motion-reduce:transition-none pe-0";

const AUTOCOMPLETE = "group inline-flex flex-column w-full";
const AUTOCOMPLETE_BASE =
  "group flex flex-col data-[hidden=true]:hidden w-full relative justify-end data-[has-label=true]:mt-[calc(var(--heroui-font-size-small)_+_10px)]";
const AUTOCOMPLETE_MAIN = "h-full flex flex-col";
const END_CONTENT = "relative flex h-full items-center -mr-2";

const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none";
const BUTTON_FLAT = `${BUTTON_BASE} bg-default/40 text-default-700 data-[hover=true]:opacity-hover`;
const BUTTON_PRIMARY = `${BUTTON_BASE} bg-primary text-primary-foreground data-[hover=true]:opacity-hover`;
const BUTTON_ICON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 gap-2 rounded-full px-0 !gap-0 bg-transparent text-default-foreground data-[hover=true]:bg-default/40 min-w-8 w-8 h-8 text-medium transition-transform duration-150 ease motion-reduce:transition-none data-[open=true]:rotate-180";
const BUTTON_CLEAR =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 gap-2 rounded-full px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-transparent data-[hover=true]:bg-default/40 min-w-8 w-8 h-8 text-medium translate-x-1 cursor-text opacity-0 pointer-events-none text-default-500 group-data-[invalid=true]:text-danger data-[visible=true]:opacity-100 data-[visible=true]:pointer-events-auto data-[visible=true]:cursor-pointer sm:data-[visible=true]:opacity-0 sm:data-[visible=true]:pointer-events-none sm:group-data-[hover=true]:data-[visible=true]:opacity-100 sm:group-data-[hover=true]:data-[visible=true]:pointer-events-auto";

const PRE_CODE =
  "mb-2 overflow-x-auto rounded border bg-zinc-100 p-2 text-xs dark:bg-zinc-800";
const INLINE_CODE =
  "rounded bg-zinc-100 px-1 py-0.5 font-mono text-xs text-foreground dark:bg-zinc-800";
const PROSE = "prose prose-sm dark:prose-invert max-w-none";

const PREVIEW_TITLE = "mb-4 text-2xl font-bold text-foreground";
const H1 = "mb-3 text-xl font-bold text-foreground";
const H2 = "mt-4 mb-2 text-lg font-semibold text-foreground";
const H3 = "mt-3 mb-2 text-base font-semibold text-foreground";
const PARAGRAPH = "mb-2 text-sm leading-relaxed text-foreground-600";
const BLOCKQUOTE =
  "mb-2 border-l-2 border-zinc-300 pl-2 text-sm text-foreground-600 italic dark:border-zinc-600";

/** The textarea's measured height: `minRows` 12 clamped by the default
 * `maxRows` 8, at the field's 20px line box. */
const TEXTAREA_HEIGHT = "160px";

// ---------------------------------------------------------------------------
// Props, model, messages
// ---------------------------------------------------------------------------

const BlogCreateProps = Schema.Struct({});

export type BlogCreateProps = typeof BlogCreateProps.Type;

const BlogCreateModel = Schema.Struct({
  title: Schema.String,
  slug: Schema.String,
  category: Schema.String,
  date: Schema.String,
  content: Schema.String,
});

export type BlogCreateModel = typeof BlogCreateModel.Type;

export const BlogCreateMessage = UiSchema.TaggedEnum({
  UpdatedTitle: { value: Schema.String },
  UpdatedSlug: { value: Schema.String },
  UpdatedCategory: { value: Schema.String },
  UpdatedDate: { value: Schema.String },
  UpdatedContent: { value: Schema.String },
  PressedSubmit: {},
  LoadedTeamMembers: {},
  FailedLoadTeamMembers: {},
});

type BlogCreateH = H<typeof BlogCreateMessage.Type>;

const TeamMember = Schema.Struct({ id: Schema.String });

/**
 * The author picker's roster, as React's `teamApi.getTeamMembers()` reads it.
 * The route has no `/team` endpoint yet, so this request fails and React
 * reports the failure toast; the same failure keeps both branches identical
 * until the endpoint lands.
 */
export class ListTeamMembers extends Command.Service<ListTeamMembers>()(
  "Blog/ListTeamMembers",
  {
    success: BlogCreateMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request("/team", { method: "GET" }, Schema.Array(TeamMember)).pipe(
          Effect.match({
            onSuccess: () => BlogCreateMessage.LoadedTeamMembers(),
            onFailure: () => BlogCreateMessage.FailedLoadTeamMembers(),
          }),
        );
    }),
  );
}

/** `title.toLowerCase().replace(...).trim()`, the route's auto-slug. */
export const slugFromTitle = (title: string): string =>
  title
    .toLowerCase()
    .replace(/[^a-z0-9\s-]/g, "")
    .replace(/\s+/g, "-")
    .replace(/-+/g, "-")
    .trim();

const today = (): string => new Date().toISOString().split("T")[0] ?? "";

// ---------------------------------------------------------------------------
// Fields
// ---------------------------------------------------------------------------

interface FieldOptions {
  readonly id: string;
  readonly label: string;
  readonly value: string;
  readonly placeholder?: string;
  readonly type?: "text" | "date";
  readonly description?: string;
  readonly name?: string;
  readonly startContent?: View.Content<typeof BlogCreateMessage.Type, never>;
  readonly onInput: (value: string) => typeof BlogCreateMessage.Type;
}

const textField = (h: BlogCreateH, options: FieldOptions) => {
  const describedBy =
    options.description === undefined ? undefined : `${options.id}-description`;
  const filled = options.value !== "";

  const input =
    options.type === "date"
      ? h.input
          .attr("data-slot", "input")
          .attr("data-filled", "true")
          .attr("data-filled-within", "true")
          .attr("data-has-start-content", "true")
          .attr("data-type", "date")
          .class(filled ? `${INPUT_FIELD} is-filled` : INPUT_FIELD)
          .attr("type", "date")
          .attr("required", "")
          .attr("tabindex", "0")
          .attr("id", options.id)
          .attr("aria-labelledby", `${options.id}-label`)
          .attr("aria-describedby", describedBy)
          .attr("name", options.name ?? options.id)
          .value(options.value)
          .on("input", ({ value }) => options.onInput(value))
      : h.input
          .attr("data-slot", "input")
          .class(filled ? `${INPUT_FIELD} is-filled` : INPUT_FIELD)
          .attr("type", "text")
          .attr("required", "")
          .attr("placeholder", options.placeholder)
          .attr("tabindex", "0")
          .attr("id", options.id)
          .attr("aria-labelledby", `${options.id}-label`)
          .attr("aria-describedby", describedBy)
          .attr("name", options.name ?? options.id)
          .value(options.value)
          .on("input", ({ value }) => options.onInput(value));

  const inner =
    options.startContent === undefined
      ? h.div
          .attr("data-slot", "inner-wrapper")
          .class(INNER_WRAPPER)
          .children(input)
      : h.div
          .attr("data-slot", "inner-wrapper")
          .class(INNER_WRAPPER)
          .children(options.startContent, input);

  return h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-filled-within", "true")
    .attr("data-required", "true")
    .attr("data-has-elements", "true")
    .attr("data-has-label", "true")
    .attr(
      "data-has-helper",
      options.description === undefined ? undefined : "true",
    )
    .attr("data-has-value", "true")
    .class(filled ? `${FIELD} is-filled` : FIELD)
    .children(
      h.div
        .attr("data-slot", "input-wrapper")
        .class(filled ? `${INPUT_WRAPPER} is-filled` : INPUT_WRAPPER)
        .style({ cursor: "text" })
        .children(
          h.label
            .attr("data-slot", "label")
            .attr("id", `${options.id}-label`)
            .attr("for", options.id)
            .class(
              filled
                ? `${INPUT_LABEL} ${REQUIRED_MARK} is-filled`
                : `${INPUT_LABEL} ${REQUIRED_MARK}`,
            )
            .children(options.label),
          inner,
        ),
      options.description === undefined
        ? null
        : h.div
            .attr("data-slot", "helper-wrapper")
            .class(HELPER_WRAPPER)
            .children(
              h.div
                .attr("data-slot", "description")
                .attr("id", describedBy)
                .class(DESCRIPTION)
                .children(options.description),
            ),
    );
};

const contentField = (h: BlogCreateH, value: string) =>
  h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-filled-within", "true")
    .attr("data-required", "true")
    .attr("data-has-elements", "true")
    .attr("data-has-label", "true")
    .attr("data-has-helper", "true")
    .attr("data-has-value", "true")
    .class(FIELD)
    .children(
      h.div
        .attr("data-slot", "input-wrapper")
        .attr("data-has-multiple-rows", "true")
        .class(CONTENT_TEXTAREA_WRAPPER)
        .style({ cursor: "text" })
        .children(
          h.div
            .attr("data-slot", "inner-wrapper")
            .class(TEXTAREA_INNER)
            .children(
              h.textarea
                .attr("data-slot", "input")
                .class(TEXTAREA_FIELD)
                .attr("data-hide-scroll", "true")
                .attr("id", "textarea-blogpost")
                .attr(
                  "aria-label",
                  "Write your blog post content in Markdown...",
                )
                .attr("required", "")
                .attr("name", "content")
                .attr(
                  "placeholder",
                  "Write your blog post content in Markdown...",
                )
                .attr("tabindex", "0")
                .attr("aria-describedby", "textarea-blogpost-description")
                .style({ height: TEXTAREA_HEIGHT })
                .value(value)
                .on("input", ({ value: next }) =>
                  BlogCreateMessage.UpdatedContent({ value: next }),
                ),
            ),
        ),
      h.div
        .attr("data-slot", "helper-wrapper")
        .class(HELPER_WRAPPER)
        .children(
          h.div
            .attr("data-slot", "description")
            .attr("id", "textarea-blogpost-description")
            .class(DESCRIPTION)
            .children("You can use Markdown syntax for formatting"),
        ),
    );

const iconStroke = (h: BlogCreateH, path: string, width: string) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attrs({ focusable: "false" } as Record<string, string>)
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("stroke", "currentColor")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", width)
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .children(h.path.attr("d", path));

const authorsField = (h: BlogCreateH) =>
  h.div.class("space-y-3").children(
    h.label
      .class("text-sm font-medium text-foreground")
      .attr("for", "blog-author-autocomplete")
      .children("Authors ", h.span.class("text-danger").children("*")),
    h.div.class(AUTOCOMPLETE).children(
      h.div
        .attr("data-slot", "base")
        .attr("data-filled", "true")
        .attr("data-filled-within", "true")
        .attr("data-has-value", "true")
        .class(AUTOCOMPLETE_BASE)
        .children(
          h.div
            .attr("data-slot", "main-wrapper")
            .class(AUTOCOMPLETE_MAIN)
            .children(
              h.div
                .attr("data-slot", "input-wrapper")
                .class(TEXTAREA_WRAPPER)
                .style({ cursor: "text" })
                .children(
                  h.div
                    .attr("data-slot", "inner-wrapper")
                    .class("inline-flex w-full items-center h-full box-border")
                    .children(
                      formGlyph(
                        h,
                        "UserCircle02Icon",
                        "h-4 w-4 text-foreground-400",
                      ),
                      h.input
                        .attr("data-slot", "input")
                        .attr("data-has-start-content", "true")
                        .attr("data-has-end-content", "true")
                        .attr("data-type", "text")
                        .class(INPUT_FIELD)
                        .attr("id", "blog-author-autocomplete")
                        .attr("aria-label", "Search and select authors")
                        .attr("type", "text")
                        .attr("aria-autocomplete", "list")
                        .attrs({ autocomplete: "off" } as Record<
                          string,
                          string
                        >)
                        .attr("placeholder", "Search and select authors")
                        .attrs({
                          autocorrect: "off",
                          spellcheck: "false",
                        } as Record<string, string>)
                        .attr("tabindex", "0")
                        .attr("role", "combobox")
                        .attr("aria-expanded", "false")
                        .value(""),
                      h.div.class(END_CONTENT).children(
                        h.button
                          .attr("type", "button")
                          .attr("tabindex", "-1")
                          .attr("data-visible", "false")
                          .class(BUTTON_CLEAR)
                          .children(iconStroke(h, "M18 6L6 18M6 6l12 12", "2")),
                        h.button
                          .attr("type", "button")
                          .attr("tabindex", "-1")
                          .attr("aria-label", "Show suggestions")
                          .attr("aria-haspopup", "listbox")
                          .attr("aria-expanded", "false")
                          .class(BUTTON_ICON)
                          .children(iconStroke(h, "m6 9 6 6 6-6", "1.5")),
                      ),
                    ),
                ),
            ),
        ),
      h.div.class("hidden"),
    ),
  );

const featuredImage = (h: BlogCreateH) =>
  h.div.class("space-y-3").children(
    h.div
      .class("text-sm font-medium text-foreground")
      .children("Featured Image (Optional)"),
    h.div
      .class(
        "rounded-lg border-2 border-dashed border-foreground-300 p-8 text-center transition-colors hover:border-primary",
      )
      .children(
        h.input
          .attr("id", "image-upload")
          .attr("type", "file")
          .attr("accept", "image/*")
          .class("hidden"),
        h.label
          .attr("for", "image-upload")
          .class("flex cursor-pointer flex-col items-center gap-3")
          .children(
            h.div
              .class(
                "flex h-12 w-12 items-center justify-center rounded-full bg-foreground-100",
              )
              .children(
                formGlyph(h, "File01Icon", "h-6 w-6 text-foreground-400"),
              ),
            h.div.children(
              h.p.class("font-medium").children("Click to upload image"),
              h.p
                .class("text-sm text-foreground-500")
                .children("PNG, JPG, WebP or GIF up to 10MB"),
            ),
          ),
      ),
    h.p
      .class("text-xs text-foreground-500")
      .children(
        "Upload a banner image for your blog post. Recommended: 1200×630px for optimal display.",
      ),
  );

// ---------------------------------------------------------------------------
// Markdown preview
// ---------------------------------------------------------------------------

const previewInlines = (
  h: BlogCreateH,
  inlines: readonly Markdown.Inline[],
): View.Children<typeof BlogCreateMessage.Type, never> =>
  inlines.map((node, index) => {
    const key = String(index);
    switch (node._tag) {
      case "Text":
        return node.value;
      case "InlineCode":
        return h.code.key(key).class(INLINE_CODE).children(node.value);
      case "HardBreak":
        return h.br.key(key);
      case "Emphasis":
        return h.em.key(key).children(previewInlines(h, node.content));
      case "Strong":
        return h.strong.key(key).children(previewInlines(h, node.content));
      case "Strikethrough":
        return h.del.key(key).children(previewInlines(h, node.content));
      case "Link":
        return h.a
          .key(key)
          .attr("href", node.url)
          .attr("title", Option.getOrUndefined(node.title))
          .children(previewInlines(h, node.content));
      case "Image":
        return h.img
          .key(key)
          .attr("src", node.url)
          .attr("alt", node.alt)
          .attr("title", Option.getOrUndefined(node.title));
    }
  });

const previewHeading = (
  h: BlogCreateH,
  key: string,
  level: Markdown.Heading["level"],
  content: View.Children<typeof BlogCreateMessage.Type, never>,
) => {
  if (level === 1) return h.h1.key(key).class(H1).children(content);
  if (level === 2) return h.h2.key(key).class(H2).children(content);
  if (level === 3) return h.h3.key(key).class(H3).children(content);
  if (level === 4) return h.h4.key(key).children(content);
  if (level === 5) return h.h5.key(key).children(content);
  return h.h6.key(key).children(content);
};

/**
 * `react-markdown`'s block output with the page's element overrides. A list
 * item whose only block is a paragraph is a tight item, so its inline content
 * sits directly in the `<li>` as `remark-rehype` unwraps it; any other item
 * keeps its paragraphs.
 */
const previewBlocks = (
  h: BlogCreateH,
  blocks: readonly Markdown.Block[],
): View.Children<typeof BlogCreateMessage.Type, never> =>
  blocks.map((node, index) => {
    const key = String(index);
    switch (node._tag) {
      case "Heading":
        return previewHeading(
          h,
          key,
          node.level,
          previewInlines(h, node.content),
        );
      case "Paragraph":
        return h.p
          .key(key)
          .class(PARAGRAPH)
          .children(previewInlines(h, node.content));
      case "CodeBlock":
        return h.pre
          .key(key)
          .class(PRE_CODE)
          .children(
            h.code
              .class(INLINE_CODE)
              .children(
                highlightedCode(
                  h,
                  Option.getOrUndefined(node.language),
                  node.value,
                ),
              ),
          );
      case "List": {
        const items = node.items.map((item, itemIndex) => {
          const tight =
            item.blocks.length === 1 && item.blocks[0]?._tag === "Paragraph";
          return h.li
            .key(String(itemIndex))
            .children(
              tight && item.blocks[0]?._tag === "Paragraph"
                ? previewInlines(h, item.blocks[0].content)
                : previewBlocks(h, item.blocks),
            );
        });
        return node.isOrdered
          ? h.ol.key(key).children(items)
          : h.ul.key(key).children(items);
      }
      case "Blockquote":
        return h.blockquote
          .key(key)
          .class(BLOCKQUOTE)
          .children(previewBlocks(h, node.blocks));
      case "ThematicBreak":
        return h.hr.key(key);
      case "Table":
        return h.table
          .key(key)
          .children(
            h.thead.children(
              h.tr.children(
                node.headerRow.cells.map((cell, cellIndex) =>
                  h.th
                    .key(String(cellIndex))
                    .children(previewInlines(h, cell.content)),
                ),
              ),
            ),
            h.tbody.children(
              node.bodyRows.map((row, rowIndex) =>
                h.tr
                  .key(String(rowIndex))
                  .children(
                    row.cells.map((cell, cellIndex) =>
                      h.td
                        .key(String(cellIndex))
                        .children(previewInlines(h, cell.content)),
                    ),
                  ),
              ),
            ),
          );
      case "Island":
        return null;
    }
  });

const markdownPreview = (h: BlogCreateH, title: string, content: string) => {
  const document = MarkdownParser.parseMarkdown(
    content === "" ? "*Start typing to see preview...*" : content,
  );

  return h.div
    .class(PREVIEW_CARD)
    .attr("tabindex", "-1")
    .children(
      h.div
        .class(PREVIEW_HEADER)
        .children(
          h.div
            .class(PREVIEW_HEADER_ROW)
            .children(
              formGlyph(h, "ViewIcon", "h-4 w-4 text-primary"),
              h.h3.class("text-sm font-medium").children("Preview"),
            ),
        ),
      h.div
        .class(PREVIEW_BODY)
        .children(
          title === "" ? null : h.h1.class(PREVIEW_TITLE).children(title),
          h.div.class(PROSE).children(previewBlocks(h, document.blocks)),
        ),
    );
};

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const BlogCreateDef = Html.component({
  name: "MarketingBlogCreatePage",
  props: BlogCreateProps,
  model: BlogCreateModel,
  message: BlogCreateMessage,
});

export const BlogCreatePageNoDeps = BlogCreateDef.make({
  init: ($) =>
    $.set({
      title: "",
      slug: "",
      category: "",
      date: today(),
      content: DEFAULT_CONTENT,
    }).run(ListTeamMembers.make()),

  update: {
    UpdatedTitle: ($, { value }) =>
      $.evolve({ title: value, slug: slugFromTitle(value) }),
    UpdatedSlug: ($, { value }) => $.evolve({ slug: value }),
    UpdatedCategory: ($, { value }) => $.evolve({ category: value }),
    UpdatedDate: ($, { value }) => $.evolve({ date: value }),
    UpdatedContent: ($, { value }) => $.evolve({ content: value }),
    // The preview does not post: the create endpoint needs the author ids and
    // the multipart image the React form collects.
    PressedSubmit: ($) => $.model,
    LoadedTeamMembers: ($) => $.model,
    FailedLoadTeamMembers: ($) =>
      $.run(
        NotifyToast.make({
          kind: "error",
          message: "Failed to load team members",
        }),
      ),
  },

  view: (h, model) =>
    h.div.class(PAGE).children(
      h.div
        .class(CARD)
        .attr("tabindex", "-1")
        .children(
          h.div
            .class(CARD_HEADER)
            .children(
              h.div
                .class("flex items-center gap-3")
                .children(
                  formGlyph(h, "File01Icon", "h-6 w-6 text-primary"),
                  h.h1
                    .class("text-2xl font-bold")
                    .children("Create New Blog Post"),
                ),
              h.p
                .class("mt-2 text-foreground-600")
                .children(
                  "Write and publish a new blog post for your audience",
                ),
            ),
          h.div.class(CARD_BODY).children(
            h.form
              .class("space-y-6")
              .on("submit", BlogCreateMessage.PressedSubmit(), {
                preventDefault: true,
              })
              .children(
                h.div.class("grid grid-cols-1 gap-4 md:grid-cols-2").children(
                  textField(h, {
                    id: "blog-title",
                    name: "title",
                    label: "Title",
                    placeholder: "Enter blog post title",
                    value: model.title,
                    onInput: (value) =>
                      BlogCreateMessage.UpdatedTitle({ value }),
                  }),
                  textField(h, {
                    id: "blog-slug",
                    name: "slug",
                    label: "Slug",
                    placeholder: "auto-generated-from-title",
                    description: "URL-friendly version of the title",
                    value: model.slug,
                    onInput: (value) =>
                      BlogCreateMessage.UpdatedSlug({ value }),
                  }),
                ),
                h.div.class("grid grid-cols-1 gap-4 md:grid-cols-2").children(
                  textField(h, {
                    id: "blog-category",
                    name: "category",
                    label: "Category",
                    placeholder:
                      "Enter category (e.g., AI Technology, Product Update)",
                    value: model.category,
                    onInput: (value) =>
                      BlogCreateMessage.UpdatedCategory({ value }),
                  }),
                  textField(h, {
                    id: "blog-date",
                    name: "date",
                    label: "Date",
                    type: "date",
                    value: model.date,
                    startContent: formGlyph(
                      h,
                      "CalendarIcon",
                      "h-4 w-4 text-foreground-400",
                    ),
                    onInput: (value) =>
                      BlogCreateMessage.UpdatedDate({ value }),
                  }),
                ),
                authorsField(h),
                featuredImage(h),
                h.div
                  .class("space-y-4")
                  .children(
                    h.label
                      .class("text-sm font-medium text-foreground")
                      .attr("for", "textarea-blogpost")
                      .children(
                        "Content ",
                        h.span.class("text-danger").children("*"),
                      ),
                    h.div
                      .class("grid grid-cols-1 gap-4 lg:grid-cols-2")
                      .children(
                        h.div.children(contentField(h, model.content)),
                        h.div
                          .class("hidden lg:block")
                          .children(
                            markdownPreview(h, model.title, model.content),
                          ),
                      ),
                  ),
                h.div
                  .class("flex justify-end gap-3 pt-4")
                  .children(
                    h.button
                      .attr("type", "button")
                      .attr("tabindex", "0")
                      .class(BUTTON_FLAT)
                      .children("Cancel"),
                    h.button
                      .attr("type", "submit")
                      .attr("tabindex", "0")
                      .class(BUTTON_PRIMARY)
                      .children("Create Blog Post"),
                  ),
              ),
          ),
        ),
    ),
});

export const BlogCreatePage = BlogCreatePageNoDeps.pipe(
  Component.provide([ListTeamMembers.layer, NotifyToast.layer]),
);
