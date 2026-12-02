import { LINK_LOGO_SIZE, LinkLogoPair } from "@/components/shared/LinkLogoPair";
import { TruncatedText } from "@/components/shared/TruncatedText";

import type { SecretRequestState } from "../hooks/useSecretRequest";
import { SecretRequestFields } from "./SecretRequestFields";
import { SecretRequestStatus } from "./SecretRequestStatus";
import { VaultMark } from "./VaultMark";

interface SecretLinkViewProps {
  state: SecretRequestState;
  /** The page's own path, where sign-in returns to. */
  returnPath: string;
}

/** The short-link page's body: GAIA and what the secret is for, a title, one line, the fields. */
export function SecretLinkView({ state, returnPath }: SecretLinkViewProps) {
  const { phase } = state;
  const preview =
    phase.kind === "ready" || phase.kind === "saved" ? phase.preview : null;
  return (
    <div className="flex flex-col items-center">
      <LinkLogoPair>
        <VaultMark
          site={preview?.site ?? null}
          iconUrl={preview?.icon_url ?? null}
          size={LINK_LOGO_SIZE}
        />
      </LinkLogoPair>
      <h1 className="mb-2 w-full text-xl font-semibold text-white">
        <TruncatedText>
          {preview?.title ?? "Add a secret to GAIA"}
        </TruncatedText>
      </h1>
      {preview && (
        <p className="mb-6 text-sm text-zinc-400">{preview.purpose}</p>
      )}
      {phase.kind === "ready" ? (
        <SecretRequestFields
          preview={phase.preview}
          isSaving={state.isSaving}
          error={state.error}
          onSubmit={state.submit}
          size="md"
        />
      ) : (
        <SecretRequestStatus phase={phase} returnPath={returnPath} />
      )}
    </div>
  );
}
