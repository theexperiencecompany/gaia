import type { SecretRequestPreview } from "@shared/api/generated";

import { TruncatedText } from "@/components/shared/TruncatedText";

import type { SecretRequestState } from "../hooks/useSecretRequest";
import { SecretRequestFields } from "./SecretRequestFields";
import { SecretRequestStatus } from "./SecretRequestStatus";
import { VaultMark } from "./VaultMark";

const MARK_SIZE = 22;

interface SecretRequestCardViewProps {
  /** What the run streamed: heads the card while the live request loads. */
  streamed: SecretRequestPreview;
  state: SecretRequestState;
}

/** The chat card asking for a secret: what it is for, its fields, and nothing it ever shows back. */
export function SecretRequestCardView({
  streamed,
  state,
}: SecretRequestCardViewProps) {
  const { phase } = state;
  const preview =
    phase.kind === "ready" || phase.kind === "saved" ? phase.preview : streamed;
  return (
    <div className="w-full max-w-md rounded-2xl bg-zinc-800 p-4 text-white">
      <div className="flex flex-col gap-3">
        <div className="flex items-start gap-3">
          <div className="flex size-8 shrink-0 items-center justify-center rounded-xl bg-zinc-900">
            <VaultMark
              site={preview.site}
              iconUrl={preview.icon_url}
              size={MARK_SIZE}
            />
          </div>
          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
            <TruncatedText className="text-sm font-medium">
              {preview.title}
            </TruncatedText>
            <TruncatedText lines={2} className="text-xs text-zinc-400">
              {preview.purpose}
            </TruncatedText>
          </div>
        </div>
        {phase.kind === "ready" ? (
          <SecretRequestFields
            preview={phase.preview}
            isSaving={state.isSaving}
            error={state.error}
            onSubmit={state.submit}
            size="sm"
          />
        ) : (
          <SecretRequestStatus phase={phase} />
        )}
      </div>
    </div>
  );
}
