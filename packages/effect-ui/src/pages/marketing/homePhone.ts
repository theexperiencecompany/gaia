import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";

// ---------------------------------------------------------------------------
// iPhone mockup
// ---------------------------------------------------------------------------

const StatusCellularIcon = <M>(
  h: H<M>,
  color: string,
): View.Content<M, never> =>
  h.svg
    .attr("width", "18")
    .attr("height", "12")
    .attr("viewBox", "185 211 139 88")
    .attr("fill", color)
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("aria-hidden", "true")
    .children(
      h.path
        .attr("fill-rule", "evenodd")
        .attr("clip-rule", "evenodd")
        .attr(
          "d",
          "M323.798 219.308C323.798 214.759 320.366 211.072 316.133 211.072H308.468C304.235 211.072 300.803 214.759 300.803 219.308V290.692C300.803 295.241 304.235 298.928 308.468 298.928H316.133C320.366 298.928 323.798 295.241 323.798 290.692V219.308ZM270.378 228.643H278.042C282.276 228.643 285.707 232.419 285.707 237.077V290.494C285.707 295.152 282.276 298.928 278.042 298.928H270.378C266.144 298.928 262.713 295.152 262.713 290.494V237.077C262.713 232.419 266.144 228.643 270.378 228.643ZM239.25 247.679H231.585C227.352 247.679 223.921 251.503 223.921 256.22V290.387C223.921 295.104 227.352 298.928 231.585 298.928H239.25C243.483 298.928 246.915 295.104 246.915 290.387V256.22C246.915 251.503 243.483 247.679 239.25 247.679ZM201.16 265.25H193.495C189.262 265.25 185.83 269.02 185.83 273.67V290.509C185.83 295.159 189.262 298.928 193.495 298.928H201.16C205.393 298.928 208.825 295.159 208.825 290.509V273.67C208.825 269.02 205.393 265.25 201.16 265.25Z",
        ),
    );

const StatusWifiIcon = <M>(h: H<M>, color: string): View.Content<M, never> =>
  h.svg
    .attr("width", "17")
    .attr("height", "12")
    .attr("viewBox", "370 207 132 95")
    .attr("fill", color)
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("aria-hidden", "true")
    .children(
      h.path
        .attr("fill-rule", "evenodd")
        .attr("clip-rule", "evenodd")
        .attr(
          "d",
          "M435.69 228.428C453.562 228.429 470.75 235.054 483.703 246.936C484.678 247.853 486.237 247.842 487.198 246.91L496.521 237.831C497.008 237.359 497.279 236.718 497.275 236.052C497.271 235.386 496.992 234.75 496.5 234.282C462.504 202.847 408.871 202.847 374.875 234.282C374.382 234.749 374.103 235.386 374.098 236.052C374.094 236.718 374.364 237.358 374.851 237.831L384.177 246.91C385.137 247.843 386.697 247.855 387.672 246.936C400.626 235.054 417.816 228.428 435.69 228.428ZM435.666 258.754C445.419 258.753 454.825 262.431 462.054 269.071C463.032 270.014 464.573 269.993 465.526 269.025L474.776 259.545C475.263 259.048 475.533 258.373 475.526 257.672C475.519 256.971 475.236 256.302 474.739 255.815C452.723 235.042 418.628 235.042 396.612 255.815C396.114 256.302 395.831 256.971 395.824 257.673C395.818 258.374 396.089 259.048 396.577 259.545L405.824 269.025C406.778 269.993 408.318 270.014 409.296 269.071C416.521 262.435 425.919 258.758 435.666 258.754ZM453.806 278.828C453.82 279.585 453.553 280.315 453.07 280.845L437.429 298.484C436.97 299.003 436.345 299.294 435.693 299.294C435.041 299.294 434.415 299.003 433.957 298.484L418.313 280.845C417.83 280.314 417.564 279.584 417.578 278.827C417.593 278.07 417.886 277.353 418.389 276.846C428.378 267.404 443.008 267.404 452.997 276.846C453.499 277.354 453.792 278.071 453.806 278.828Z",
        ),
    );

const StatusBatteryIcon = <M>(h: H<M>, color: string): View.Content<M, never> =>
  h.svg
    .attr("width", "27")
    .attr("height", "13")
    .attr("viewBox", "547 204 197 101")
    .attr("fill", "none")
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("aria-hidden", "true")
    .children(
      h.rect
        .attr("x", "550")
        .attr("y", "207.2")
        .attr("width", "174.4")
        .attr("height", "95")
        .attr("rx", "28.7432")
        .attr("ry", "28.7432")
        .attr("fill", "none")
        .attr("stroke", color)
        .attr("stroke-opacity", "0.45")
        .attr("stroke-width", "5"),
      h.rect
        .attr("x", "729")
        .attr("y", "243.9")
        .attr("width", "11.5")
        .attr("height", "21.6")
        .attr("rx", "4")
        .attr("ry", "4")
        .attr("fill", color)
        .attr("fill-opacity", "0.45"),
      h.rect
        .attr("x", "559")
        .attr("y", "216")
        .attr("width", String(156 * 0.8))
        .attr("height", "78")
        .attr("rx", "20")
        .attr("ry", "20")
        .attr("fill", color),
    );

/**
 * `IPhoneMockup` with the WhatsApp phone's config: `screenBackground` is
 * `#F6F6F6`, so the auto tone resolves to dark status-bar icons and a dark
 * home indicator.
 */
export const WhatsAppPhone = <M>(
  h: H<M>,
  chat: View.Content<M, never>,
): View.Content<M, never> =>
  h.div
    .class(
      "relative inline-block scale-[0.75] origin-top rounded-[56px] bg-black p-[10px] shadow-[0_50px_100px_-20px_rgba(0,0,0,0.35),0_30px_60px_-30px_rgba(0,0,0,0.4),inset_0_0_0_1px_rgba(255,255,255,0.04)] sm:scale-[1.1] sm:origin-top",
    )
    .style({ width: "390px", maxWidth: "100%", aspectRatio: "390 / 815" })
    .attr("aria-label", "iPhone mockup")
    .attr("role", "img")
    .children(
      h.div
        .attr("aria-hidden", "true")
        .class("pointer-events-none absolute inset-0 rounded-[56px]")
        .style({
          background:
            "linear-gradient(135deg, rgba(255,255,255,0.06) 0%, rgba(255,255,255,0) 30%, rgba(255,255,255,0) 70%, rgba(255,255,255,0.04) 100%)",
        }),
      h.span
        .attr("aria-hidden", "true")
        .class("absolute rounded-l-[2px]")
        .style({
          left: "-2px",
          top: "105px",
          width: "4px",
          height: "32px",
          background: "linear-gradient(90deg, #1a1d22 0%, #0a0c10 100%)",
        }),
      h.span
        .attr("aria-hidden", "true")
        .class("absolute rounded-l-[2px]")
        .style({
          left: "-2px",
          top: "175px",
          width: "4px",
          height: "60px",
          background: "linear-gradient(90deg, #1a1d22 0%, #0a0c10 100%)",
        }),
      h.span
        .attr("aria-hidden", "true")
        .class("absolute rounded-l-[2px]")
        .style({
          left: "-2px",
          top: "250px",
          width: "4px",
          height: "60px",
          background: "linear-gradient(90deg, #1a1d22 0%, #0a0c10 100%)",
        }),
      h.span
        .attr("aria-hidden", "true")
        .class("absolute rounded-r-[2px]")
        .style({
          right: "-2px",
          top: "200px",
          width: "4px",
          height: "96px",
          background: "linear-gradient(270deg, #1a1d22 0%, #0a0c10 100%)",
        }),
      h.div
        .class(
          "relative flex h-full w-full flex-col overflow-hidden rounded-[46px]",
        )
        .style({ background: "#F6F6F6" })
        .children(
          h.div
            .attr("aria-hidden", "true")
            .class(
              "absolute top-[12px] left-1/2 z-20 -translate-x-1/2 rounded-full bg-black",
            )
            .style({
              width: "96px",
              height: "28px",
              boxShadow:
                "inset 0 0 0 0.5px rgba(255,255,255,0.06), 0 1px 2px rgba(0,0,0,0.3)",
            })
            .children(
              h.div
                .class(
                  "absolute top-1/2 right-[9px] -translate-y-1/2 rounded-full",
                )
                .style({
                  width: "8px",
                  height: "8px",
                  background:
                    "radial-gradient(circle at 30% 30%, #2a2f3a 0%, #0b0e14 60%, #000 100%)",
                  boxShadow: "inset 0 0 0 0.5px rgba(255,255,255,0.08)",
                })
                .children(
                  h.span
                    .class("absolute top-[2px] left-[2px] rounded-full")
                    .style({
                      width: "2px",
                      height: "2px",
                      background: "rgba(120,200,255,0.55)",
                    }),
                ),
            ),
          h.div
            .class("relative z-10 flex shrink-0 items-center justify-between")
            .style({ height: "54px", padding: "0 26px" })
            .children(
              h.span
                .style({
                  width: "80px",
                  fontSize: "17px",
                  lineHeight: "1",
                  fontWeight: "600",
                  letterSpacing: "-0.01em",
                  color: "#000000",
                  fontFamily:
                    '-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Helvetica Neue", Helvetica, Arial, sans-serif',
                })
                .children("9:41"),
              h.div
                .class("flex items-center justify-end")
                .style({ width: "80px", gap: "5px", color: "#000000" })
                .children(
                  StatusCellularIcon(h, "#000000"),
                  StatusWifiIcon(h, "#000000"),
                  StatusBatteryIcon(h, "#000000"),
                ),
            ),
          h.div
            .class("relative z-0 flex min-h-0 flex-1 flex-col")
            .style({ paddingBottom: "22px" })
            .children(
              h.div
                .class("flex h-full flex-col")
                .style({ opacity: "1", transform: "none" })
                .children(chat),
            ),
          h.div
            .attr("aria-hidden", "true")
            .class(
              "pointer-events-none absolute bottom-[8px] left-1/2 z-30 -translate-x-1/2 rounded-full",
            )
            .style({
              width: "134px",
              height: "5px",
              background: "rgba(0,0,0,0.85)",
            }),
        ),
    );
