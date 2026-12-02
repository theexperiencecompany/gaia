"use client";

import { ScrollShadow, Skeleton } from "@heroui/react";
import { Add01Icon, LockPasswordIcon } from "@icons";
import type { VaultItemResponse } from "@shared/api/generated";
import { useState } from "react";

import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";
import { useConfirmation } from "@/hooks/useConfirmation";

import type { useVaultItemForm } from "../hooks/useVaultItemForm";
import { useVaultItems } from "../hooks/useVaultItems";
import { VaultItemModal } from "./VaultItemModal";
import { VaultItemRow } from "./VaultItemRow";

type Editing = { item: VaultItemResponse | null } | null;

/** Settings, Vault: the user's logins, keys and notes, by name and place only, never by value. */
export function VaultSettings() {
  const vault = useVaultItems();
  const { confirm, confirmationProps } = useConfirmation();
  const [editing, setEditing] = useState<Editing>(null);

  const save = async (form: ReturnType<typeof useVaultItemForm>) => {
    const item = editing?.item ?? null;
    if (item) {
      await vault.updateItem({
        itemId: item.id,
        body: form.updateRequest(),
      });
    } else {
      await vault.createItem(form.createRequest());
    }
    setEditing(null);
  };

  const remove = async (item: VaultItemResponse) => {
    const confirmed = await confirm({
      title: `Delete ${item.name}`,
      message: "GAIA won't be able to use it any more. This cannot be undone.",
      confirmText: "Delete",
      cancelText: "Keep it",
      variant: "destructive",
    });
    if (confirmed) vault.deleteItem(item.id);
  };

  return (
    <SettingsPage>
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-medium text-white">Vault</h2>
          <p className="mt-1 text-sm leading-relaxed text-zinc-400">
            Logins, API keys and notes GAIA can use for you. They are stored
            encrypted, used only where you allow, and never shown to you, the AI
            or anyone else.
          </p>
        </div>
        <GaiaButton
          size="sm"
          variant="primary"
          onPress={() => setEditing({ item: null })}
        >
          <Add01Icon className="size-4" />
          Add
        </GaiaButton>
      </div>

      {vault.isLoading ? (
        <div className="flex flex-col gap-2">
          <Skeleton className="h-16 w-full rounded-2xl" />
          <Skeleton className="h-16 w-full rounded-2xl" />
        </div>
      ) : vault.error ? (
        <div className="flex flex-col items-center gap-3 rounded-2xl bg-zinc-800/40 p-6 text-center text-sm text-zinc-400">
          <span>Couldn&apos;t load your vault.</span>
          <GaiaButton
            size="sm"
            variant="default-soft"
            onPress={() => void vault.refetch()}
          >
            Retry
          </GaiaButton>
        </div>
      ) : vault.items.length === 0 ? (
        <div className="flex flex-col items-center justify-center gap-3 rounded-2xl bg-zinc-800/40 p-8 text-center">
          <div className="rounded-full bg-zinc-900 p-3">
            <LockPasswordIcon className="size-5 text-zinc-500" />
          </div>
          <p className="text-sm text-zinc-400">Your vault is empty</p>
          <p className="text-xs text-zinc-500">
            Add a login and GAIA can sign in for you, without seeing the
            password.
          </p>
        </div>
      ) : (
        <ScrollShadow className="max-h-[640px]">
          <div className="flex flex-col gap-2 pr-1">
            {vault.items.map((item) => (
              <VaultItemRow
                key={item.id}
                item={item}
                kindLabel={
                  vault.kinds.find((spec) => spec.kind === item.kind)?.label ??
                  item.kind
                }
                onEdit={(target) => setEditing({ item: target })}
                onDelete={(target) => void remove(target)}
                onRevoke={vault.revokeGrant}
                revokingId={vault.revokingId}
              />
            ))}
          </div>
        </ScrollShadow>
      )}

      <VaultItemModal
        item={editing?.item ?? null}
        kinds={vault.kinds}
        isOpen={editing !== null}
        isSaving={vault.isSaving}
        onClose={() => setEditing(null)}
        onSave={(form) => void save(form)}
      />
      <ConfirmationDialog {...confirmationProps} />
    </SettingsPage>
  );
}
