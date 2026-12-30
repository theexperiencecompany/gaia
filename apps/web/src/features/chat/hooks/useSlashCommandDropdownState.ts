"use client";

import type React from "react";
import { useCallback, useEffect, useState } from "react";

import {
  type SlashCommandMatch,
  useSlashCommands,
} from "@/features/chat/hooks/useSlashCommands";

export interface SlashCommandDropdownPosition {
  top?: number;
  bottom?: number;
  left: number;
  width: number;
}

interface SlashCommandDropdownState {
  isActive: boolean;
  matches: SlashCommandMatch[];
  selectedIndex: number;
  commandStart: number;
  commandEnd: number;
  dropdownPosition: SlashCommandDropdownPosition;
  openedViaButton: boolean; // Track if dropdown was opened via button
  selectedCategory: string;
  categories: string[];
  selectedCategoryIndex: number;
}

const INITIAL_SLASH_COMMAND_STATE: SlashCommandDropdownState = {
  isActive: false,
  matches: [],
  selectedIndex: 0,
  commandStart: -1,
  commandEnd: -1,
  dropdownPosition: { left: 0, width: 0 },
  openedViaButton: false,
  selectedCategory: "all",
  categories: [],
  selectedCategoryIndex: 0,
};

/** Matches of one category, or all of them for the "all" tab. */
function filterMatchesByCategory(
  category: string,
  matches: SlashCommandMatch[],
): SlashCommandMatch[] {
  if (category === "all") return matches;
  return matches.filter((match) => match.tool.category === category);
}

/**
 * Compute the dropdown geometry above the composer, matching its width.
 */
function getDropdownPosition(
  textarea: HTMLTextAreaElement | null,
): SlashCommandDropdownPosition | null {
  if (!textarea) return null;

  // Get composer container for proper width
  const composerContainer = textarea.closest(".searchbar");
  const rect =
    composerContainer?.getBoundingClientRect() ||
    textarea.getBoundingClientRect();

  return {
    bottom: rect.top, // Position dropdown bottom at composer top
    left: rect.left,
    width: rect.width, // Match the composer width
  };
}

/**
 * Every tool category (integrations plus non-integration ones like Skills,
 * Notifications, etc.) becomes a top-level tab.
 */
export function buildCategories(matches: SlashCommandMatch[]): string[] {
  const uniqueCategories = Array.from(
    new Set(matches.map((match) => match.tool.category)),
  );
  return ["all", ...uniqueCategories.toSorted((a, b) => a.localeCompare(b))];
}

/**
 * Move `selectedIndex` by `delta` within unlocked-row space, clamped to
 * [0, unlockedCount - 1]. All keyboard/pointer navigation must share this
 * single index space — the rendered rows compare their UNLOCKED-list position
 * against selectedIndex, so any full-list arithmetic highlights the wrong row
 * whenever locked items precede an unlocked one.
 */
function clampSelection(
  delta: 1 | -1,
  currentIndex: number,
  unlockedCount: number,
): number {
  if (unlockedCount <= 0) return currentIndex;
  return Math.min(Math.max(currentIndex + delta, 0), unlockedCount - 1);
}

/**
 * Everything the shared key map needs. `navigateUp`/`navigateDown` are optional
 * because the dropdown also renders standalone (landing-page demo) with no
 * external selection state to move.
 */
export interface SlashCommandKeyContext {
  matches: SlashCommandMatch[];
  selectedCategory: string;
  categories: string[];
  selectedIndex: number;
  navigateUp?: () => void;
  navigateDown?: () => void;
  selectCategory: (category: string) => void;
  onSelect: (match: SlashCommandMatch) => void;
  onClose: () => void;
}

/**
 * The single key map for the slash-command dropdown, shared by the composer
 * textarea and the dropdown itself so their switches can't drift out of sync
 * (previously two copies indexed different lists, so Enter could insert the
 * wrong tool). Returns true when the key was consumed.
 */
export function handleSlashCommandKey(
  e: React.KeyboardEvent,
  ctx: SlashCommandKeyContext,
): boolean {
  switch (e.key) {
    case "ArrowUp":
      e.preventDefault();
      ctx.navigateUp?.();
      return true;

    case "ArrowDown":
      e.preventDefault();
      ctx.navigateDown?.();
      return true;

    case "ArrowLeft":
    case "ArrowRight": {
      e.preventDefault();
      const step = e.key === "ArrowLeft" ? -1 : 1;
      const currentIndex = ctx.categories.indexOf(ctx.selectedCategory);
      const nextIndex = Math.min(
        Math.max(currentIndex + step, 0),
        ctx.categories.length - 1,
      );
      const nextCategory = ctx.categories[nextIndex];
      if (nextCategory) ctx.selectCategory(nextCategory);
      return true;
    }

    case "Enter":
    case "Tab": {
      e.preventDefault();
      // selectedIndex indexes the unlocked-row list (see clampSelection), matching
      // the rendered highlight; locked rows are absent from it by construction,
      // which is what keeps a locked tool unactivatable.
      const unlockedMatches = filterMatchesByCategory(
        ctx.selectedCategory,
        ctx.matches,
      ).filter((match) => !match.tool.locked);
      const selectedMatch = unlockedMatches[ctx.selectedIndex];
      if (selectedMatch) ctx.onSelect(selectedMatch);
      return true;
    }

    case "Escape":
      e.preventDefault();
      ctx.onClose();
      return true;

    default:
      return false;
  }
}

interface UseSlashCommandDropdownStateParams {
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  searchbarText: string;
  onSearchbarTextChange: (text: string) => void;
  onSlashCommandSelect?: (toolName: string, toolCategory: string) => void;
}

/**
 * The slash-command dropdown state machine for the composer input: detection
 * while typing, selection, category tabs, keyboard navigation, click-outside,
 * and programmatic open/close.
 *
 * NB: keyboard navigation, pointer navigation and Enter/Tab activation all
 * address rows in the same unlocked-only index space (see clampSelection).
 */
export function useSlashCommandDropdownState({
  inputRef,
  searchbarText,
  onSearchbarTextChange,
  onSlashCommandSelect,
}: UseSlashCommandDropdownStateParams) {
  const { detectSlashCommand, getSlashCommandSuggestions } = useSlashCommands();
  const [slashCommandState, setSlashCommandState] = useState(
    INITIAL_SLASH_COMMAND_STATE,
  );

  const closeDropdown = useCallback(() => {
    setSlashCommandState((prev) => ({
      ...prev,
      isActive: false,
      openedViaButton: false,
    }));
  }, []);

  // Open the dropdown programmatically — used by the toolbar button, banner
  // and '/' hotkey.
  const openOrToggleDropdown = useCallback(() => {
    if (slashCommandState.isActive) {
      // Close the dropdown
      closeDropdown();
      return;
    }

    // Open the dropdown - use getSlashCommandSuggestions with empty query
    // to get all tools with enhancement info (including lock status)
    const allMatches = getSlashCommandSuggestions("");

    // Calculate dropdown position - use same logic as normal slash command detection
    const position = getDropdownPosition(inputRef.current);
    if (!position) return;

    setSlashCommandState({
      isActive: true,
      matches: allMatches,
      selectedIndex: 0,
      commandStart: 0,
      commandEnd: 0,
      dropdownPosition: position,
      openedViaButton: true, // Mark as opened via button
      selectedCategory: "all",
      categories: buildCategories(allMatches),
      selectedCategoryIndex: 0,
    });
  }, [
    closeDropdown,
    getSlashCommandSuggestions,
    inputRef,
    slashCommandState.isActive,
  ]);

  const updateSlashCommandDetection = useCallback(
    (text: string, cursorPosition: number) => {
      const detection = detectSlashCommand(text, cursorPosition);

      if (detection.isSlashCommand && detection.matches.length > 0) {
        // Calculate dropdown position - position above the composer and match its width
        const position = getDropdownPosition(inputRef.current);
        if (!position) return;

        setSlashCommandState({
          isActive: true,
          matches: detection.matches,
          selectedIndex: 0,
          commandStart: detection.commandStart,
          commandEnd: detection.commandEnd,
          dropdownPosition: position,
          openedViaButton: false, // This is a normal slash command detection
          selectedCategory: "all",
          categories: buildCategories(detection.matches),
          selectedCategoryIndex: 0,
        });
      } else {
        // Only close if it wasn't opened via button, or if no matches when opened via button
        setSlashCommandState((prev) => {
          if (prev.openedViaButton) return prev;
          if (!prev.isActive && prev.matches.length === 0) return prev;
          return {
            ...prev,
            isActive: false,
            matches: [],
          };
        });
      }
    },
    [detectSlashCommand, inputRef],
  );

  const handleSlashCommandSelect = useCallback(
    (match: SlashCommandMatch) => {
      const currentText = inputRef.current?.value ?? searchbarText;
      // Remove the slash command portion while keeping other text
      const textBeforeCommand = currentText.substring(
        0,
        slashCommandState.commandStart,
      );
      const textAfterCommand = currentText.substring(
        slashCommandState.commandEnd,
      );
      const newText = textBeforeCommand + textAfterCommand;

      onSearchbarTextChange(newText);
      closeDropdown();

      // Notify parent component about tool selection
      if (onSlashCommandSelect) {
        onSlashCommandSelect(match.tool.name, match.tool.category);
      }

      // Focus back to input and position cursor where the slash command was
      requestAnimationFrame(() => {
        if (inputRef.current) {
          const newCursorPos = slashCommandState.commandStart;
          inputRef.current.setSelectionRange(newCursorPos, newCursorPos);
          inputRef.current.focus();
        }
      });
    },
    [
      searchbarText,
      slashCommandState,
      onSearchbarTextChange,
      onSlashCommandSelect,
      inputRef,
      closeDropdown,
    ],
  );

  // Switch to a category tab and reset the item selection (category tab
  // clicks; the ArrowLeft/ArrowRight keys keep their own bounded variants).
  const selectCategory = useCallback((category: string) => {
    setSlashCommandState((prev) => ({
      ...prev,
      selectedCategory: category,
      selectedCategoryIndex: Math.max(0, prev.categories.indexOf(category)),
      selectedIndex: 0, // Reset to first item when switching categories
    }));
  }, []);

  // Keyboard + pointer navigation share one unlocked-index space (see
  // clampSelection). The old keyboard path scanned the full match list and
  // highlighted the wrong row whenever locked items preceded an unlocked one.
  const navigateUp = useCallback(() => {
    setSlashCommandState((prev) => {
      const filteredMatches = filterMatchesByCategory(
        prev.selectedCategory,
        prev.matches,
      );
      const unlockedCount = filteredMatches.filter(
        (match) => !match.tool.locked,
      ).length;

      return {
        ...prev,
        selectedIndex: clampSelection(-1, prev.selectedIndex, unlockedCount),
      };
    });
  }, []);

  const navigateDown = useCallback(() => {
    setSlashCommandState((prev) => {
      const filteredMatches = filterMatchesByCategory(
        prev.selectedCategory,
        prev.matches,
      );
      const unlockedCount = filteredMatches.filter(
        (match) => !match.tool.locked,
      ).length;

      return {
        ...prev,
        selectedIndex: clampSelection(1, prev.selectedIndex, unlockedCount),
      };
    });
  }, []);

  const handleSlashCommandKeyDown = useCallback(
    (e: React.KeyboardEvent) =>
      slashCommandState.isActive &&
      handleSlashCommandKey(e, {
        matches: slashCommandState.matches,
        selectedCategory: slashCommandState.selectedCategory,
        categories: slashCommandState.categories,
        selectedIndex: slashCommandState.selectedIndex,
        navigateUp,
        navigateDown,
        selectCategory,
        onSelect: handleSlashCommandSelect,
        onClose: closeDropdown,
      }),
    [
      slashCommandState,
      navigateUp,
      navigateDown,
      selectCategory,
      handleSlashCommandSelect,
      closeDropdown,
    ],
  );

  // Close dropdown when clicking outside
  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      const target = event.target as Element;

      // Don't close if clicking inside the dropdown or the input
      if (
        target.closest(".slash-command-dropdown") ||
        target.closest(".searchbar") ||
        inputRef.current?.contains(target)
      ) {
        return;
      }

      closeDropdown();
    };

    if (slashCommandState.isActive) {
      document.addEventListener("click", handleClickOutside);
      return () => document.removeEventListener("click", handleClickOutside);
    }
    return undefined;
  }, [slashCommandState.isActive, inputRef, closeDropdown]);

  return {
    slashCommandState,
    openOrToggleDropdown,
    closeDropdown,
    updateSlashCommandDetection,
    handleSlashCommandSelect,
    handleSlashCommandKeyDown,
    navigateUp,
    navigateDown,
    selectCategory,
  };
}

export type SlashCommandDropdownController = ReturnType<
  typeof useSlashCommandDropdownState
>;
