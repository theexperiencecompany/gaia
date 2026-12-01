import type { ConnectLinkPreviewResponse } from "@shared/api/generated";

import { LINK_LOGO_SIZE, LinkLogoPair } from "@/components/shared/LinkLogoPair";

import { IntegrationIcon } from "./IntegrationIcon";

interface ConnectLinkLogosProps {
  preview: Pick<ConnectLinkPreviewResponse, "integration_id" | "icon_url">;
}

/** GAIA's logo and the integration's, side by side, for the connect-link page. */
export function ConnectLinkLogos({ preview }: ConnectLinkLogosProps) {
  return (
    <LinkLogoPair>
      <IntegrationIcon
        integrationId={preview.integration_id}
        iconUrl={preview.icon_url}
        size={LINK_LOGO_SIZE}
        loading="eager"
      />
    </LinkLogoPair>
  );
}
