/**
 * Wizard step 3 — optional. Two kinds of setup, told apart up front: your
 * apps (accounts you sign into, through the integrations feature's own
 * connect flow) and tool keys (keys behind GAIA's own tools, as the same
 * compact feature list Settings shows).
 */

"use client";

import { Chip, Skeleton } from "@heroui/react";
import { CircleArrowUpRight02Icon, ConnectIcon, KeyIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import {
  CONNECT_ACTION_LABEL,
  integrationConnectionState,
} from "@shared/utils";
import * as m from "motion/react-m";
import { useMemo } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { MOTION_FADE_UP } from "@/features/onboarding/constants/motion";
import { COMPOSIO_SETUP_PATH } from "@/features/settings/api/composioSetupApi";
import type {
  ProviderCatalog,
  SetupStatus,
} from "@/features/settings/api/providersApi";
import { ProviderFeatureList } from "@/features/settings/components/providers/ProviderFeatureList";
import { resolveFeatureGroup } from "@/features/settings/components/providers/providerRows";
import { isProviderConfigured } from "@/features/settings/hooks/useSetupStatus";
import { WIZARD_TOOL_FEATURES } from "../../constants";
import { StepSectionHeader } from "./StepSectionHeader";

const MAX_SUGGESTED = 6;

interface IntegrationsStepProps {
  status: SetupStatus;
  catalog: ProviderCatalog;
}

export function IntegrationsStep({
  status,
  catalog,
}: Readonly<IntegrationsStepProps>) {
  const { integrations, isLoading, connectIntegration } = useIntegrations();
  const hasComposioKey = isProviderConfigured(status, "composio");

  const { suggested, connectedCount, needsSetupCount } = useMemo(() => {
    const connectable = integrations.filter((integration) => {
      const state = integrationConnectionState(integration.status);
      const isAvailable =
        integration.source === "custom" || integration.available;
      // Pending ("added, never authenticated") rows stay visible with a Retry
      // button: an abandoned connect must be finishable from here, not hidden.
      return (
        state !== "connected" &&
        isAvailable &&
        !integration.instanceSetupRequired
      );
    });
    return {
      suggested: connectable.slice(0, MAX_SUGGESTED),
      connectedCount: integrations.filter(
        (i) => integrationConnectionState(i.status) === "connected",
      ).length,
      needsSetupCount: integrations.filter((i) => i.instanceSetupRequired)
        .length,
    };
  }, [integrations]);

  return (
    <m.div className="flex w-full flex-col gap-3" {...MOTION_FADE_UP}>
      <div className={surfaceVariants({ className: "w-full" })}>
        <StepSectionHeader
          icon={<ConnectIcon className="size-4" />}
          title="Your apps"
          description="Accounts you sign into, like Gmail or Calendar, so GAIA can work in them."
          accessory={
            connectedCount > 0 && (
              <Chip size="sm" variant="soft" color="success">
                {connectedCount} connected
              </Chip>
            )
          }
        />
        {needsSetupCount > 0 && (
          <div
            className={surfaceVariants({
              tone: "inset",
              size: "sm",
              className: "mb-3 flex items-center justify-between gap-3",
            })}
          >
            <p className="text-xs text-ink-muted">
              {needsSetupCount} apps, like Gmail and GitHub,{" "}
              {hasComposioKey
                ? "need enabling on this instance first."
                : "need a Composio key first."}
            </p>
            <LinkButton
              variant="accent-soft"
              href={COMPOSIO_SETUP_PATH}
              size="sm"
              className="shrink-0"
            >
              {hasComposioKey ? "Set them up" : "Add Composio key"}
            </LinkButton>
          </div>
        )}

        {isLoading ? (
          <div className="space-y-2">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton
                key={`integration-skeleton-${String(i)}`}
                className="h-12 w-full rounded-2xl bg-inset"
              />
            ))}
          </div>
        ) : suggested.length === 0 ? (
          <p className="text-xs text-ink-faint">
            No integrations available right now — you can add them anytime from
            Settings.
          </p>
        ) : (
          <div className="space-y-2">
            {suggested.map((integration) => {
              const state = integrationConnectionState(integration.status);
              return (
                <div
                  key={integration.id}
                  className={surfaceVariants({
                    tone: "inset",
                    size: "sm",
                    className: "flex min-h-12 items-center gap-3",
                  })}
                >
                  <span className="shrink-0">
                    <IntegrationIcon
                      integrationId={integration.id}
                      iconUrl={integration.iconUrl}
                      category={integration.category}
                      size={22}
                    />
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium text-ink">
                      {integration.name}
                    </p>
                    <p className="truncate text-xs text-ink-faint">
                      {integration.description}
                    </p>
                  </div>
                  <GaiaButton
                    size="sm"
                    variant={state === "expired" ? "warning-soft" : "secondary"}
                    onPress={() => {
                      void connectIntegration(integration.id);
                    }}
                  >
                    {CONNECT_ACTION_LABEL[state]}
                  </GaiaButton>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className={surfaceVariants({ className: "w-full" })}>
        <StepSectionHeader
          icon={<KeyIcon className="size-4" />}
          title="Tool keys"
          description="Keys that power GAIA's own tools, like sending email or running code."
        />
        <ProviderFeatureList
          groups={WIZARD_TOOL_FEATURES.map((feature) =>
            resolveFeatureGroup(feature, catalog, status),
          )}
          catalog={catalog}
          status={status}
        />
      </div>

      <LinkButton
        shape="pill"
        href="/integrations"
        variant="ghost"
        size="sm"
        tone="muted"
        className="self-start"
      >
        Browse all integrations
        <CircleArrowUpRight02Icon className="size-4" />
      </LinkButton>
    </m.div>
  );
}
