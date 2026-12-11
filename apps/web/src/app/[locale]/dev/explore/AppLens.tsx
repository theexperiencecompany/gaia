"use client";

import { Cancel01Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { type App, MARKETPLACE_PATH } from "../marketplace/appModel";
import { CONNECTED_APPS } from "./templateModel";

/**
 * Explore seen through one app: what the app is, whether GAIA can use it yet, and,
 * below it, only the templates that use it. Clearing it brings everything back.
 */
export function AppLens({ app, onClear }: { app: App; onClear: () => void }) {
  const isConnected = CONNECTED_APPS.includes(app.integrationId);
  return (
    <section
      aria-label={app.name}
      className="mb-8 flex items-start gap-3.5 px-2"
    >
      <span className="flex size-10 shrink-0 items-center justify-center">
        <IntegrationIcon
          integrationId={app.integrationId}
          iconUrl={app.iconUrl}
          category={app.category}
          size={32}
        />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex min-h-10 items-center gap-2">
          <h2 className="truncate text-[17px] font-semibold text-zinc-50">
            {app.name}
          </h2>
          <GaiaButton
            isIconOnly
            size="sm"
            variant="quiet"
            tone="faint"
            hoverTone="bright"
            aria-label={`Show every template, not just ${app.name}`}
            onPress={onClear}
            className="ml-auto size-8 min-w-8 shrink-0"
          >
            <Cancel01Icon className="size-4" />
          </GaiaButton>
        </div>
        <p className="text-sm leading-6 text-zinc-400">{app.description}</p>
        <div className="mt-3 flex items-center gap-2">
          {isConnected ? (
            <span className="text-[13px] text-emerald-400">Connected</span>
          ) : (
            <GaiaButton size="sm" variant="primary" className="h-9">
              Connect {app.name}
            </GaiaButton>
          )}
          <LinkButton
            href={`${MARKETPLACE_PATH}/${app.slug}`}
            size="sm"
            variant="quiet"
            tone="faint"
            hoverTone="bright"
            inset="tight"
            className="h-9 min-w-0 text-[13px]"
          >
            What GAIA can do in {app.name}
          </LinkButton>
        </div>
      </div>
    </section>
  );
}
