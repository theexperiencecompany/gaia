import { Command, Component, Mount, UiSchema } from "@effect/ui";
import { Html, HtmlSubscription } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Queue, Schema, Stream } from "effect";

/**
 * `/live/[code]`, ported 1:1 from
 * `apps/web/src/features/chat/components/browser/LiveViewPage.tsx`,
 * `LiveScreen.tsx`, `LiveKeyboard.tsx` and `HandoffPrompt.tsx`'s
 * `HandoffDecision`.
 *
 * The route hands over the same two things the React page derives: the socket
 * URL `liveSocketUrl(code, token)` builds, and the decision endpoint the link's
 * code authorizes. The port dials the socket, draws each JPEG frame onto the
 * canvas and follows the same three statuses with the same reconnects, so the
 * connecting screen, the live screen and a session that ran out of redials
 * paint what React paints.
 *
 * Not ported, all listed in the route report: pointer, wheel, touch and
 * keyboard forwarding to the page (React's `useLiveInput`), so the canvas
 * streams but cannot be driven; the phone keyboard control is absent; a
 * settled decision renders its label without the category icon.
 */

const LiveStatus = Schema.Literals(["connecting", "live", "closed"]);
export type LiveStatus = typeof LiveStatus.Type;

const STATUS_LABEL: Record<
  LiveStatus,
  { readonly label: string; readonly dot: string }
> = {
  connecting: { label: "Connecting…", dot: "bg-amber-500" },
  live: { label: "Live, you're in control", dot: "bg-emerald-500" },
  closed: { label: "Session ended", dot: "bg-red-500" },
};

/** `SettledHandoffStatus`: every answer but pending. */
const SettledStatus = Schema.Literals([
  "completed",
  "cancelled",
  "timeout",
  "failed",
]);
export type SettledStatus = typeof SettledStatus.Type;

const RECONNECT_ATTEMPTS = 3;
const RECONNECT_DELAY_MS = 1500;

// ---------------------------------------------------------------------------
// Props, model, messages
// ---------------------------------------------------------------------------

const LiveViewProps = Schema.Struct({
  /** `liveSocketUrl(code, token)`; token included only when the link has one. */
  socketUrl: Schema.String,
  /** `POST /live/{code}/decision`, the link's own authority. */
  decisionUrl: Schema.String,
  /** A takeover token hides the handoff choices, as React does. */
  hasToken: Schema.Boolean,
});

export type LiveViewProps = typeof LiveViewProps.Type;

const LiveViewModel = Schema.Struct({
  status: LiveStatus,
  isMobile: Schema.Boolean,
  decided: Schema.NullOr(Schema.Literals(["continue", "cancel"])),
  settled: Schema.NullOr(SettledStatus),
});

export type LiveViewModel = typeof LiveViewModel.Type;

export const LiveViewMessage = UiSchema.TaggedEnum({
  ConnectionChanged: { status: LiveStatus },
  ViewportChanged: { isMobile: Schema.Boolean },
  PressedDecision: {
    decision: Schema.Literals(["continue", "cancel"]),
  },
  SettledDecision: { status: SettledStatus },
  FailedDecision: {
    decision: Schema.Literals(["continue", "cancel"]),
  },
});

type LiveViewH = H<typeof LiveViewMessage.Type>;

// ---------------------------------------------------------------------------
// Socket
// ---------------------------------------------------------------------------

/**
 * Dials the live-view socket and paints its frames, reporting each status the
 * way `useLiveBrowser` does: live on open, then three redials before closed.
 */
export const WatchLiveBrowser = Mount.makeStream(
  "Live/WatchLiveBrowser",
  { args: { socketUrl: Schema.String } },
  (canvas: HTMLCanvasElement, { socketUrl }) =>
    Stream.callback<LiveStatus>((queue) =>
      Effect.gen(function* () {
        const image = new Image();
        image.onload = () => {
          const context = canvas.getContext("2d");
          const { naturalWidth, naturalHeight } = image;
          if (!context || naturalWidth === 0 || naturalHeight === 0) return;
          if (
            canvas.width !== naturalWidth ||
            canvas.height !== naturalHeight
          ) {
            canvas.width = naturalWidth;
            canvas.height = naturalHeight;
          }
          context.drawImage(image, 0, 0, naturalWidth, naturalHeight);
        };

        let socket: WebSocket | null = null;
        let retry: ReturnType<typeof setTimeout> | null = null;
        let attempts = RECONNECT_ATTEMPTS;
        let stopped = false;

        const open = () => {
          Queue.offerUnsafe(queue, "connecting");
          const next = new WebSocket(socketUrl);
          socket = next;
          next.onopen = () => {
            attempts = RECONNECT_ATTEMPTS;
            Queue.offerUnsafe(queue, "live");
          };
          next.onclose = () => {
            if (stopped) return;
            if (attempts <= 0) {
              Queue.offerUnsafe(queue, "closed");
              return;
            }
            attempts -= 1;
            retry = setTimeout(() => {
              if (!stopped) open();
            }, RECONNECT_DELAY_MS);
          };
          next.onmessage = (event: MessageEvent<string>) => {
            let message: {
              type?: unknown;
              data?: unknown;
              cssWidth?: unknown;
              cssHeight?: unknown;
            };
            try {
              message = JSON.parse(event.data) as typeof message;
            } catch {
              return;
            }
            if (message.type !== "frame" || typeof message.data !== "string") {
              return;
            }
            image.src = `data:image/jpeg;base64,${message.data}`;
          };
        };

        yield* Effect.acquireRelease(
          Effect.sync(() => {
            open();
          }),
          () =>
            Effect.sync(() => {
              stopped = true;
              if (retry !== null) clearTimeout(retry);
              image.onload = null;
              image.src = "";
              socket?.close();
            }),
        );
      }),
    ),
);

// ---------------------------------------------------------------------------
// Decision
// ---------------------------------------------------------------------------

const isSettled = (value: string): value is SettledStatus =>
  value === "completed" ||
  value === "cancelled" ||
  value === "timeout" ||
  value === "failed";

/**
 * `browserApi.postLiveDecision`: the public `/live/{code}/decision` route,
 * outside `/api/v1`, so it is called at the URL the route hands over rather
 * than through the Api service.
 */
export class PostLiveDecision extends Command.Service<PostLiveDecision>()(
  "Live/PostLiveDecision",
  {
    args: {
      url: Schema.String,
      decision: Schema.Literals(["continue", "cancel"]),
    },
    success: LiveViewMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.succeed(
      ({
        url,
        decision,
      }: {
        readonly url: string;
        readonly decision: "continue" | "cancel";
      }) =>
        Effect.promise(async () => {
          try {
            const response = await fetch(url, {
              method: "POST",
              credentials: "include",
              headers: { "content-type": "application/json" },
              body: JSON.stringify({ decision }),
            });
            if (!response.ok) {
              return LiveViewMessage.FailedDecision({ decision });
            }
            const body = (await response.json()) as { status?: unknown };
            const status = typeof body.status === "string" ? body.status : "";
            return isSettled(status)
              ? LiveViewMessage.SettledDecision({ status })
              : LiveViewMessage.FailedDecision({ decision });
          } catch {
            return LiveViewMessage.FailedDecision({ decision });
          }
        }),
    ),
  );
}

// ---------------------------------------------------------------------------
// HeroUI classes
// ---------------------------------------------------------------------------

const PAGE = "flex h-dvh flex-col bg-zinc-950 text-zinc-200";
const HEADER = "flex flex-wrap items-center gap-x-3 gap-y-2.5 px-4 py-3";
const WORDMARK = "mr-auto h-6 w-auto";
const STATUS_ROW =
  "flex items-center gap-2 whitespace-nowrap text-[13px] text-zinc-400 sm:order-last";
const STATUS_DOT = "size-2 rounded-full";
const CONTROLS_SLOT = "basis-full sm:basis-auto";
const CONTROLS = "flex items-center gap-2";

const MAIN =
  "flex min-h-0 flex-1 items-start justify-center overflow-y-auto px-3.5 pb-3.5";
const SCREEN = "w-full max-w-6xl overflow-hidden rounded-xl bg-zinc-900";
const CANVAS = "block h-auto w-full outline-none cursor-crosshair touch-none";
const WAITING = "flex items-center gap-2 px-3 py-2 text-xs text-zinc-400";

const BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-small [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none data-[hover=true]:opacity-hover flex-1 font-semibold bg-[#00bbff] text-zinc-900";
const BUTTON_STOP =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 min-w-20 h-10 text-small gap-2 rounded-small [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-transparent data-[hover=true]:bg-default/40 shrink-0 px-3 text-zinc-500";

const RESOLVED_ROW = "flex items-center gap-2 px-0.5 text-xs text-zinc-300";

const SPINNER_BASE =
  "relative inline-flex flex-col gap-2 items-center justify-center";
const SPINNER_WRAPPER = "relative flex w-5 h-5";
const SPINNER_RING =
  "absolute w-full h-full rounded-full border-2 border-b-current animate-spinner-ease-spin border-solid border-t-transparent border-l-transparent border-r-transparent";
const SPINNER_RING_OUTER =
  "absolute w-full h-full rounded-full border-2 border-b-current opacity-75 animate-spinner-linear-spin border-dotted border-t-transparent border-l-transparent border-r-transparent";

const _KEYBOARD_INPUT =
  "fixed -left-[1000px] top-0 size-px text-[16px] opacity-0";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const spinner = (h: LiveViewH) =>
  h.div
    .attr("role", "status")
    .attr("aria-label", "Loading")
    .class(SPINNER_BASE)
    .children(
      h.div
        .class(SPINNER_WRAPPER)
        .children(h.i.class(SPINNER_RING), h.i.class(SPINNER_RING_OUTER)),
    );

const screen = (h: LiveViewH, model: LiveViewModel, socketUrl: string) =>
  h.div.class(SCREEN).children(
    h.canvas
      .attr("width", "1280")
      .attr("height", "800")
      .attr("tabindex", "0")
      .class(CANVAS)
      .onMount(
        WatchLiveBrowser({ socketUrl }).pipe(
          Mount.map((status) => LiveViewMessage.ConnectionChanged({ status })),
        ),
      ),
    model.status === "live"
      ? null
      : h.div
          .class(WAITING)
          .children(
            model.status === "connecting" ? spinner(h) : null,
            model.status === "closed"
              ? "This browser session has ended"
              : "Connecting…",
          ),
  );

const decision = (h: LiveViewH, model: LiveViewModel) => {
  const decide = (decision: "continue" | "cancel") =>
    LiveViewMessage.PressedDecision({ decision });

  if (model.settled !== null) {
    return h.div.class(RESOLVED_ROW).children(settledLabel(model.settled));
  }

  if (model.decided !== null) {
    return h.div
      .class(RESOLVED_ROW)
      .children(
        spinner(h),
        model.decided === "continue" ? "Continuing…" : "Stopping…",
      );
  }

  // React withdraws the choice once the link's session is gone.
  if (model.status === "closed") return null;

  return h.div.class(CONTROLS).children(
    h.button
      .attr("type", "button")
      .attr("tabindex", "0")
      .class(BUTTON)
      .on("click", () => decide("continue"))
      .children("I’m done"),
    h.button
      .attr("type", "button")
      .attr("tabindex", "0")
      .class(BUTTON_STOP)
      .on("click", () => decide("cancel"))
      .children("Stop task"),
  );
};

const settledLabel = (status: SettledStatus): string => {
  if (status === "completed") return "Done, resuming the task.";
  if (status === "cancelled") return "Stopped.";
  if (status === "timeout") return "Timed out, the task was stopped.";
  return "The browser closed.";
};

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const LiveViewDef = Html.component({
  name: "LiveBrowserView",
  props: LiveViewProps,
  model: LiveViewModel,
  message: LiveViewMessage,
});

export const LiveViewPageNoDeps = LiveViewDef.make({
  init: () => ({
    status: "connecting",
    isMobile: false,
    decided: null,
    settled: null,
  }),

  update: {
    ConnectionChanged: ($, { status }) => $.evolve({ status }),
    ViewportChanged: ($, { isMobile }) => $.evolve({ isMobile }),
    PressedDecision: ($, { decision }) =>
      $.model.decided !== null || $.model.settled !== null
        ? $.model
        : $.evolve({ decided: decision }).run(
            PostLiveDecision.make({
              url: $.props.decisionUrl,
              decision,
            }),
          ),
    SettledDecision: ($, { status }) =>
      $.evolve({ decided: null, settled: status }),
    FailedDecision: ($) => $.evolve({ decided: null }),
  },

  subscriptions: () => [
    HtmlSubscription.onMediaQuery("(max-width: 767px)", (isMobile) =>
      LiveViewMessage.ViewportChanged({ isMobile }),
    ),
  ],

  view: (h, model) => {
    const status = STATUS_LABEL[model.status];
    // React keeps the wrapper whenever it holds a decision element, even when
    // that element renders nothing (a closed session withdraws the choices).
    const holdsDecision = !h.props.hasToken;
    const controls = holdsDecision ? decision(h, model) : null;

    return h.div
      .class(PAGE)
      .children(
        h.header
          .class(HEADER)
          .children(
            h.img
              .attr("src", "/brand/gaia_wordmark_white.png")
              .attr("alt", "GAIA")
              .attr("width", "82")
              .attr("height", "24")
              .class(WORDMARK),
            h.div
              .class(STATUS_ROW)
              .children(
                h.span.class(`${STATUS_DOT} ${status.dot}`),
                status.label,
              ),
            holdsDecision
              ? h.div.class(CONTROLS_SLOT).children(controls)
              : null,
          ),
        h.main.class(MAIN).children(screen(h, model, h.props.socketUrl)),
      );
  },
});

/** The decision command's body needs no services beyond `fetch`. */
export const LiveViewPage = LiveViewPageNoDeps.pipe(
  Component.provide([PostLiveDecision.layer]),
);
