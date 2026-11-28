"use client";

import type { MyIntegrationItem } from "@shared/api/generated";
import IntegrationConnectionPrompt from "@/features/chat/components/bubbles/bot/IntegrationConnectionPrompt";

import {
  draftedConnector,
  PENDING_KEY_MARKER,
  REFUSED_KEY_MARKER,
  RESEND,
  withStatus,
} from "./fixtures";
import { GalleryCell, GallerySection } from "./GalleryCell";
import type { CellScript } from "./useCellScript";

interface CardState {
  state: string;
  status: MyIntegrationItem["status"];
  expired?: boolean;
  script?: CellScript;
}

function cardStates(keyPrefix: string): CardState[] {
  return [
    { state: "not connected", status: "not_connected" },
    {
      state: "key typed",
      status: "not_connected",
      script: { key: `${keyPrefix}_live_9f2c41` },
    },
    {
      state: "verifying",
      status: "not_connected",
      script: {
        key: `${keyPrefix}_${PENDING_KEY_MARKER}_77a1`,
        submitKey: true,
      },
    },
    {
      state: "failed (key refused)",
      status: "not_connected",
      script: {
        key: `${keyPrefix}_${REFUSED_KEY_MARKER}_03be`,
        submitKey: true,
      },
    },
    {
      state: "connected just now",
      status: "not_connected",
      script: { key: `${keyPrefix}_live_5d8e20`, submitKey: true },
    },
    { state: "expired / disconnected", status: "expired", expired: true },
    { state: "connected, after reload", status: "connected" },
  ];
}

const RESEND_STATES = cardStates("re");
const DRAFTED_STATES = cardStates("plsb");

interface ConnectorCardsProps {
  integration: MyIntegrationItem;
  states: CardState[];
  ask: string;
}

function ConnectorCards({ integration, states, ask }: ConnectorCardsProps) {
  return (
    <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
      {states.map(({ state, status, expired = false, script }) => {
        // A pre-connected card starts from its stored status; a scripted one from idle.
        const cardIntegration = withStatus(
          integration,
          status === "not_connected" && integration.source === "custom"
            ? "created"
            : status,
        );
        return (
          <GalleryCell
            key={state}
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
      })}
    </div>
  );
}

export function ChatCardSection({ ownerId }: { ownerId: string | null }) {
  return (
    <GallerySection
      id="chat-card"
      title="Chat connect card"
      note="Scripted cells type a key and press connect against the fixture transport: a key with 'pending' never answers, one with 'revoked' is refused."
    >
      <ConnectorCards
        integration={RESEND}
        states={RESEND_STATES}
        ask="Connect Resend so I can send the launch email."
      />
      <ConnectorCards
        integration={draftedConnector(ownerId)}
        states={DRAFTED_STATES}
        ask="I set up Plausible Analytics. Paste your API key to connect it."
      />
    </GallerySection>
  );
}
