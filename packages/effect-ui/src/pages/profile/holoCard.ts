import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import {
  STAMP_NATURAL_HEIGHT,
  STAMP_NATURAL_WIDTH,
  STAMP_OUTER_PATH_D,
} from "./stampShape";

/**
 * `apps/web/src/components/ui/holo-card/`'s resting card: `HoloCard.tsx` with
 * `FrontCardContent`, `BackCardContent`, `BackCardFooter`, `CardOverlay`,
 * `LogoHeader`, `RotatingExperienceLogo` and the styled component in
 * `apps/web/src/app/styles/holo-card.styles.ts`.
 *
 * The `react-parallax-tilt` wrapper and the styled card are plain `div`s here.
 * The styled card's `:before` and `:after` sheen are two absolutely positioned
 * children with the same gradients, blend mode and opacity, because the HTML
 * vocabulary has no pseudo elements. Both animation rules (the 12s holo sweep
 * and the 22s logo spin) need `@keyframes`, which a route preview cannot
 * declare without touching `globals.css`; each layer paints the keyframes' 0%
 * frame instead.
 *
 * `useId`'s clip-path id becomes one fixed id, since a route renders one card.
 * The invalid `box-shadow` value in the styled component never parses, so the
 * card paints without a shadow, exactly as React does.
 */

export const CARD_IMAGES = {
  LOGO_WHITE: "/brand/gaia_logo.png",
  EXPERIENCE_LOGO: "/brand/experience_logo_white.png",
} as const;

const HOUSES: Readonly<Record<string, string>> = {
  frostpeak: "/images/wallpapers/holo/frostpeak.jpg",
  greenvale: "/images/wallpapers/holo/greenvale.jpg",
  mistgrove: "/images/wallpapers/holo/mistgrove.png",
  bluehaven: "/images/wallpapers/holo/bluehaven.jpg",
};

/** `getHouseImage`: an unknown or missing house falls back to bluehaven. */
export const getHouseImage = (house: string | undefined | null): string =>
  (house !== undefined && house !== null && house.toLowerCase() in HOUSES
    ? HOUSES[house.toLowerCase()]
    : undefined) ??
  HOUSES.bluehaven ??
  "";

const CONTENT_WRAPPER =
  "pointer-events-none absolute z-2 flex h-full w-full flex-col items-start justify-end p-9 text-white transition";
const CONTENT_WRAPPER_BACK =
  "pointer-events-none absolute z-2 flex h-full w-full flex-col items-start justify-between gap-4 p-9 text-white";
const INFO_BOX =
  "relative flex w-full flex-col gap-1 overflow-hidden rounded-2xl bg-black/20 p-3 backdrop-blur-md";
const INFO_BOX_BACK =
  "relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl bg-black/20 p-4 backdrop-blur-md";
const FOOTER_BOX =
  "flex w-full shrink-0 items-center justify-between rounded-xl bg-black/20 p-3 backdrop-blur-md";
const OVERLAY = "pointer-events-none absolute inset-0 z-3";

const CLIP_ID = "holo-card-stamp-clip";

const STAMP_BORDER_STYLE = {
  position: "absolute",
  inset: "22px",
  border: "4px solid rgba(255, 255, 255, 0.92)",
  borderRadius: "0",
  pointerEvents: "none",
  zIndex: "4",
  boxSizing: "border-box",
} as const;

/** The `:before` layer's first animation frame. */
const SHEEN_STYLE = {
  position: "absolute",
  left: "0",
  right: "0",
  top: "0",
  bottom: "0",
  backgroundPosition: "50% 50%",
  backgroundRepeat: "no-repeat",
  backgroundSize: "300% 300%",
  mixBlendMode: "color-dodge",
  opacity: "0.5",
  zIndex: "1",
  filter: "brightness(0.5) contrast(1)",
  backgroundImage:
    "linear-gradient(115deg, transparent 0%, #54a29e 25%, transparent 47%, transparent 53%, #a79d66 75%, transparent 100%)",
} as const;

/** The sparkles `:after` layer's first animation frame. */
const SPARKLE_STYLE = {
  position: "absolute",
  left: "0",
  right: "0",
  top: "0",
  bottom: "0",
  backgroundPosition: "0% 0%",
  backgroundRepeat: "no-repeat",
  backgroundSize: "180%",
  mixBlendMode: "color-dodge",
  opacity: "0.75",
  zIndex: "1",
  filter: "brightness(1.2) contrast(1.25)",
  backgroundImage:
    "url('https://assets.codepen.io/13471/sparkles.gif'), linear-gradient(125deg, #ff008450 15%, #fca40040 30%, #ffff0030 40%, #00ff8a20 60%, #00cfff40 70%, #cc4cfa50 85%)",
} as const;

export interface HoloCardData {
  readonly house: string;
  readonly name: string;
  readonly personalityPhrase: string;
  readonly userBio: string;
  readonly accountNumber: string;
  readonly memberSince: string;
  readonly overlayColor: string;
  readonly overlayOpacity: number;
}

const rotatingLogo = <M>(h: H<M>, size: number) => {
  const cx = size / 2;
  const imgSize = Math.round(size * 0.56);
  const r = size * 0.46;
  const circumference = 2 * Math.PI * r;
  const fontSize = Math.max(8, Math.round(size * 0.12));
  const pathId = "holo-ring-path";
  const circlePath = `M ${cx} ${cx - r} a ${r} ${r} 0 1 1 0 ${2 * r} a ${r} ${r} 0 1 1 0 ${-2 * r}`;
  const text = "The Experience Company  •   ";

  return h.div
    .attr("aria-hidden", "true")
    .style({
      position: "relative",
      width: `${size}px`,
      height: `${size}px`,
      pointerEvents: "none",
    })
    .children(
      h.svg
        .attr("viewBox", `0 0 ${size} ${size}`)
        .attr("width", String(size))
        .attr("height", String(size))
        .style({
          position: "absolute",
          inset: "0",
          transformOrigin: "center center",
          overflow: "visible",
        })
        .children(
          h.defs.children(
            h.path
              .attr("id", pathId)
              .attr("d", circlePath)
              .attr("fill", "none"),
          ),
          h.svgText
            .attr("fill", "rgba(255,255,255,0.95)")
            .attr("font-size", String(fontSize))
            .style({
              fontFamily: "var(--font-aeonik), system-ui, sans-serif",
              fontWeight: "600",
            })
            .children(
              h.textPath
                .attr("href", `#${pathId}`)
                .attr("startOffset", "0")
                .attr("textLength", String(circumference))
                .attr("lengthAdjust", "spacingAndGlyphs")
                .children(`${text}${text}`),
            ),
        ),
      h.img
        .attr("src", CARD_IMAGES.EXPERIENCE_LOGO)
        .attr("alt", "")
        .attr("width", String(imgSize))
        .attr("height", String(imgSize))
        .attr("loading", "eager")
        .style({
          position: "absolute",
          top: "50%",
          left: "50%",
          transform: "translate(-50%, -50%)",
        }),
    );
};

const logoHeader = <M>(h: H<M>) =>
  h.div.class("absolute top-8 left-0 flex w-full items-center px-8").children(
    h.div
      .class(
        "flex items-center gap-2 rounded-full bg-black/20 py-1.5 pr-4 pl-2 backdrop-blur-md",
      )
      .children(
        h.img
          .attr("src", CARD_IMAGES.LOGO_WHITE)
          .attr("alt", "GAIA")
          .attr("width", "28")
          .attr("height", "28")
          .attr("loading", "eager")
          .class("object-contain"),
        h.span
          .class("text-2xl tracking-wide text-white")
          .style({
            fontFamily: "var(--font-aeonik), system-ui, sans-serif",
            fontWeight: "700",
          })
          .children("GAIA"),
      ),
  );

const frontContent = <M>(h: H<M>, data: HoloCardData) =>
  h.div.class(CONTENT_WRAPPER).children(
    logoHeader(h),
    h.div
      .style({
        position: "absolute",
        right: "32px",
        bottom: "32px",
        zIndex: "3",
        pointerEvents: "none",
      })
      .children(rotatingLogo(h, 96)),
    h.div
      .class(INFO_BOX)
      .children(
        h.div.class("font-serif text-4xl text-white").children(data.name),
        h.div
          .class("mb-10 font-light text-white italic")
          .children(data.personalityPhrase),
        h.div
          .class("flex w-full items-center justify-between")
          .children(
            h.div
              .class("flex flex-col items-start gap-1")
              .children(
                h.span
                  .class("text-sm text-white/80 font-mono uppercase")
                  .children(`User ${data.accountNumber}`),
                h.span
                  .class("text-xs text-white/50 font-mono uppercase")
                  .children(data.memberSince),
              ),
          ),
      ),
  );

const backContent = <M>(h: H<M>, data: HoloCardData) =>
  h.div
    .class(CONTENT_WRAPPER_BACK)
    .children(
      h.div
        .class("flex min-h-0 w-full flex-1 flex-col gap-4")
        .children(
          h.div
            .class("flex min-h-0 w-full flex-1 flex-col gap-4")
            .children(
              h.div
                .class(INFO_BOX_BACK)
                .children(
                  h.div
                    .class("mb-0 font-serif text-2xl font-normal text-white")
                    .children(data.name),
                  h.div
                    .class("mb-2 text-sm font-light text-white/80 italic")
                    .children(data.personalityPhrase),
                  h.p
                    .class(
                      "scrollbar-faint pointer-events-auto min-h-0 flex-1 overflow-y-auto overscroll-contain text-sm text-white/80",
                    )
                    .children(data.userBio),
                ),
            ),
        ),
      h.div
        .class(FOOTER_BOX)
        .children(
          h.div
            .class("flex flex-col gap-1")
            .children(
              h.span
                .class("text-xs text-white/50 font-mono uppercase")
                .children("Member Since"),
              h.span
                .class("text-sm font-medium text-white/80 font-mono uppercase")
                .children(data.memberSince),
            ),
          h.div
            .class("flex flex-col items-end gap-1")
            .children(
              h.span
                .class("text-xs text-white/50 font-mono uppercase")
                .children("User ID"),
              h.span
                .class("text-sm font-medium text-white/80")
                .children(data.accountNumber),
            ),
        ),
    );

const stampBorder = <M>(h: H<M>) =>
  h.div.attr("aria-hidden", "true").style(STAMP_BORDER_STYLE);

const cardOverlay = <M>(h: H<M>, data: HoloCardData) =>
  h.div.class(OVERLAY).style({
    background: data.overlayColor,
    mixBlendMode: "overlay",
    opacity: String(data.overlayOpacity / 100),
  });

interface FaceOptions {
  readonly data: HoloCardData;
  readonly width: number;
  readonly height: number;
  readonly back: boolean;
  readonly clipUrl: string;
}

const cardFace = <M>(h: H<M>, options: FaceOptions) => {
  const { data, width, height } = options;

  return (
    h.div
      .class("relative h-full w-full p-0!")
      // `clip-path` and its `-webkit-` alias are written as raw CSS: the `-webkit-`
      // alias is not a key of the inline `Style` type.
      .attr(
        "style",
        `clip-path:${options.clipUrl};-webkit-clip-path:${options.clipUrl};transform:perspective(1000px) scale3d(1, 1, 1)`,
      )
      .children(
        stampBorder(h),
        cardOverlay(h, data),
        options.back ? backContent(h, data) : frontContent(h, data),
        h.div
          .style({
            width: `${width}px`,
            height: `${height}px`,
            backgroundColor: "#211799",
            backgroundImage: `url(${getHouseImage(data.house)})`,
            backgroundSize: "cover",
            backgroundRepeat: "no-repeat",
            backgroundPosition: "center",
            borderRadius: "5% / 3.5%",
            position: "relative",
            overflow: "hidden",
            display: "inline-block",
            verticalAlign: "middle",
            transform: "rotateX(0deg) rotateY(0deg)",
            transition: "1s",
          })
          .children(h.div.style(SHEEN_STYLE), h.div.style(SPARKLE_STYLE)),
      )
  );
};

export interface HoloCardOptions<M> {
  readonly data: HoloCardData;
  readonly width: number;
  readonly height: number;
  readonly flipped: boolean;
  readonly onPress?: M;
}

/**
 * The card's outer `<button>`: one fixed-size box holding the two faces, the
 * front facing forward and the back rotated out of view. The stamp clip path
 * is declared inside each face, which is where React puts it.
 */
export const holoCard = <M>(
  h: H<M>,
  options: HoloCardOptions<M>,
): View.Content<M, never> => {
  const clipTransform = `scale(${options.width / STAMP_NATURAL_HEIGHT} ${options.height / STAMP_NATURAL_WIDTH}) translate(${STAMP_NATURAL_HEIGHT} 0) rotate(90)`;
  const clipUrl = `url(#${CLIP_ID})`;

  const button = h.button
    .attr("type", "button")
    .class("block w-full text-left perspective-1000")
    .style({ perspective: "1000px", cursor: "pointer" })
    .children(
      h.svg
        .attr("aria-hidden", "true")
        .attr("width", "0")
        .attr("height", "0")
        .style({ position: "absolute", width: "0", height: "0" })
        .children(
          h.defs.children(
            h.clipPath
              .attr("id", CLIP_ID)
              .attr("clipPathUnits", "userSpaceOnUse")
              .children(
                h.path
                  .attr("d", STAMP_OUTER_PATH_D)
                  .attr("transform", clipTransform),
              ),
          ),
        ),
      h.div
        .class("relative transition-transform duration-700")
        .style({
          transformStyle: "preserve-3d",
          transform: options.flipped ? "rotateY(180deg)" : "rotateY(0deg)",
          height: `${options.height}px`,
          width: `${options.width}px`,
        })
        .children(
          h.div
            .style({
              position: "absolute",
              inset: "0",
              backfaceVisibility: "hidden",
              webkitBackfaceVisibility: "hidden",
            })
            .children(
              cardFace(h, {
                data: options.data,
                width: options.width,
                height: options.height,
                back: false,
                clipUrl,
              }),
            ),
          h.div
            .style({
              position: "absolute",
              inset: "0",
              backfaceVisibility: "hidden",
              webkitBackfaceVisibility: "hidden",
              transform: "rotateY(180deg)",
            })
            .children(
              cardFace(h, {
                data: options.data,
                width: options.width,
                height: options.height,
                back: true,
                clipUrl,
              }),
            ),
        ),
    );

  return options.onPress === undefined
    ? button
    : button.on("click", options.onPress);
};
