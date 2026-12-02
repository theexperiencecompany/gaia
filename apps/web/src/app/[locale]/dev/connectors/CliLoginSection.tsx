"use client";

import { CLI_LOGIN_CELLS } from "@/app/[locale]/dev/connectors/cliLoginFixtures";
import { GITHUB_CLI } from "@/app/[locale]/dev/connectors/fixtures";
import { type CardCell, ConnectorCards } from "./ConnectorCards";
import { GallerySection } from "./GalleryCell";

const ASK = "Connect the GitHub CLI so I can check the failing Actions run.";

const CELLS: CardCell[] = [
  {
    state: "sign in or use a key",
    integration: GITHUB_CLI,
    status: "not_connected",
    ask: ASK,
  },
  ...CLI_LOGIN_CELLS.map(
    ({ state, integration }): CardCell => ({
      state,
      integration,
      status: "not_connected",
      ask: ASK,
    }),
  ),
];

export function CliLoginSection() {
  return (
    <GallerySection
      id="cli-login"
      title="CLI sign-in"
      note="The first card signs in live: the link and code show, and the gallery approves it a few seconds later. The rest each stay in one phase until you act; a code with 'wrong' in it is refused."
    >
      <ConnectorCards cells={CELLS} />
    </GallerySection>
  );
}
