"use client";

import { Form, Modal, Tabs } from "@heroui/react";
import type { VaultItemKind, VaultItemResponse } from "@shared/api/generated";

import { modalVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { tabsVariants } from "@/components/shared/tabsVariants";
import { CredentialInput } from "@/features/integrations/components/CredentialInput";

import {
  VAULT_KIND_LABELS,
  VAULT_KINDS,
  VAULT_VALUE_FIELDS,
} from "../constants";
import { useVaultItemForm } from "../hooks/useVaultItemForm";
import { SECRET_STORAGE_NOTE } from "./SecretRequestFields";

const kindTabs = tabsVariants({ variant: "solid", size: "sm", panel: "flush" });

interface VaultItemModalProps {
  /** The item to rename or replace; null adds a new one. */
  item: VaultItemResponse | null;
  isOpen: boolean;
  isSaving: boolean;
  onClose: () => void;
  onSave: (form: ReturnType<typeof useVaultItemForm>) => void;
}

/** Add an item, or rename one and replace its values; nothing stored is ever filled back in. */
export function VaultItemModal({
  item,
  isOpen,
  isSaving,
  onClose,
  onSave,
}: VaultItemModalProps) {
  return (
    <Modal isOpen={isOpen} onOpenChange={(open) => !open && onClose()}>
      <Modal.Backdrop isDismissable={!isSaving}>
        <Modal.Container scroll="inside">
          <Modal.Dialog className={modalVariants({ size: "xl" })}>
            <Modal.CloseTrigger aria-label="Close" />
            {isOpen && (
              <VaultItemFormBody
                item={item}
                isSaving={isSaving}
                onSave={onSave}
              />
            )}
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}

function VaultItemFormBody({
  item,
  isSaving,
  onSave,
}: Pick<VaultItemModalProps, "item" | "isSaving" | "onSave">) {
  const form = useVaultItemForm(item);
  return (
    <Form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        if (form.isComplete && !isSaving) onSave(form);
      }}
    >
      <Modal.Header>
        <h2 className="text-base font-medium text-white">
          {item ? `Edit ${item.name}` : "Add to your vault"}
        </h2>
      </Modal.Header>
      <Modal.Body className="flex flex-col gap-3">
        {!item && (
          <Tabs
            className={kindTabs.base()}
            selectedKey={form.kind}
            onSelectionChange={(key) => form.setKind(key as VaultItemKind)}
            aria-label="Kind of item"
          >
            <Tabs.ListContainer>
              <Tabs.List className={kindTabs.tabList()}>
                {VAULT_KINDS.map((kind) => (
                  <Tabs.Tab key={kind} id={kind} className={kindTabs.tab()}>
                    {VAULT_KIND_LABELS[kind]}
                    <Tabs.Indicator className={kindTabs.tabIndicator()} />
                  </Tabs.Tab>
                ))}
              </Tabs.List>
            </Tabs.ListContainer>
          </Tabs>
        )}
        {form.fields.map(({ field }, index) => (
          <CredentialInput
            key={`${form.kind}-${field.name}`}
            field={
              item && VAULT_VALUE_FIELDS.has(field.name)
                ? { ...field, placeholder: "Leave empty to keep the saved one" }
                : field
            }
            value={form.values[field.name] ?? ""}
            onChange={(value) => form.setValue(field.name, value)}
            isInvalid={false}
            isDisabled={isSaving}
            size="md"
            isLabelHidden={false}
            autoFocus={index === 0}
          />
        ))}
        <p className="text-xs text-zinc-500">{SECRET_STORAGE_NOTE}</p>
      </Modal.Body>
      <Modal.Footer>
        <GaiaButton
          type="submit"
          variant="primary"
          isPending={isSaving}
          isDisabled={!form.isComplete}
        >
          {item ? "Save changes" : "Save"}
        </GaiaButton>
      </Modal.Footer>
    </Form>
  );
}
