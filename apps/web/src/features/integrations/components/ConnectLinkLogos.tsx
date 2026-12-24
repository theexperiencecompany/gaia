import { ArrowDataTransferHorizontalIcon } from "@icons";
import type { ConnectLinkPreviewResponse } from "@shared/api/generated";
import Image from "next/image";
import { IconTile } from "@/components/shared/IconTile";
import { IntegrationIcon } from "./IntegrationIcon";

interface ConnectLinkLogosProps {
  preview: Pick<ConnectLinkPreviewResponse, "integration_id" | "icon_url">;
}

const LOGO_SIZE = 40;

/** GAIA's logo and the integration's, side by side, for the connect-link page. */
export function ConnectLinkLogos({ preview }: Readonly<ConnectLinkLogosProps>) {
  return (
    <div className="mb-6 flex items-center justify-center gap-4">
      <IconTile size="lg">
        <Image
          src="/images/logos/logo.webp"
          alt="GAIA"
          width={LOGO_SIZE}
          height={LOGO_SIZE}
          priority
        />
      </IconTile>
      <ArrowDataTransferHorizontalIcon className="h-5 w-5 text-ink-faint" />
      <IconTile size="lg">
        <IntegrationIcon
          integrationId={preview.integration_id}
          iconUrl={preview.icon_url}
          size={LOGO_SIZE}
          loading="eager"
        />
      </IconTile>
    </div>
  );
}
