"use client";

import type { ConnectorCardInfo } from "@shared/api/generated";
import {
  AWS_CLI,
  draftedConnector,
  draftedGitlab,
  draftedKubectl,
  GITHUB_CLI,
  RESEND,
} from "@/app/[locale]/dev/connectors/fixtures";
import { ConnectorKeyInfo } from "@/features/integrations/components/ConnectorKeyInfo";
import { firstKeyMethod } from "@/features/integrations/utils/connectMethods";
import { GalleryCell, GallerySection } from "./GalleryCell";

const KEY_INFO_STATES: {
  state: string;
  connector: ConnectorCardInfo | null | undefined;
}[] = [
  { state: "one host (Resend)", connector: RESEND.connector },
  { state: "three hosts (GitHub CLI)", connector: GITHUB_CLI.connector },
  { state: "drafted in chat", connector: draftedConnector(null).connector },
  {
    state: "ten hosts, wildcard first, three fields",
    connector: AWS_CLI.connector,
  },
  {
    state: "a file key, no key page",
    connector: draftedKubectl(null).connector,
  },
  {
    state: "the user's own host, before they type it",
    connector: draftedGitlab(null).connector,
  },
];

export function KeyInfoSection() {
  return (
    <GallerySection id="key-info" title="Where the key goes">
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        {KEY_INFO_STATES.map(
          ({ state, connector }) =>
            connector && (
              <GalleryCell
                key={state}
                component="ConnectorKeyInfo"
                state={state}
              >
                <div className="max-w-md rounded-2xl bg-zinc-800 p-3">
                  <ConnectorKeyInfo
                    connector={connector}
                    keyMethod={firstKeyMethod(connector)}
                  />
                </div>
              </GalleryCell>
            ),
        )}
      </div>
    </GallerySection>
  );
}
