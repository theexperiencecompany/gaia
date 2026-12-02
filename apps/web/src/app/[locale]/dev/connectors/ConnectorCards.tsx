"use client";

import type { MyIntegrationItem } from "@shared/api/generated";
import { withStatus } from "@/app/[locale]/dev/connectors/fixtures";
import IntegrationConnectionPrompt from "@/features/chat/components/bubbles/bot/IntegrationConnectionPrompt";
import { GalleryCell } from "./GalleryCell";
import type { CellScript } from "./useCellScript";

/** One chat connect card in one state. */
export interface CardCell {
  state: string;
  integration: MyIntegrationItem;
  status: MyIntegrationItem["status"];
  /** What the agent asked the user for in the card. */
  ask: string;
  expired?: boolean;
  script?: CellScript;
}

/** Chat connect cards, each from its stored status; a scripted one starts from idle. */
export function ConnectorCards({ cells }: { cells: CardCell[] }) {
  return (
    <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
      {cells.map(
        ({ state, integration, status, ask, expired = false, script }) => {
          const cardIntegration = withStatus(
            integration,
            status === "not_connected" && integration.source === "custom"
              ? "created"
              : status,
          );
          return (
            <GalleryCell
              key={`${integration.id}/${state}`}
              component="IntegrationConnectionPrompt"
              state={`${integration.name}: ${state}`}
              integrations={[cardIntegration]}
              script={script}
            >
              <IntegrationConnectionPrompt
                integration_connection_required={{
                  integration_id: integration.id,
                  integration_name: integration.name,
                  message: expired
                    ? `Your ${integration.name} key stopped working. Paste a new one to reconnect.`
                    : ask,
                  expired,
                  add_account: false,
                  connected_accounts: [],
                  reconnect_account: null,
                }}
              />
            </GalleryCell>
          );
        },
      )}
    </div>
  );
}
