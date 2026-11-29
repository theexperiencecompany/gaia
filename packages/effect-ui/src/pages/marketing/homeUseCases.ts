import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { HomeGlyph } from "./homeChatDemos";

/**
 * The `/` use-case grid, ported from
 * apps/web/src/features/use-cases/components/UseCaseSection.tsx and
 * apps/web/src/features/workflows/components/shared/UnifiedWorkflowCard.tsx
 * (the `explore` variant the landing page renders).
 *
 * The React section reads `/workflows/explore` through React Query and
 * `toUseCase`, then draws each card's integration icons through
 * `getToolCategoryIcon`. This page takes the same catalogue with every icon
 * already resolved to an image URL or an SVG path, so the package carries no
 * icon registry and the web route stays the single reader of that config.
 */

const GlyphPathSchema = Schema.Struct({
  d: Schema.String,
  fillRule: Schema.optionalKey(Schema.Literal("evenodd")),
});

/** One integration tile: an image, or inlined path data, with its colours. */
export const HomeIconSchema = Schema.Struct({
  /** Image URL for a raster/SVG integration logo; null for a glyph. */
  src: Schema.NullOr(Schema.String),
  /** Glyph paths when `src` is null. */
  paths: Schema.Array(GlyphPathSchema),
  /** SVG fill / icon colour, e.g. "#e4e4e7". */
  color: Schema.String,
  /** Tile background, e.g. "#3f3f46". */
  background: Schema.String,
});

export type HomeIcon = typeof HomeIconSchema.Type;

export const HomeUseCaseSchema = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  description: Schema.String,
  href: Schema.NullOr(Schema.String),
  categories: Schema.Array(Schema.String),
  /** The card's user-chosen icon, which replaces the step icons when set. */
  accent: Schema.NullOr(HomeIconSchema),
  /** First three step-category icons, in first-seen order. */
  stepIcons: Schema.Array(HomeIconSchema),
  /** Step categories beyond the third, drawn as a "+N" tile. */
  overflow: Schema.Number,
  executions: Schema.Number,
});

export type HomeUseCase = typeof HomeUseCaseSchema.Type;

/** `formatRunCount` from @shared/utils, inlined for the label only. */
const formatRunCount = (count: number): string => {
  if (count === 0) return "Never run";
  if (count === 1) return "Ran once";
  const thousands = count / 1000;
  const compact =
    thousands % 1 === 0 ? thousands.toFixed(0) : thousands.toFixed(1);
  return `${compact}k runs`;
};

const IconTile = <M>(h: H<M>, icon: HomeIcon): View.Content<M, never> => {
  const glyph =
    icon.src === null
      ? h.svg
          .attr("xmlns", "http://www.w3.org/2000/svg")
          .attr("width", "25")
          .attr("height", "25")
          .attr("viewBox", "0 0 24 24")
          .attr("fill", "currentColor")
          .attr("stroke", "none")
          .attr("stroke-width", "0")
          .attr("stroke-linecap", "round")
          .attr("stroke-linejoin", "round")
          .style({ color: icon.color })
          .children(
            icon.paths.map((path, index) => {
              const element = h.path
                .key(String(index))
                .attr("d", path.d)
                .attr("fill", "currentColor");
              return path.fillRule === undefined
                ? element
                : element.attr("fill-rule", path.fillRule);
            }),
          )
      : h.img
          .attr("src", icon.src)
          .attr("alt", "Icon")
          .attr("width", "75")
          .attr("height", "75")
          .class("aspect-square rounded-[18%] object-contain")
          .style({ width: "25px", height: "25px" });

  return h.div
    .class("relative rounded-lg p-1")
    .children(
      h.div
        .class("absolute inset-0 rounded-lg")
        .style({ backgroundColor: icon.background }),
      h.div.class("relative").children(glyph),
    );
};

const WorkflowIcons = <M>(
  h: H<M>,
  useCase: HomeUseCase,
): View.Content<M, never> => {
  if (useCase.accent !== null) {
    return h.div
      .class("flex min-h-8 items-center")
      .children(
        h.div
          .class("relative flex min-w-8 items-center justify-center")
          .children(IconTile(h, useCase.accent)),
      );
  }

  return h.div.class("flex min-h-8 items-center -space-x-1.5").children(
    useCase.stepIcons.map((icon, index) =>
      h.div
        .key(String(index))
        .class("relative flex min-w-8 items-center justify-center")
        .style({
          rotate:
            useCase.stepIcons.length > 1
              ? index % 2 === 0
                ? "8deg"
                : "-8deg"
              : "0deg",
          zIndex: String(index),
        })
        .children(IconTile(h, icon)),
    ),
    useCase.overflow > 0
      ? h.div
          .class(
            "z-0 flex items-center justify-center rounded-lg bg-zinc-700/60 text-foreground-500",
          )
          .style({
            width: "32px",
            height: "32px",
            minWidth: "32px",
            minHeight: "32px",
            fontSize: "12.5px",
          })
          .children(`+${useCase.overflow}`)
      : null,
  );
};

/** HeroUI Button, `color="primary" size="sm" variant="solid"`, "Create". */
const CREATE_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 text-tiny gap-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover font-medium rounded-xl";

const UseCaseCard = <M>(
  h: H<M>,
  useCase: HomeUseCase,
): View.Content<M, never> =>
  h.div.key(useCase.id).children(
    h.div
      .class(
        "group relative z-1 flex h-full min-h-fit w-full flex-col gap-2 rounded-3xl outline-1 bg-zinc-800/40 outline-zinc-800/50 backdrop-blur-lg p-4 transition-all select-none cursor-pointer hover:bg-zinc-700/50",
      )
      .attr("role", "button")
      .attr("tabindex", "0")
      .children(
        useCase.href === null
          ? null
          : h.a
              .attr("href", useCase.href)
              .attr("aria-label", useCase.title)
              .class("absolute inset-0 z-[1] rounded-3xl"),
        h.div
          .class("flex items-start justify-between")
          .children(
            h.div
              .class("flex items-center gap-2")
              .children(WorkflowIcons(h, useCase)),
            h.div.class("flex items-center gap-2"),
          ),
        h.div.children(
          h.div
            .class("flex items-center gap-2")
            .children(
              h.h3
                .class("line-clamp-2 text-lg font-medium")
                .children(useCase.title),
            ),
          h.div
            .class("mt-1 line-clamp-2 min-h-8 flex-1 text-xs text-zinc-500")
            .children(useCase.description),
        ),
        h.div
          .class("mt-auto")
          .children(
            h.div
              .class("mt-1 flex items-center justify-between gap-2")
              .children(
                h.div
                  .class("min-w-0 space-y-1")
                  .children(
                    useCase.executions > 0
                      ? h.div
                          .class(
                            "flex items-center gap-1 text-xs text-zinc-500",
                          )
                          .children(
                            HomeGlyph(h, "PlayIcon", 15, "w-4 text-zinc-500"),
                            h.span
                              .class("text-nowrap")
                              .children(formatRunCount(useCase.executions)),
                          )
                      : null,
                  ),
                h.div
                  .class("flex items-center gap-3")
                  .children(
                    h.span
                      .class("relative z-[2]")
                      .children(
                        h.button
                          .attr("type", "button")
                          .class(CREATE_BUTTON)
                          .children("Create"),
                      ),
                  ),
              ),
          ),
      ),
  );

const CATEGORY_CHIP =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full cursor-pointer capitalize font-light! backdrop-blur-2xl!";
const SELECTED_CHIP = `${CATEGORY_CHIP} bg-primary text-primary-foreground`;
const UNSELECTED_CHIP = `${CATEGORY_CHIP} bg-white/5! text-foreground-500`;

const StarAwardGlyph = <M>(h: H<M>): View.Content<M, never> =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "18")
    .attr("height", "18")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class("max-h-[80%]")
    .children(
      h.path
        .attr("fill-rule", "evenodd")
        .attr(
          "d",
          "M12 1.25C7.71979 1.25 4.25 4.71979 4.25 9C4.25 13.2802 7.71979 16.75 12 16.75C16.2802 16.75 19.75 13.2802 19.75 9C19.75 4.71979 16.2802 1.25 12 1.25ZM13.3085 6.69696L12.3787 4.79121C12.221 4.46803 11.779 4.46803 11.6213 4.79121L10.6915 6.69696C10.6298 6.82345 10.5139 6.91149 10.3797 6.93382L8.35863 7.27004C8.01609 7.32702 7.87959 7.76547 8.12453 8.02201L9.57138 9.53737C9.66722 9.63775 9.71141 9.77992 9.69029 9.91997L9.37139 12.0349C9.31738 12.393 9.6749 12.6641 9.98419 12.4995L11.8071 11.5295C11.9283 11.465 12.0717 11.465 12.1929 11.5295L14.0158 12.4995C14.3251 12.6641 14.6826 12.393 14.6286 12.0349L14.3097 9.91997C14.2886 9.77992 14.3328 9.63775 14.4286 9.53737L15.8755 8.02201C16.1204 7.76547 15.9839 7.32702 15.6414 7.27004L13.6203 6.93382C13.4861 6.91149 13.3702 6.82345 13.3085 6.69696ZM5.24649 14.9492L3.69899 18.1217C3.55852 18.4095 3.42363 18.686 3.3446 18.9167C3.29073 19.0739 3.22036 19.3236 3.26325 19.5979C3.26752 19.6907 3.28808 19.7626 3.30147 19.8025C3.34418 19.9297 3.49692 20.1183 3.60384 20.1943C3.87895 20.3898 4.22826 20.4492 4.52787 20.4577C4.8535 20.4669 5.23131 20.419 5.64606 20.3069C5.99621 20.2122 6.20535 20.1566 6.36367 20.1305C6.54695 20.0918 6.63039 20.1953 6.6492 20.2519C6.71828 20.3825 6.79338 20.5691 6.92198 20.8936C7.10495 21.3552 7.30423 21.7516 7.51887 22.0523C7.70261 22.3097 8.01946 22.673 8.48759 22.7421C8.56392 22.7533 8.64154 22.7527 8.7177 22.7403C9.24251 22.6548 9.50451 22.2269 9.63274 21.9838C9.77246 21.7189 9.90931 21.3562 10.059 20.9595L11.1896 17.9641C8.82763 17.7533 6.72824 16.63 5.24649 14.9492ZM13.9412 20.9596L12.8105 17.9642C15.1725 17.7534 17.2719 16.63 18.7536 14.9492L20.3012 18.1218C20.4417 18.4097 20.5766 18.6861 20.6556 18.9168C20.7095 19.0741 20.7798 19.3238 20.7369 19.5981C20.7327 19.6908 20.7121 19.7627 20.6987 19.8026C20.656 19.9298 20.5033 20.1185 20.3963 20.1944C20.1212 20.3899 19.7719 20.4494 19.4723 20.4579C19.1467 20.4671 18.7689 20.4192 18.3541 20.307C18.004 20.2124 17.7948 20.1568 17.6365 20.1306C17.4532 20.0919 17.3698 20.1954 17.351 20.252C17.2819 20.3826 17.2068 20.5692 17.0782 20.8937C16.8952 21.3554 16.696 21.7517 16.4813 22.0524C16.2976 22.3098 15.9807 22.6731 15.5126 22.7422C15.4363 22.7535 15.3586 22.7529 15.2825 22.7405C14.7577 22.655 14.4957 22.227 14.3674 21.9839C14.2277 21.7191 14.0909 21.3564 13.9412 20.9596Z",
        )
        .attr("fill", "currentColor"),
    );

const CategoryChip = <M>(
  h: H<M>,
  category: string,
  selected: boolean,
): View.Content<M, never> =>
  h.div
    .key(category)
    .class("shrink-0")
    .style({ animation: `none`, transition: "none" })
    .children(
      h.div
        .class(selected ? SELECTED_CHIP : UNSELECTED_CHIP)
        .children(
          category === "featured" ? StarAwardGlyph(h) : null,
          h.span
            .class("flex-1 text-inherit font-normal px-2")
            .children(
              category === "all"
                ? "All"
                : category === "featured"
                  ? "Featured"
                  : category === "workflows"
                    ? "Your Workflows"
                    : category,
            ),
        ),
    );

export const HomeUseCaseGrid = <M>(
  h: H<M>,
  options: {
    readonly useCases: readonly HomeUseCase[];
    readonly categories: readonly string[];
  },
): View.Content<M, never> =>
  h.div
    .class("w-full")
    .children(
      h.div
        .class(
          "mb-6 flex flex-nowrap overflow-x-auto [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden mx-auto w-fit max-w-full items-center gap-2",
        )
        .children(
          options.categories.map((category) =>
            CategoryChip(h, category, category === "featured"),
          ),
        ),
      options.useCases.length === 0
        ? h.div.class("flex h-48 items-center justify-center")
        : h.div
            .class(
              "mx-auto grid max-w-7xl grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-3",
            )
            .children(
              options.useCases.map((useCase) =>
                h.div
                  .key(useCase.id)
                  .style({ opacity: "1", transform: "none" })
                  .children(UseCaseCard(h, useCase)),
              ),
            ),
    );
