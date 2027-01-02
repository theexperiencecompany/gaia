import { TextArea } from "@heroui/react";
import type React from "react";
import { memo, useCallback, useEffect } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { useAutosizeTextarea } from "@/features/chat/hooks/useAutosizeTextarea";
import type { SlashCommandDropdownController } from "@/features/chat/hooks/useSlashCommandDropdownState";
import { clientLazy } from "@/lib/clientLazy";
import { useInputText } from "@/stores/composerStore";

const SlashCommandDropdown = clientLazy(() => import("./SlashCommandDropdown"));

interface SearchbarInputProps {
  onSearchbarTextChange: (text: string) => void;
  handleFormSubmit: (e?: React.FormEvent<HTMLFormElement>) => void;
  handleKeyDown: React.KeyboardEventHandler<HTMLInputElement>;
  hasMessages: boolean;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  slashCommand: SlashCommandDropdownController;
  onIntegrationClick?: (integrationId: string) => void;
}

const ComposerInput: React.FC<SearchbarInputProps> = memo(
  function ComposerInput({
    onSearchbarTextChange,
    handleFormSubmit,
    handleKeyDown,
    inputRef,
    hasMessages,
    slashCommand,
    onIntegrationClick,
  }) {
    const searchbarText = useInputText();
    const {
      slashCommandState,
      closeDropdown,
      updateSlashCommandDetection,
      handleSlashCommandSelect,
      handleSlashCommandKeyDown,
      navigateUp,
      navigateDown,
      selectCategory,
    } = slashCommand;

    useAutosizeTextarea(inputRef, searchbarText);

    // Focus on the next paint instead of JSX autoFocus so mount doesn't trigger
    // a synchronous style + layout flush inside React's commit phase. Again with
    // hasMessages: a new chat opened from another keeps this same box.
    useEffect(() => {
      if (typeof window === "undefined") return;
      const frame = requestAnimationFrame(() => {
        inputRef.current?.focus({ preventScroll: true });
      });
      return () => cancelAnimationFrame(frame);
    }, [inputRef, hasMessages]);

    const handleTextChange = useCallback(
      (e: React.ChangeEvent<HTMLTextAreaElement>) => {
        const text = e.target.value;
        onSearchbarTextChange(text);

        // Skip slash detection completely when there is no `/` and the dropdown is closed.
        if (!slashCommandState.isActive && !text.includes("/")) return;

        if (inputRef.current) {
          const cursorPosition = inputRef.current.selectionStart || 0;
          updateSlashCommandDetection(text, cursorPosition);
        }
      },
      [
        onSearchbarTextChange,
        updateSlashCommandDetection,
        inputRef,
        slashCommandState.isActive,
      ],
    );

    const handleKeyDownWithSlashCommands: React.KeyboardEventHandler<HTMLTextAreaElement> =
      useCallback(
        (e) => {
          // First, handle slash command navigation
          const wasHandledBySlashCommand = handleSlashCommandKeyDown(e);

          // If not handled by slash command, pass to original handler
          if (!wasHandledBySlashCommand) {
            handleKeyDown(
              e as unknown as React.KeyboardEvent<HTMLInputElement>,
            );
          }
        },
        [handleSlashCommandKeyDown, handleKeyDown],
      );

    // Update cursor position tracking only when a slash command is active or possible.
    const handleCursorPositionChange = useCallback(() => {
      if (!slashCommandState.isActive && !searchbarText.includes("/")) return;
      requestAnimationFrame(() => {
        if (inputRef.current) {
          const cursorPosition = inputRef.current.selectionStart || 0;
          updateSlashCommandDetection(searchbarText, cursorPosition);
        }
      });
    }, [
      searchbarText,
      slashCommandState.isActive,
      updateSlashCommandDetection,
      inputRef,
    ]);

    return (
      <>
        {/* v2's 48px field: one line centres, more lines grow inside an 8px inset */}
        <form
          className="flex min-h-12 items-center"
          onSubmit={handleFormSubmit}
        >
          <TextArea
            ref={inputRef}
            className={inputVariants({
              variant: "composer",
              placeholder: "muted",
              className:
                "max-h-82 w-full resize-none text-base leading-6 font-light",
            })}
            rows={1}
            placeholder="What can I do for you today? (Type '/' for tools)"
            value={searchbarText}
            onKeyDown={handleKeyDownWithSlashCommands}
            onChange={handleTextChange}
            onSelect={handleCursorPositionChange}
            onClick={handleCursorPositionChange}
          />
        </form>

        {slashCommandState.isActive && (
          <SlashCommandDropdown
            matches={slashCommandState.matches}
            selectedIndex={slashCommandState.selectedIndex}
            onSelect={handleSlashCommandSelect}
            onClose={closeDropdown}
            position={slashCommandState.dropdownPosition}
            isVisible={slashCommandState.isActive}
            openedViaButton={slashCommandState.openedViaButton}
            selectedCategory={slashCommandState.selectedCategory}
            categories={slashCommandState.categories}
            onCategoryChange={selectCategory}
            onNavigateUp={navigateUp}
            onNavigateDown={navigateDown}
            onIntegrationClick={onIntegrationClick}
          />
        )}
      </>
    );
  },
);

export default ComposerInput;
