import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

/**
 * `/thanks`, ported 1:1 from
 * `apps/web/src/features/thanks/components/Thanks.tsx` and `ToolCard.tsx`.
 *
 * The React route fetches title/favicon metadata for every tool server-side
 * and hands it to the client component, so the Effect page takes the same
 * `tools`, `toolCategories` and `toolsMetadata` as props: one source of truth,
 * identical data on both branches.
 *
 * ToolCard's HeroUI Tooltip only exists on hover and is not ported; the
 * favicon brightness check (canvas sample then `invert`) is not ported either,
 * so an unusually dark favicon may differ. Both gaps are in the route report.
 */

const ToolSchema = Schema.Struct({
  name: Schema.String,
  url: Schema.String,
  description: Schema.String,
  category: Schema.String,
});

const OptionalText = Schema.optional(Schema.NullOr(Schema.String));

const ToolMetadataSchema = Schema.Struct({
  title: OptionalText,
  description: OptionalText,
  favicon: OptionalText,
  website_name: OptionalText,
  website_image: OptionalText,
  url: Schema.String,
});

export type Tool = typeof ToolSchema.Type;
export type ToolMetadata = typeof ToolMetadataSchema.Type;

const ThanksProps = Schema.Struct({
  tools: Schema.Array(ToolSchema),
  categories: Schema.Array(Schema.String),
  metadata: Schema.Record(Schema.String, ToolMetadataSchema),
});

export type ThanksProps = typeof ThanksProps.Type;

const ThanksModel = Schema.Struct({});

export type ThanksModel = typeof ThanksModel.Type;

/** The page has no controls; the branch exists so `update` stays total. */
export const ThanksMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

/** `getImageDimensions("/images/logos/logo.webp")`. */
const LOGO = { width: 2442, height: 2400 } as const;

/**
 * Next's optimized 80x80 logo settles at this height, as on /about (same src
 * and attributes); pinning it keeps the heading below aligned.
 */
const LOGO_HEIGHT = "78.328125px";

const GLOBAL_ICON =
  "M9.6774 20.4854C10.4172 20.6874 11.196 20.7953 11.9999 20.7953C12.6912 20.7953 13.3638 20.7155 14.0091 20.5647C14.3306 19.9604 14.4775 19.4829 14.5302 19.102C14.6016 18.5854 14.508 18.1914 14.3585 17.8254C14.2833 17.6414 14.1801 17.4374 14.0819 17.2432C13.983 17.0476 13.8666 16.8161 13.7801 16.5733C13.5892 16.0372 13.5393 15.4283 13.8975 14.7419C14.1584 14.2419 14.5366 13.9512 14.9898 13.8082C15.3374 13.6986 15.8201 13.6782 16.1266 13.6653C16.8011 13.6345 17.5352 13.5788 18.4362 12.9313C19.2406 12.3532 20.0494 12.1908 20.7913 12.2677C20.794 12.1787 20.7953 12.0894 20.7953 11.9998C20.7953 9.99659 20.1256 8.14977 18.9979 6.67104C18.499 6.85572 18.0137 7.16637 17.6313 7.6613C16.8186 8.71328 15.947 9.36044 15.0629 9.62061C14.1617 9.88578 13.3113 9.72801 12.6318 9.28826C11.6257 8.6371 11.4957 7.72704 11.4106 7.13112C11.3642 6.81973 11.308 6.52824 11.2243 6.37339C11.1545 6.24438 11.0278 6.08989 10.7126 5.93687C9.92003 5.55219 9.47088 4.84869 9.31508 4.09078C9.2847 3.94297 9.26517 3.79255 9.256 3.64082C6.05004 4.69255 3.65676 7.53724 3.26186 10.9892C3.80213 11.3049 4.42069 11.5179 5.08862 11.5179C5.75473 11.5179 6.32876 11.5491 6.8109 11.6394C7.29414 11.7299 7.73803 11.8892 8.09849 12.1844C8.84871 12.7987 8.95825 13.7612 8.95825 14.7515C8.95825 15.7705 8.96028 16.1995 9.01499 16.5654C9.06741 16.9159 9.16933 17.2163 9.43632 17.9815C9.59044 18.4232 9.80443 19.0503 9.79221 19.7263C9.78764 19.979 9.75194 20.2334 9.6774 20.4854ZM1.25103 11.8408C1.25026 11.8937 1.24988 11.9467 1.24988 11.9998C1.24988 17.9369 6.06282 22.7498 11.9999 22.7498C12.7904 22.7498 13.5609 22.6645 14.3028 22.5026L14.3213 22.4988C18.6649 21.5427 22.0225 17.9619 22.6464 13.502C22.648 13.4909 22.6493 13.4799 22.6503 13.4688C22.716 12.9885 22.7499 12.4981 22.7499 11.9998C22.7499 6.06276 17.9369 1.24982 11.9999 1.24982H11.9998C11.9547 1.24982 11.9097 1.2501 11.8648 1.25066C6.04293 1.32234 1.3354 6.022 1.25103 11.8408Z";

const GlobalIcon = <M>(h: H<M>) =>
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
    .class("h-5 w-5 text-zinc-500")
    .children(
      h.path
        .attr("d", GLOBAL_ICON)
        .attr("fill", "currentColor")
        .attr("fill-rule", "evenodd"),
    );

const ToolCard = <M>(h: H<M>, tool: Tool, metadata: ToolMetadata | undefined) =>
  h.a
    .attr("href", tool.url)
    .attr("target", "_blank")
    .attr("rel", "noopener noreferrer")
    .class(
      "group flex items-center gap-3 rounded-2xl bg-zinc-900 px-4 py-3 transition-colors duration-200 hover:border-primary/50 hover:bg-zinc-800/50",
    )
    .children(
      h.div
        .class(
          `relative flex h-8 w-8 items-center justify-center overflow-hidden rounded-lg ${metadata?.favicon ? "" : "bg-zinc-800"}`,
        )
        .children(
          metadata?.favicon
            ? h.img
                .attr("width", "100")
                .attr("height", "100")
                .attr("alt", `${tool.name} favicon`)
                .attr("src", metadata.favicon)
                .class("h-6 w-6 object-contain")
            : GlobalIcon(h),
        ),
      h.span
        .class(
          "font-medium text-zinc-200 transition-colors group-hover:text-white",
        )
        .children(tool.name),
    );

const ThanksPageDef = Html.component({
  name: "MarketingThanksPage",
  props: ThanksProps,
  model: ThanksModel,
  message: ThanksMessage,
});

export const ThanksPageNoDeps = ThanksPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) =>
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
              .attr("width", String(LOGO.width))
              .attr("height", String(LOGO.height))
              .class(
                "absolute inset-0 h-full w-full scale-110 object-contain grayscale",
              ),
          ),
        h.div
          .class("relative w-full max-w-(--breakpoint-xl) space-y-12")
          .children(
            h.div
              .class("space-y-6 text-center")
              .children(
                h.div
                  .class("flex w-full justify-center")
                  .children(
                    h.img
                      .attr("src", "/images/logos/logo.webp")
                      .attr("alt", "GAIA Logo")
                      .attr("width", "80")
                      .attr("height", "80")
                      .style({ height: LOGO_HEIGHT }),
                  ),
                h.div
                  .class("space-y-4")
                  .children(
                    h.h1
                      .class(
                        "text-4xl font-bold tracking-tight text-white md:text-5xl",
                      )
                      .children("Tools We Love"),
                    h.p
                      .class(
                        "mx-auto max-w-2xl text-lg font-light leading-relaxed text-foreground-500",
                      )
                      .children(
                        "GAIA is built on the shoulders of giants. This page exists to celebrate open-source culture and the incredible tools that make building great software possible. These projects inspire us daily, and we want to raise awareness for just how amazing they are.",
                      ),
                  ),
              ),
            h.div.class("space-y-12").children(
              h.props.categories.map((category) => {
                const categoryTools = h.props.tools.filter(
                  (tool) => tool.category === category,
                );
                if (categoryTools.length === 0) return null;
                return h.section
                  .class("space-y-4")
                  .children(
                    h.div
                      .class("flex items-center gap-3")
                      .children(
                        h.h2
                          .class("text-xl font-semibold text-white")
                          .children(category),
                        h.span
                          .class(
                            "rounded-full bg-zinc-800 p-1 px-1.5 aspect-square flex items-center justify-center text-sm text-zinc-400 size-7",
                          )
                          .children(String(categoryTools.length)),
                      ),
                    h.div
                      .class(
                        "grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4",
                      )
                      .children(
                        categoryTools.map((tool) =>
                          ToolCard(h, tool, h.props.metadata[tool.url]),
                        ),
                      ),
                  );
              }),
            ),
            h.div
              .class("border-t border-zinc-800 pt-12 text-center")
              .children(
                h.p
                  .class("text-sm text-foreground-500")
                  .children(
                    "Thank you to all the maintainers, contributors, and communities behind these amazing projects.",
                  ),
              ),
          ),
      ),
});

/** Nothing to provide: the page reads its tools and metadata from props. */
export const ThanksPage = ThanksPageNoDeps;
