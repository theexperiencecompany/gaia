"use client";

import { IntegrationsPage } from "@heygaia/effect-ui/pages/integrations/IntegrationsPage";
import { EffectRoot } from "@/components/effect/EffectRoot";

const INTEGRATIONS_PROPS = {};

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectIntegrationsPage({
  apiBaseUrl,
}: {
  readonly apiBaseUrl: string;
}) {
  return (
    <EffectRoot
      component={IntegrationsPage}
      props={INTEGRATIONS_PROPS}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
