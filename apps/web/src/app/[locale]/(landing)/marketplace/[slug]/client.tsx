"use client";

import type { ReactNode } from "react";
import DocsGuidesSection from "@/components/seo/DocsGuidesSection";
import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import { BearerTokenModal } from "@/features/integrations/components/BearerTokenModal";
import { IntegrationRelatedIntegrations } from "@/features/integrations/components/IntegrationRelatedIntegrations";
import { IntegrationRelatedWorkflows } from "@/features/integrations/components/IntegrationRelatedWorkflows";
import type {
  CommunityIntegration,
  PublicIntegrationResponse,
} from "@/features/integrations/types";
import type { DocsGuideLink } from "@/lib/docs-links";
import type { CommunityWorkflow } from "@/types/features/workflowTypes";
import {
  type AutomateCombo,
  IntegrationAutomateGuides,
} from "./IntegrationAutomateGuides";
import { IntegrationHeader } from "./IntegrationHeader";
import { IntegrationMetaBar } from "./IntegrationMetaBar";
import { IntegrationRichContent } from "./IntegrationRichContent";
import { IntegrationUseCases } from "./IntegrationUseCases";
import { useAddIntegration } from "./useAddIntegration";

interface IntegrationDetailClientProps {
  integration: PublicIntegrationResponse;
  comparisonSlug?: string;
  alternativeSlug?: string;
  /** Server-picked so related links render in SSR HTML for crawlers. */
  relatedIntegrations: CommunityIntegration[];
  /** Server-fetched so related links render in SSR HTML for crawlers. */
  initialRelatedWorkflows?: CommunityWorkflow[];
  /** Matching automate combos from local JSON (no backend needed). */
  automateCombos?: AutomateCombo[];
  /** Curated docs guides for this slug (server-resolved, fallback included). */
  docsGuides?: readonly DocsGuideLink[];
  /** The marketplace directory page that lists this integration. */
  directoryHref: string;
  /** IntegrationToolsCard, rendered by the server page so the tool markdown never parses in the browser. */
  toolsCard: ReactNode;
}

export function IntegrationDetailClient({
  integration,
  comparisonSlug,
  alternativeSlug,
  relatedIntegrations,
  initialRelatedWorkflows,
  automateCombos,
  docsGuides,
  directoryHref,
  toolsCard,
}: Readonly<IntegrationDetailClientProps>) {
  const add = useAddIntegration(integration);

  // Prepare breadcrumbs matching use-case page format
  const breadcrumbs = [
    { label: "Home", href: "/" },
    { label: "Marketplace", href: "/marketplace" },
    {
      label:
        integration.category.charAt(0).toUpperCase() +
        integration.category.slice(1),
    },
  ];

  return (
    <div className="relative">
      <div className="flex min-h-screen w-screen justify-center overflow-y-auto pt-34 pb-20 relative z-1">
        <div className="container mx-auto w-full max-w-5xl space-y-5 px-4 sm:px-6">
          <PageBreadcrumbs className="mb-3" items={breadcrumbs} />

          <IntegrationHeader
            integration={integration}
            isAdding={add.isAdding}
            isAdded={add.isAdded}
            alreadyHasIntegration={add.alreadyHasIntegration}
            onAdd={add.handleAdd}
            onView={add.viewIntegration}
          />

          <IntegrationMetaBar
            integration={integration}
            isNative={add.isNative}
          />

          <IntegrationUseCases integration={integration} />

          {toolsCard}

          <IntegrationRelatedWorkflows
            integrationId={integration.integrationId}
            variant="section"
            initialWorkflows={initialRelatedWorkflows}
          />

          <IntegrationRichContent
            integration={integration}
            comparisonSlug={comparisonSlug}
            alternativeSlug={alternativeSlug}
            directoryHref={directoryHref}
          />

          <IntegrationRelatedIntegrations integrations={relatedIntegrations} />

          {automateCombos && automateCombos.length > 0 && (
            <IntegrationAutomateGuides combos={automateCombos} />
          )}

          {docsGuides && docsGuides.length > 0 && (
            <DocsGuidesSection
              heading="Guides in the docs"
              guides={docsGuides}
              headingClassName="mb-2 text-2xl font-medium text-foreground"
            />
          )}
        </div>
      </div>

      <BearerTokenModal
        isOpen={add.bearer.isOpen}
        onClose={add.bearer.close}
        integrationId={add.bearer.integrationId}
        integrationName={add.bearer.integrationName}
        methods={add.bearer.methods}
        onSubmit={add.bearer.submit}
        onSignedIn={add.bearer.signedIn}
      />
    </div>
  );
}
