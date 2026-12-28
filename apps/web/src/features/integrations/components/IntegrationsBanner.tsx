"use client";

import {
  ArrowRight02Icon,
  KeyIcon,
  PackageOpenIcon,
  PuzzleIcon,
  Search01Icon,
} from "@icons";
import { useState } from "react";
import {
  PromoBanner,
  type PromoBannerAction,
} from "@/components/shared/PromoBanner";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import type { IntegrationsView } from "@/features/integrations/components/IntegrationsList";
import { APP_MARKETPLACE_PATH } from "@/features/integrations/constants/connect";
import {
  COMPOSIO_APP_COUNT,
  COMPOSIO_SETUP_PATH,
} from "@/features/settings/api/composioSetupApi";
import { ComposioCatalogModal } from "@/features/settings/components/composio/ComposioCatalogModal";
import {
  isProviderConfigured,
  useDeployment,
  useSetupStatus,
} from "@/features/settings/hooks/useSetupStatus";

interface IntegrationsBannerProps {
  view: IntegrationsView;
  onAddMcpServer: () => void;
}

/**
 * The integrations page's one banner. An instance admin is led to the Composio
 * catalog, or to adding its key first; everyone else to the Marketplace, or
 * from there to adding an app it does not have. The remaining ways sit beside it.
 */
export function IntegrationsBanner({
  view,
  onAddMcpServer,
}: Readonly<IntegrationsBannerProps>) {
  const [isCatalogOpen, setIsCatalogOpen] = useState(false);
  const role = useCurrentUser()?.role;
  const { data: status } = useSetupStatus();
  const canAddInstanceApps =
    useDeployment().instance_toolkits && role === "admin";
  const hasComposioKey = isProviderConfigured(status, "composio");

  const addMcpServer: PromoBannerAction = {
    label: "Add MCP server",
    icon: <PuzzleIcon className="h-4 w-4" />,
    onPress: onAddMcpServer,
  };
  const isMine = view === "mine";
  const browseMarketplace: PromoBannerAction = {
    label: "Browse marketplace",
    icon: <ArrowRight02Icon className="h-4 w-4" />,
    href: APP_MARKETPLACE_PATH,
  };

  if (!canAddInstanceApps) {
    return isMine ? (
      <PromoBanner
        icon={<PackageOpenIcon className="h-6 w-6 text-accent" />}
        title="Connect more apps"
        description="Find the apps you work in and hand GAIA what you do there."
        secondaryActions={[addMcpServer]}
        primaryAction={browseMarketplace}
      />
    ) : (
      <PromoBanner
        icon={<PuzzleIcon className="h-6 w-6 text-accent" />}
        title="Can't find your app?"
        description="Add its MCP server. Publish it, and everyone can find it here."
        primaryAction={addMcpServer}
      />
    );
  }

  const secondaryActions = isMine
    ? [addMcpServer, { ...browseMarketplace, label: "Marketplace" }]
    : [addMcpServer];
  if (!hasComposioKey) {
    return (
      <PromoBanner
        icon={<KeyIcon className="h-6 w-6 text-accent" />}
        title={`Unlock ${COMPOSIO_APP_COUNT} apps`}
        description="Add a Composio key to enable Gmail, GitHub and the rest for everyone here."
        secondaryActions={secondaryActions}
        primaryAction={{
          label: "Add Composio key",
          icon: <ArrowRight02Icon className="h-4 w-4" />,
          href: COMPOSIO_SETUP_PATH,
        }}
      />
    );
  }

  return (
    <>
      <PromoBanner
        icon={<Search01Icon className="h-6 w-6 text-accent" />}
        title="Add any app to this instance"
        description={`Enable any of Composio's ${COMPOSIO_APP_COUNT} apps for everyone here, or add your own MCP server.`}
        secondaryActions={secondaryActions}
        primaryAction={{
          label: `Browse ${COMPOSIO_APP_COUNT} apps`,
          icon: <Search01Icon className="h-4 w-4" />,
          onPress: () => setIsCatalogOpen(true),
        }}
      />
      <ComposioCatalogModal
        isOpen={isCatalogOpen}
        onClose={() => setIsCatalogOpen(false)}
      />
    </>
  );
}
