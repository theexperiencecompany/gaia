import { usePathname } from "next/navigation";
import type React from "react";
import { useEffect, useImperativeHandle, useMemo, useRef } from "react";

import FilePreview from "@/features/chat/components/files/FilePreview";
import { ALLOWED_FILE_TYPES } from "@/features/chat/constants/files";
import { useCalendarEventSelection } from "@/features/chat/hooks/useCalendarEventSelection";
import { useComposerPaste } from "@/features/chat/hooks/useComposerPaste";
import { useComposerSeeds } from "@/features/chat/hooks/useComposerSeeds";
import { useComposerSubmit } from "@/features/chat/hooks/useComposerSubmit";
import { useFileAttachments } from "@/features/chat/hooks/useFileAttachments";
import { useSlashCommandDropdownControl } from "@/features/chat/hooks/useSlashCommandDropdownControl";
import { useSlashCommandDropdownState } from "@/features/chat/hooks/useSlashCommandDropdownState";
import { useWorkflowSelection } from "@/features/chat/hooks/useWorkflowSelection";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import {
  useComposerFiles,
  useComposerModeSelection,
  useComposerTextActions,
  useInputText,
  useReplyToMessage,
} from "@/stores/composerStore";
import type { ComposerMode } from "@/types/shared/searchTypes";

import ComposerInput from "./ComposerInput";
import ComposerToolbar from "./ComposerToolbar";
import IntegrationsBanner from "./IntegrationsBanner";
import IntentSuggestions from "./IntentSuggestions";
import SelectedCalendarEventIndicator from "./SelectedCalendarEventIndicator";
import SelectedReplyIndicator from "./SelectedReplyIndicator";
import SelectedToolIndicator from "./SelectedToolIndicator";
import SelectedWorkflowIndicator from "./SelectedWorkflowIndicator";

interface MainSearchbarProps {
  scrollToBottom: () => void;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  fileUploadRef?: React.RefObject<{
    attachFiles: (files: File[]) => Promise<void>;
  } | null>;
  hasMessages: boolean;
  voiceModeActive: () => void;
  /** Hover intent on the voice button — used to prefetch the session token. */
  onVoiceModeHover?: () => void;
}

const Composer: React.FC<MainSearchbarProps> = ({
  scrollToBottom,
  inputRef,
  fileUploadRef,
  hasMessages,
  voiceModeActive,
  onVoiceModeHover,
}) => {
  const searchbarRef = useRef<HTMLDivElement>(null);
  const inputText = useInputText();
  const { setInputText } = useComposerTextActions();
  const {
    selectedMode,
    selectedTool,
    selectedToolCategory,
    setSelectedMode,
    setSelectedTool,
    setSelectedToolCategory,
  } = useComposerModeSelection();
  const { uploadedFiles } = useComposerFiles();
  const { selectedWorkflow, clearSelectedWorkflow } = useWorkflowSelection();
  const { selectedCalendarEvent, clearSelectedCalendarEvent } =
    useCalendarEventSelection();
  const { replyToMessage, clearReplyToMessage } = useReplyToMessage();

  const { handleFormSubmit, handleRemoveSelectedTool, handleKeyDown } =
    useComposerSubmit({ inputRef, scrollToBottom });
  const pathname = usePathname();
  // Conversation pages get the richer suggestions card above the composer;
  // a fresh chat keeps one suggestion inside the composer, under the input.
  const intentPlacement: "inline" | "above" =
    /\/c\/[^/]+/.test(pathname) || hasMessages ? "above" : "inline";
  const handleIntentPick = (text: string) => {
    const base = inputText.trimEnd();
    setInputText(base ? `${base} ${text}` : text);
    requestAnimationFrame(() => inputRef.current?.focus());
  };
  const { attachFiles, removeAttachment } = useFileAttachments();
  useComposerPaste({ inputRef, attachFiles });
  const { integrations, isLoading: integrationsLoading } = useIntegrations();
  const currentMode = useMemo(
    () => Array.from(selectedMode)[0],
    [selectedMode],
  );

  // Picking a reply target hands focus to the composer — focus is the
  // composer's job, it owns the textarea ref.
  useEffect(() => {
    if (replyToMessage) inputRef.current?.focus();
  }, [replyToMessage, inputRef]);

  // Workflow auto-send lives in ChatPage, not here: Composer remounts across
  // the NewChatLayout -> ChatWithMessages switch (hasMessages toggling true),
  // which would reset a once-only guard and fire the workflow twice.

  // Let the parent (drag-and-drop on the chat page) attach files directly.
  useImperativeHandle(fileUploadRef, () => ({ attachFiles }), [attachFiles]);

  const fileInputRef = useRef<HTMLInputElement>(null);

  const openFilePicker = () => {
    fileInputRef.current?.click();
  };

  const handleFileInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    // Reset so picking the same file again re-triggers onChange.
    e.target.value = "";
    if (files.length > 0) attachFiles(files);
  };

  const handleSelectionChange = (mode: ComposerMode) => {
    if (currentMode === mode) setSelectedMode(new Set([null]));
    else setSelectedMode(new Set([mode]));
    // Clear selected tool when mode changes
    setSelectedTool(null);
    setSelectedToolCategory(null);
    // Clear selected workflow when mode changes
    clearSelectedWorkflow();
    // Clear selected calendar event when mode changes
    clearSelectedCalendarEvent();
    // If the user selects upload_file mode, open the file selector immediately
    if (mode === "upload_file")
      setTimeout(() => {
        openFilePicker();
      }, 100);
  };

  const handleSlashCommandSelect = (toolName: string, toolCategory: string) => {
    setSelectedTool(toolName);
    setSelectedToolCategory(toolCategory);
    // Clear the current mode when a tool is selected via slash command
    setSelectedMode(new Set([null]));
    // Clear selected workflow when tool is selected
    clearSelectedWorkflow();
    // Clear selected calendar event when tool is selected
    clearSelectedCalendarEvent();
  };

  const slashCommand = useSlashCommandDropdownState({
    inputRef,
    searchbarText: inputText,
    onSearchbarTextChange: setInputText,
    onSlashCommandSelect: handleSlashCommandSelect,
  });
  const isSlashCommandDropdownOpen = slashCommand.slashCommandState.isActive;
  const { handleToggleSlashCommandDropdown, handleIntegrationClick } =
    useSlashCommandDropdownControl({ inputRef, slashCommand });

  // Out-of-band seeds (staged prompt, `?q=` deep link) land in the box here,
  // where the input actually lives.
  useComposerSeeds(inputRef);

  // The shell is a focus convenience, not a control: the textarea is the one
  // keyboard target. A native listener keeps the shell out of the a11y tree
  // while recovering clicks on the banner arch and the padding.
  useEffect(() => {
    const shell = searchbarRef.current;
    if (!shell) return;

    const focusTextarea = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        !target ||
        target.closest(
          "button, a, input, textarea, select, label, [role='button'], [role='option'], [role='listbox']",
        )
      ) {
        return;
      }
      inputRef.current?.focus();
    };

    shell.addEventListener("click", focusTextarea);
    return () => shell.removeEventListener("click", focusTextarea);
  }, [inputRef]);

  return (
    <div className="searchbar_container relative flex w-full flex-col justify-center pb-1">
      {intentPlacement === "above" ? (
        <IntentSuggestions
          inputText={inputText}
          onPick={handleIntentPick}
          placement="above"
          visible={!isSlashCommandDropdownOpen}
        />
      ) : null}
      <div
        ref={searchbarRef}
        className="searchbar relative transition-[height] z-2 rounded-3xl bg-zinc-800 px-1 pt-1 pb-2"
      >
        {/* Child of this stacking context; see IntegrationsBanner's file header. */}
        <IntegrationsBanner
          integrations={integrations}
          isLoading={integrationsLoading}
          hasMessages={hasMessages}
          onToggleSlashCommand={handleToggleSlashCommandDropdown}
        />
        {/* relative z-10 ensures indicators always paint above the absolute banner */}
        <div className="relative z-10">
          <FilePreview files={uploadedFiles} onRemove={removeAttachment} />
          <SelectedToolIndicator
            toolName={selectedTool}
            toolCategory={selectedToolCategory}
            onRemove={handleRemoveSelectedTool}
            isSlashCommandDropdownOpen={isSlashCommandDropdownOpen}
          />
          <SelectedWorkflowIndicator
            workflow={selectedWorkflow}
            onRemove={clearSelectedWorkflow}
          />
          <SelectedCalendarEventIndicator
            event={selectedCalendarEvent}
            onRemove={clearSelectedCalendarEvent}
          />
          <SelectedReplyIndicator
            replyToMessage={replyToMessage}
            onRemove={clearReplyToMessage}
            isSlashCommandDropdownOpen={isSlashCommandDropdownOpen}
            onNavigate={(messageId) => {
              const messageElement = document.getElementById(messageId);
              if (messageElement) {
                messageElement.scrollIntoView({
                  behavior: "smooth",
                  block: "center",
                });
                messageElement.style.transition = "scale 0.3s ease";
                messageElement.style.scale = "1.02";
                setTimeout(() => {
                  messageElement.style.scale = "1";
                }, 300);
              }
            }}
          />
        </div>
        <ComposerInput
          searchbarText={inputText}
          onSearchbarTextChange={setInputText}
          handleFormSubmit={handleFormSubmit}
          handleKeyDown={handleKeyDown}
          inputRef={inputRef}
          hasMessages={hasMessages}
          slashCommand={slashCommand}
          onIntegrationClick={handleIntegrationClick}
        />
        {intentPlacement === "inline" ? (
          <IntentSuggestions
            inputText={inputText}
            onPick={handleIntentPick}
            placement="inline"
            visible={!isSlashCommandDropdownOpen}
          />
        ) : null}
        <ComposerToolbar
          selectedMode={selectedMode}
          openFilePicker={openFilePicker}
          handleFormSubmit={handleFormSubmit}
          searchbarText={inputText}
          handleSelectionChange={handleSelectionChange}
          selectedTool={selectedTool}
          onToggleSlashCommandDropdown={handleToggleSlashCommandDropdown}
          isSlashCommandDropdownOpen={isSlashCommandDropdownOpen}
          voiceModeActive={voiceModeActive}
          onVoiceModeHover={onVoiceModeHover}
        />
      </div>
      <input
        type="file"
        ref={fileInputRef}
        className="hidden"
        onChange={handleFileInputChange}
        accept={ALLOWED_FILE_TYPES.join(",")}
        multiple
      />
    </div>
  );
};

export default Composer;
