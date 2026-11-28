import type { View } from "@effect/ui";
import { UiSchema } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";

/**
 * The document shape /privacy and /terms render: the React pages are nested
 * h1/h2/h3/p/ul/li/strong/br/a with per-node Tailwind classes, so the copy is
 * stored as blocks instead of hundreds of builder calls. Each block keeps the
 * exact className its React counterpart passes.
 */

export type Inline =
  | string
  | { readonly _tag: "Strong"; readonly children: readonly Inline[] }
  | {
      readonly _tag: "Link";
      readonly href: string;
      readonly className: string;
      readonly external: boolean;
      readonly children: readonly Inline[];
    }
  | { readonly _tag: "Break" };

export type Block =
  | {
      readonly _tag: "Heading";
      readonly level: 1 | 2 | 3;
      readonly className: string;
      readonly id: string | null;
      readonly children: readonly Inline[];
    }
  | {
      readonly _tag: "Paragraph";
      readonly className: string;
      readonly children: readonly Inline[];
    }
  | {
      readonly _tag: "List";
      readonly className: string;
      readonly items: ReadonlyArray<readonly Inline[]>;
    }
  | {
      readonly _tag: "Group";
      readonly className: string;
      readonly blocks: readonly Block[];
    };

export const strong = (...children: readonly Inline[]): Inline => ({
  _tag: "Strong",
  children,
});

export const link = (
  href: string,
  children: readonly Inline[],
  external = false,
  className = "text-blue-500 underline",
): Inline => ({ _tag: "Link", href, className, external, children });

/** HeroUI's Link base classes plus the call site's `className`. */
export const heroLink = (
  href: string,
  children: readonly Inline[],
  external = false,
): Inline =>
  link(href, children, external, `${HERO_LINK} text-blue-500 underline`);

const HERO_LINK =
  "relative inline-flex items-center tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-medium hover:opacity-hover active:opacity-disabled transition-opacity";

export const breakLine: Inline = { _tag: "Break" };

export const heading = (
  level: 1 | 2 | 3,
  className: string,
  children: readonly Inline[],
  id: string | null = null,
): Block => ({ _tag: "Heading", level, className, id, children });

export const paragraph = (
  className: string,
  children: readonly Inline[],
): Block => ({ _tag: "Paragraph", className, children });

export const list = (
  className: string,
  items: ReadonlyArray<readonly Inline[]>,
): Block => ({ _tag: "List", className, items });

export const group = (className: string, blocks: readonly Block[]): Block => ({
  _tag: "Group",
  className,
  blocks,
});

// ---------------------------------------------------------------------------
// Renderer
// ---------------------------------------------------------------------------

/** Both legal pages are static; the branch exists so `update` stays total. */
export const LegalMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

type InlineChild<M> = string | View.Content<M, never>;

const inline = <M>(h: H<M>, content: readonly Inline[]): InlineChild<M>[] =>
  content.map((node): InlineChild<M> => {
    if (typeof node === "string") return node;
    if (node._tag === "Break") return h.br;
    if (node._tag === "Strong") {
      return h.strong.children(inline(h, node.children));
    }
    return h.a
      .attr("href", node.href)
      .attr("class", node.className)
      .attr("target", node.external ? "_blank" : undefined)
      .attr("rel", node.external ? "noopener noreferrer" : undefined)
      .children(inline(h, node.children));
  });

const block = <M>(h: H<M>, node: Block): View.Content<M, never> => {
  switch (node._tag) {
    case "Heading":
      if (node.level === 1) {
        return h.h1
          .attr("id", node.id ?? undefined)
          .class(node.className)
          .children(inline(h, node.children));
      }
      if (node.level === 2) {
        return h.h2
          .attr("id", node.id ?? undefined)
          .class(node.className)
          .children(inline(h, node.children));
      }
      return h.h3
        .attr("id", node.id ?? undefined)
        .class(node.className)
        .children(inline(h, node.children));
    case "Paragraph":
      return h.p.class(node.className).children(inline(h, node.children));
    case "List":
      return h.ul
        .class(node.className)
        .children(node.items.map((item) => h.li.children(inline(h, item))));
    case "Group":
      return h.div
        .class(node.className)
        .children(node.blocks.map((child) => block(h, child)));
  }
};

/** The blocks as one fragment: the React sections render siblings, not a wrapper. */
export const renderBlocks = <M>(
  h: H<M>,
  blocks: readonly Block[],
): readonly View.Content<M, never>[] => blocks.map((node) => block(h, node));
