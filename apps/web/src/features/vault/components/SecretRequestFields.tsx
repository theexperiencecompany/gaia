import type { SecretRequestPreview } from "@shared/api/generated";
import { useState } from "react";

import { ConnectorKeyForm } from "@/features/integrations/components/ConnectorKeyForm";

import { VaultCheckbox } from "./VaultCheckbox";

/** The quiet line under every secret form: what GAIA does with the value, and what it never does. */
export const SECRET_STORAGE_NOTE =
  "Stored encrypted. GAIA can use it but never shows it.";

interface SecretRequestFieldsProps {
  preview: SecretRequestPreview;
  isSaving: boolean;
  error: string | null;
  /** addHosts: the user ticked every new host the preview names. */
  onSubmit: (values: Record<string, string>, addHosts: boolean) => void;
  /** sm is the chat card's compact form; md is the link page's. */
  size: "sm" | "md";
}

/** A secret request's fields, from its target's own spec, with the one button that saves them. */
export function SecretRequestFields({
  preview,
  isSaving,
  error,
  onSubmit,
  size,
}: SecretRequestFieldsProps) {
  const [addHosts, setAddHosts] = useState(false);
  const label = preview.kind === "vault_item" ? "Save" : "Connect";
  return (
    <div className="flex w-full flex-col gap-2 text-left">
      {preview.new_hosts.length > 0 && (
        <VaultCheckbox
          isSelected={addHosts}
          onChange={setAddHosts}
          isDisabled={isSaving}
        >
          Also use it on {preview.new_hosts.join(", ")}
        </VaultCheckbox>
      )}
      <ConnectorKeyForm
        fields={preview.fields}
        submitLabel={isSaving ? "Saving" : label}
        isPending={isSaving}
        error={error}
        onSubmit={(values) => onSubmit(values, addHosts)}
        size={size}
        autoFocus={size === "md"}
      />
      <p className="text-xs text-zinc-500">{SECRET_STORAGE_NOTE}</p>
    </div>
  );
}
