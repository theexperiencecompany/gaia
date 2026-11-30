import type { View } from "@effect/ui";
import type { DashboardH, DashboardMessage } from "./dashboard.types";
import {
  askGaiaButton,
  brandIcon,
  CONNECT_BUTTON,
  emptyIcon,
  glyph,
  REFRESH_BUTTON,
} from "./dashboardUi";
import { GMAIL_PATHS, GOOGLE_CALENDAR_PATHS } from "./icons";

// ---------------------------------------------------------------------------
// BaseCardView
// ---------------------------------------------------------------------------

interface ConnectState {
  readonly title: string;
  readonly description: string;
  readonly button: string;
  readonly icon: "gmail" | "calendar" | string;
}

interface BaseCardOptions {
  readonly title: string;
  readonly icon: string;
  readonly isFetching?: boolean;
  readonly isEmpty?: boolean;
  readonly emptyMessage?: string;
  readonly isConnected?: boolean;
  readonly connect?: ConnectState;
  readonly onRefresh?: boolean;
  readonly hasMenu?: boolean;
  readonly children: View.Input<typeof DashboardMessage.Type, never>;
}

const connectIcon = (h: DashboardH, icon: string) => {
  if (icon === "gmail") {
    return brandIcon(h, GMAIL_PATHS, 32, 32, "0 0 256 193");
  }
  if (icon === "calendar") {
    return brandIcon(h, GOOGLE_CALENDAR_PATHS, 32, 32, "0 0 256 256");
  }
  return glyph(h, icon, "h-6 w-6 text-zinc-500");
};

/** HeroUI `IntegrationConnectCard` with its default (non-outlined) frame. */
const IntegrationConnectCard = (h: DashboardH, state: ConnectState) =>
  h.div
    .class("flex flex-col items-center justify-center gap-1 ")
    .children(
      h.div.class("mb-2").children(connectIcon(h, state.icon)),
      h.div
        .class("text-center")
        .children(
          h.p.class("font-medium text-foreground").children(state.title),
          h.p
            .class("text-sm text-sm text-foreground-400")
            .children(state.description),
        ),
      h.button
        .attr("type", "button")
        .class(CONNECT_BUTTON)
        .children(state.button),
    );

export const BaseCard = (h: DashboardH, options: BaseCardOptions) => {
  const connected = options.isConnected ?? true;

  const body =
    !connected && options.connect !== undefined
      ? h.div
          .class("flex h-full flex-col items-center justify-center p-6")
          .children(IntegrationConnectCard(h, options.connect))
      : options.isEmpty === true
        ? h.div
            .class("flex h-full flex-col items-center justify-center")
            .children(
              emptyIcon(h, options.icon),
              h.p
                .class("text-sm text-foreground/60")
                .children(options.emptyMessage ?? "No data available"),
            )
        : options.children;

  return h.div.class("flex h-full w-full flex-col rounded-3xl").children(
    h.div
      .class("flex flex-shrink-0 items-center justify-between px-4 py-3")
      .children(
        h.div.class("flex items-center gap-2").children(
          glyph(h, options.icon, "h-6 w-6 text-zinc-500"),
          h.h2.class("font-medium text-zinc-300").children(options.title),
          options.onRefresh === true && connected
            ? h.button
                .attr("type", "button")
                .attr("aria-label", `Refresh ${options.title}`)
                .class(REFRESH_BUTTON)
                .children(
                  h.div
                    .class("transition-transform duration-500 hover:rotate-180")
                    .children(glyph(h, "Redo", "h-4 w-4")),
                )
            : null,
        ),
        options.hasMenu === true ? askGaiaButton(h) : null,
      ),
    h.div
      .class("h-full flex-1 px-4 pb-4")
      .children(
        h.div
          .class(
            "h-full max-h-[40vh] min-h-[40vh] w-full overflow-y-auto rounded-2xl bg-secondary-bg",
          )
          .children(body),
      ),
  );
};
