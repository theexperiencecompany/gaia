"use client";

import type { MyIntegrationItem } from "@shared/api/generated";
import {
  AWS_CLI,
  draftedConnector,
  draftedGitlab,
  draftedKubectl,
  PENDING_KEY_MARKER,
  REFUSED_KEY_MARKER,
  RESEND,
  TWILIO,
} from "@/app/[locale]/dev/connectors/fixtures";
import { type CardCell, ConnectorCards } from "./ConnectorCards";
import { GallerySection } from "./GalleryCell";

const KUBECONFIG = `apiVersion: v1
kind: Config
clusters:
  - name: acme-prod
    cluster:
      server: https://k8s.acme.dev
users:
  - name: gaia
    user:
      token: kube_live_3c9e
contexts:
  - name: acme-prod
    context: { cluster: acme-prod, user: gaia }
current-context: acme-prod`;

/** Every state of a one-key card, the key typed into the method's one field. */
function keyCells(
  integration: MyIntegrationItem,
  field: string,
  keyPrefix: string,
  ask: string,
): CardCell[] {
  const typed = (key: string, submitKey = false) => ({
    fields: { [field]: key },
    submitKey,
  });
  const states: Omit<CardCell, "integration" | "ask">[] = [
    { state: "not connected", status: "not_connected" },
    {
      state: "key typed",
      status: "not_connected",
      script: typed(`${keyPrefix}_live_9f2c41`),
    },
    {
      state: "verifying",
      status: "not_connected",
      script: typed(`${keyPrefix}_${PENDING_KEY_MARKER}_77a1`, true),
    },
    {
      state: "failed (key refused)",
      status: "not_connected",
      script: typed(`${keyPrefix}_${REFUSED_KEY_MARKER}_03be`, true),
    },
    {
      state: "connected just now",
      status: "not_connected",
      script: typed(`${keyPrefix}_live_5d8e20`, true),
    },
    { state: "expired / disconnected", status: "expired", expired: true },
    { state: "connected, after reload", status: "connected" },
  ];
  return states.map((cell) => ({ ...cell, integration, ask }));
}

function manyFieldCells(ownerId: string | null): CardCell[] {
  const aws = (
    state: string,
    fields?: Record<string, string>,
    submitKey = false,
  ): CardCell => ({
    state,
    integration: AWS_CLI,
    status: "not_connected",
    ask: "Connect the AWS CLI so I can check last month's bill.",
    script: fields && { fields, submitKey },
  });
  const awsKey = {
    access_key_id: "AKIA4EXAMPLE7Q2D",
    secret_access_key: "wJalr/K7MDENG/bPxRfiCY",
    region: "eu-west-1",
  };
  return [
    aws("three fields"),
    aws("fields typed", awsKey),
    aws(
      "failed (key refused)",
      { ...awsKey, secret_access_key: `${REFUSED_KEY_MARKER}_bPxRfiCY` },
      true,
    ),
    aws("connected just now", awsKey, true),
    {
      state: "a text field beside a secret",
      integration: TWILIO,
      status: "not_connected",
      ask: "Connect Twilio so I can text the on-call engineer.",
    },
    {
      state: "a file field",
      integration: draftedKubectl(ownerId),
      status: "not_connected",
      ask: "I set up kubectl. Paste or upload your kubeconfig to connect it.",
    },
    {
      state: "the user's own host",
      integration: draftedGitlab(ownerId),
      status: "not_connected",
      ask: "I set up GitLab. Enter your GitLab host and a token to connect it.",
    },
    {
      state: "own host typed",
      integration: draftedGitlab(ownerId),
      status: "not_connected",
      ask: "I set up GitLab. Enter your GitLab host and a token to connect it.",
      script: { fields: { host: "gitlab.acme.dev" } },
    },
    {
      state: "kubeconfig pasted",
      integration: draftedKubectl(ownerId),
      status: "not_connected",
      ask: "I set up kubectl. Paste or upload your kubeconfig to connect it.",
      script: { fields: { kubeconfig: KUBECONFIG } },
    },
  ];
}

export function ChatCardSection({ ownerId }: { ownerId: string | null }) {
  return (
    <GallerySection
      id="chat-card"
      title="Chat connect card"
      note="Scripted cells type a key and press connect against the fixture transport: a key with 'pending' never answers, one with 'revoked' is refused."
    >
      <ConnectorCards
        cells={keyCells(
          RESEND,
          "api_key",
          "re",
          "Connect Resend so I can send the launch email.",
        )}
      />
      <ConnectorCards
        cells={keyCells(
          draftedConnector(ownerId),
          "api_key",
          "plsb",
          "I set up Plausible Analytics. Paste your API key to connect it.",
        )}
      />
      <ConnectorCards cells={manyFieldCells(ownerId)} />
    </GallerySection>
  );
}
