"use client";

import { Form, Modal, Tabs } from "@heroui/react";
import type {
  VaultItemKind,
  VaultItemResponse,
  VaultKindSpec,
} from "@shared/api/generated";

import { modalVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { tabsVariants } from "@/components/shared/tabsVariants";
import { CredentialInput } from "@/features/integrations/components/CredentialInput";

import { useVaultItemForm } from "../hooks/useVaultItemForm";
import { SECRET_STORAGE_NOTE } from "./SecretRequestFields";
import { VaultCheckbox } from "./VaultCheckbox";

const kindTabs = tabsVariants({ variant: "solid", size: "sm", panel: "flush" });

interface VaultItemModalProps {
  /** The item to rename or replace; null adds a new one. */
  item: VaultItemResponse | null;
  /** Every kind and its form, from the API. */
  kinds: VaultKindSpec[];
  isOpen: boolean;
  isSaving: boolean;
  onClose: () => void;
  onSave: (form: ReturnType<typeof useVaultItemForm>) => void;
}

/** Add an item, or rename one and replace its values; nothing stored is ever filled back in. */
export function VaultItemModal({
  item,
  kinds,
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
                kinds={kinds}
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
  kinds,
  isSaving,
  onSave,
}: Pick<VaultItemModalProps, "item" | "kinds" | "isSaving" | "onSave">) {
  const form = useVaultItemForm(item, kinds);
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
                {form.kinds.map(({ kind, label }) => (
                  <Tabs.Tab key={kind} id={kind} className={kindTabs.tab()}>
                    {label}
                    <Tabs.Indicator className={kindTabs.tabIndicator()} />
                  </Tabs.Tab>
                ))}
              </Tabs.List>
            </Tabs.ListContainer>
          </Tabs>
        )}
        {form.fields.map(({ field, holds_value }, index) => (
          <CredentialInput
            key={`${form.kind}-${field.name}`}
            field={
              item && holds_value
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
        {form.canIncludeSubdomains && (
          <VaultCheckbox
            isSelected={form.includeSubdomains}
            onChange={form.setIncludeSubdomains}
            isDisabled={isSaving}
          >
            Also use it on its subdomains (off: only on {form.values.site})
          </VaultCheckbox>
        )}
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
