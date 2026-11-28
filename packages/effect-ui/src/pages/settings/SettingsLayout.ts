import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";

/**
 * The settings content column, shared by every ported settings section. Each
 * helper copies its React counterpart in
 * `apps/web/src/features/settings/components/ui/`:
 *
 * - `SettingsPage` → `SettingsPage.tsx`
 * - `SettingsSection` → `SettingsSection.tsx`
 * - `SettingsRow` → `SettingsRow.tsx` (`SettingsRow`'s `cn(...)` output is
 *   written out: `tailwind-merge` drops `ml-4` for `ml-0` in a stacked row)
 * - `SettingsShell` → the wrapper `SettingsSectionClient.tsx` puts around the
 *   section, minus the dialog the Effect branch does not render.
 *
 * Only the props the Account and Preferences sections use are ported. `onClick`,
 * `icon` and `className` are not used by either section, so they are not here.
 */

export const SettingsShell = <M>(h: H<M>, children: View.Input<M, never>) =>
  h.div
    .class("flex h-full w-full flex-col")
    .children(
      h.div
        .class("flex-1 overflow-y-auto")
        .children(
          h.div
            .class("flex w-full justify-center p-6")
            .children(h.div.class("w-full").children(children)),
        ),
    );

export const SettingsPage = <M>(h: H<M>, children: View.Input<M, never>) =>
  h.div.class("mx-auto max-w-2xl space-y-6").children(children);

export const SettingsSection = <M>(
  h: H<M>,
  options: {
    readonly title?: string;
    readonly titleAccessory?: View.Content<M, never>;
    readonly description?: string;
    readonly children: View.Input<M, never>;
  },
) =>
  h.section
    .attr("aria-label", options.title)
    .children(
      options.title === undefined
        ? undefined
        : h.div
            .class("mb-2 flex items-center gap-2")
            .children(
              h.p
                .class("text-sm font-medium text-zinc-300")
                .children(options.title),
              options.titleAccessory,
            ),
      options.description === undefined
        ? undefined
        : h.p.class("mb-3 text-sm text-zinc-500").children(options.description),
      h.div
        .class(
          "divide-y divide-zinc-800/60 overflow-hidden rounded-2xl bg-zinc-900/60",
        )
        .children(options.children),
    );

export const SettingsRow = <M>(
  h: H<M>,
  options: {
    readonly label: string;
    readonly description?: View.Input<M, never>;
    readonly stacked?: boolean;
    readonly variant?: "default" | "danger";
    readonly icon?: View.Input<M, never>;
    readonly children?: View.Input<M, never>;
  },
) =>
  h.div
    .class(
      `flex px-4 py-3.5 ${
        options.stacked === true ? "flex-col" : "items-center justify-between"
      }`,
    )
    .children(
      h.div
        .class("flex min-w-0 flex-1 items-center gap-3")
        .children(
          options.icon === undefined
            ? undefined
            : h.div.class("shrink-0").children(options.icon),
          h.div
            .class("min-w-0 flex-1")
            .children(
              h.p
                .class(
                  `text-sm ${
                    options.variant === "danger" ? "text-red-400" : "text-white"
                  }`,
                )
                .children(options.label),
              options.description === undefined
                ? undefined
                : h.p
                    .class("mt-0.5 text-xs text-zinc-500")
                    .children(options.description),
            ),
        ),
      options.children === undefined
        ? undefined
        : h.div
            .class(
              options.stacked === true
                ? "ml-0 mt-2 w-full shrink-0"
                : "ml-4 shrink-0",
            )
            .children(options.children),
    );
