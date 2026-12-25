"use client";

import { Kbd, Modal, Tabs } from "@heroui/react";
import type { MyIntegrationItem } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { toneVariants } from "@shared/cards/tone";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
// The renderer takes streamdown's Components, not react-markdown's: the two are
// structurally incompatible, and react-markdown's is not assignable to it.
import type { Components } from "streamdown";
import {
  fillVariants,
  hairlineVariants,
  modalVariants,
} from "@/components/shared/controlVariants";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IconTile } from "@/components/shared/IconTile";
import { tabsVariants } from "@/components/shared/tabsVariants";
import { MarkdownRenderer } from "@/features/chat";
import CustomAnchor from "@/features/chat/components/code-block/CustomAnchor";
import {
  InstructionsConflictNotice,
  MAX_INSTRUCTIONS_CHARS,
  type UseInstructionsResult,
} from "@/features/instructions";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { LazyMentionEditor } from "@/features/integrations/components/LazyMentionEditor";
import { MentionChip } from "@/features/integrations/components/MentionChip";
import {
  decodeMentionHref,
  MENTION_LINK_PROTOCOL,
  mentionsToMarkdownLinks,
} from "@/features/integrations/utils/toolMentions";
import { usePlatform } from "@/hooks/ui/usePlatform";

const MENTION_PROTOCOLS = [MENTION_LINK_PROTOCOL];

interface IntegrationInstructionsModalProps {
  isOpen: boolean;
  onClose: () => void;
  integration: MyIntegrationItem;
  instructions: UseInstructionsResult;
  toolNames: string[];
}

export const IntegrationInstructionsModal = ({
  isOpen,
  onClose,
  integration,
  instructions,
  toolNames,
}: IntegrationInstructionsModalProps) => {
  const {
    draft: value,
    setDraft: setValue,
    isDirty,
    isSaving,
    isRefreshing,
    hasConflict,
    save,
    keepMine,
    loadLatest,
    discard,
  } = instructions;
  const [tab, setTab] = useState("write");
  const [wasOpen, setWasOpen] = useState(isOpen);
  const { isMac, modifierKeyName } = usePlatform();

  // Render-phase state adjustment, not an effect, avoids a stale frame.
  if (isOpen !== wasOpen) {
    setWasOpen(isOpen);
    if (isOpen) setTab("write");
  }

  // The draft lives in the hook, so closing without saving must drop it.
  const handleClose = useCallback(() => {
    discard();
    onClose();
  }, [discard, onClose]);

  const canMention = toolNames.length > 0;

  const renderMentionIcon = useCallback(
    () => (
      <IntegrationIcon
        integrationId={integration.id}
        iconUrl={integration.iconUrl}
        category={integration.category}
        size={16}
      />
    ),
    [integration.id, integration.iconUrl, integration.category],
  );

  // Preview: mentions become `mention:` links the anchor override renders as
  // chips, so they look the same as in the editor.
  const previewContent = useMemo(
    () => mentionsToMarkdownLinks(value, toolNames),
    [value, toolNames],
  );

  const previewComponents = useMemo<Components>(
    () => ({
      a: ({ href, children }) => {
        const name = typeof href === "string" ? decodeMentionHref(href) : null;
        if (name !== null) {
          return (
            <span className="mx-0.5 inline-flex translate-y-0.5">
              <MentionChip name={name} icon={renderMentionIcon()} />
            </span>
          );
        }
        return <CustomAnchor href={href}>{children}</CustomAnchor>;
      },
    }),
    [renderMentionIcon],
  );

  const canSave = isDirty && !isSaving && !hasConflict;

  const handleSave = useCallback(async () => {
    if (await save()) onClose();
  }, [save, onClose]);

  const handleKeepMine = useCallback(async () => {
    if (await keepMine()) onClose();
  }, [keepMine, onClose]);

  // Cmd/Ctrl+Enter saves. Mirror BearerTokenModal: a ref keeps the listener
  // stable while always reading the latest state. (Escape is handled by the
  // Modal's built-in dismiss.)
  const saveShortcutRef = useRef({ isMac, canSave, handleSave });
  useEffect(() => {
    saveShortcutRef.current = { isMac, canSave, handleSave };
  });

  useEffect(() => {
    if (!isOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      const {
        isMac: mac,
        canSave: allowed,
        handleSave: save,
      } = saveShortcutRef.current;
      const modifier = mac ? e.metaKey : e.ctrlKey;
      if (modifier && e.key === "Enter" && allowed) {
        e.preventDefault();
        void save();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [isOpen]);

  return (
    <Modal
      isOpen={isOpen}
      onOpenChange={(open) => {
        if (!open) handleClose();
      }}
    >
      <Modal.Backdrop variant="blur">
        <Modal.Container placement="center">
          <Modal.Dialog
            className={modalVariants({
              size: "2xl",
              surface: "glass",
              className: hairlineVariants({ className: "max-w-2xl" }),
            })}
          >
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header className="flex gap-3">
              <IconTile size="md">
                <IntegrationIcon
                  integrationId={integration.id}
                  iconUrl={integration.iconUrl}
                  category={integration.category}
                  size={26}
                />
              </IconTile>
              <div className="flex min-w-0 flex-col gap-0.5">
                <Modal.Heading
                  className={toneVariants({
                    tone: "ink",
                    className: "text-lg font-semibold",
                  })}
                >
                  Custom instructions for {integration.name}
                </Modal.Heading>
                <span className="text-sm font-light text-ink-muted">
                  Tell GAIA how you use {integration.name}.
                  {canMention ? " Type @ to mention a tool." : ""} Markdown
                  supported.
                </span>
              </div>
            </Modal.Header>

            <Modal.Body className="flex flex-col gap-3">
              <Tabs
                selectedKey={tab}
                onSelectionChange={(key) => setTab(String(key))}
                variant="primary"
              >
                <Tabs.List
                  aria-label="Instructions editor"
                  className={fillVariants({ fill: "raised" })}
                >
                  <Tabs.Tab id="write">
                    Write
                    <Tabs.Indicator
                      className={fillVariants({ fill: "control" })}
                    />
                  </Tabs.Tab>
                  <Tabs.Tab id="preview">
                    Preview
                    <Tabs.Indicator
                      className={fillVariants({ fill: "control" })}
                    />
                  </Tabs.Tab>
                </Tabs.List>

                <Tabs.Panel
                  id="write"
                  className={tabsVariants({ panel: "flush" }).tabPanel()}
                >
                  <LazyMentionEditor
                    value={value}
                    onChange={setValue}
                    toolNames={toolNames}
                    renderMentionIcon={renderMentionIcon}
                    maxLength={MAX_INSTRUCTIONS_CHARS}
                    placeholder={`e.g. Focus on #eng, #design, and #pm.\nNever post to #general.\nDefault to a friendly, concise tone.`}
                  />

                  <div className="mt-2 flex items-center justify-between text-xs font-light text-ink-faint">
                    <span>
                      {canMention
                        ? "Type @ to mention a tool"
                        : "Markdown supported"}
                    </span>
                    <span>
                      {value.length} / {MAX_INSTRUCTIONS_CHARS}
                    </span>
                  </div>
                </Tabs.Panel>

                <Tabs.Panel
                  id="preview"
                  className={tabsVariants({ panel: "flush" }).tabPanel()}
                >
                  <div
                    className={surfaceVariants({
                      tone: "raised",
                      className: "min-h-60",
                    })}
                  >
                    {value.trim() ? (
                      <MarkdownRenderer
                        content={previewContent}
                        className="text-sm"
                        components={previewComponents}
                        extraLinkProtocols={MENTION_PROTOCOLS}
                      />
                    ) : (
                      <EmptyState
                        size="card"
                        pose="pen"
                        title="Nothing to preview yet"
                        description="Switch to Write and tell GAIA how to use this app."
                      />
                    )}
                  </div>
                </Tabs.Panel>
              </Tabs>

              {hasConflict && (
                <InstructionsConflictNotice
                  isSaving={isSaving}
                  isRefreshing={isRefreshing}
                  onLoadLatest={loadLatest}
                  onKeepMine={handleKeepMine}
                />
              )}
            </Modal.Body>

            <Modal.Footer>
              <GaiaButton
                variant="ghost"
                onPress={handleClose}
                isDisabled={isSaving}
              >
                Cancel
                <Kbd>
                  <Kbd.Abbr keyValue="escape" />
                </Kbd>
              </GaiaButton>
              <GaiaButton
                onPress={handleSave}
                isPending={isSaving}
                isDisabled={!canSave}
                variant="primary"
              >
                Save instructions
                {!isSaving && (
                  <Kbd>
                    <Kbd.Abbr keyValue={modifierKeyName} />
                    <Kbd.Abbr keyValue="enter" />
                  </Kbd>
                )}
              </GaiaButton>
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
};
