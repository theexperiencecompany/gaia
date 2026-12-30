import type React from "react";
import { memo } from "react";

import type { ComposerMode } from "@/types/shared/searchTypes";

import ComposerLeft from "./ComposerLeft";
import SearchbarRightSendBtn from "./ComposerRight";

interface SearchbarToolbarProps {
  selectedMode: Set<ComposerMode>;
  openFilePicker: () => void;
  handleFormSubmit: (e?: React.FormEvent<HTMLFormElement>) => void;
  handleSelectionChange: (mode: ComposerMode) => void;
  selectedTool?: string | null;
  onToggleSlashCommandDropdown?: () => void;
  isSlashCommandDropdownOpen?: boolean;
  voiceModeActive: () => void;
  onVoiceModeHover?: () => void;
}

const ComposerToolbar: React.FC<SearchbarToolbarProps> = memo(
  function ComposerToolbar({
    selectedMode,
    openFilePicker,
    handleFormSubmit,
    handleSelectionChange,
    selectedTool,
    onToggleSlashCommandDropdown,
    isSlashCommandDropdownOpen,
    voiceModeActive,
    onVoiceModeHover,
  }) {
    return (
      <div className="flex items-center justify-between px-2 pt-1">
        <div className="flex items-center justify-start gap-2">
          <ComposerLeft
            selectedMode={selectedMode}
            openFilePicker={openFilePicker}
            handleSelectionChange={handleSelectionChange}
            onOpenSlashCommandDropdown={onToggleSlashCommandDropdown}
            isSlashCommandDropdownOpen={isSlashCommandDropdownOpen}
          />
        </div>
        <div className="flex items-center gap-2">
          <SearchbarRightSendBtn
            handleFormSubmit={handleFormSubmit}
            selectedTool={selectedTool}
            setvoiceModeActive={voiceModeActive}
            onVoiceModeHover={onVoiceModeHover}
          />
        </div>
      </div>
    );
  },
);

export default ComposerToolbar;
