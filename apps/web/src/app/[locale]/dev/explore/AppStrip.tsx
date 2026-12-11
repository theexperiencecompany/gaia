"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { appName } from "../marketplace/appModel";
import { AppIcon } from "../tasks/AppIcon";
import { ALL } from "./useExplore";

/** How many apps the strip names before "All apps"; the rest are in the list below. */
const STRIP_APPS = 5;

/**
 * The apps templates use most, as a row of quiet buttons: pick one to see Explore
 * through that app. The chosen one is the only accented thing on the page.
 */
export function AppStrip({
  apps,
  value,
  onChange,
  allAppsHref,
}: {
  apps: string[];
  value: string;
  onChange: (app: string) => void;
  allAppsHref: string;
}) {
  const shown = apps.slice(0, STRIP_APPS);
  // A chosen app past the cut stays visible, so the strip always shows what is applied.
  if (value !== ALL && !shown.includes(value)) shown.push(value);
  return (
    <fieldset
      aria-label="Templates for an app"
      className="mx-0 flex min-w-0 flex-wrap items-center gap-1.5 border-0 p-0"
    >
      {shown.map((app) => {
        const isOn = app === value;
        return (
          <GaiaButton
            key={app}
            size="sm"
            variant={isOn ? "default-solid" : "quiet"}
            tone={isOn ? "strong" : "muted"}
            hoverTone={isOn ? "none" : "bright"}
            inset="tight"
            aria-pressed={isOn}
            onPress={() => onChange(isOn ? ALL : app)}
            className="h-9 min-w-0 gap-2 text-[13px]"
          >
            <AppIcon id={app} size={16} />
            {appName(app)}
          </GaiaButton>
        );
      })}
      <LinkButton
        href={allAppsHref}
        size="sm"
        variant="quiet"
        tone="faint"
        hoverTone="bright"
        inset="tight"
        className="h-9 min-w-0 text-[13px]"
      >
        All apps
      </LinkButton>
    </fieldset>
  );
}
