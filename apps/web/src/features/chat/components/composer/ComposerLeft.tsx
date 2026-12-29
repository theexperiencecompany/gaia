import { Dropdown, Kbd, Label, Menu, Tooltip } from "@heroui/react";
import { AttachmentIcon, PlusSignIcon, Tick02Icon, ToolsIcon } from "@icons";
import React from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ATTACHMENT_LIMITS_HINT } from "@/features/chat/constants/files";
import { track } from "@/lib/analytics";
import { cn } from "@/lib/utils";
import type { ComposerMode } from "@/types/shared/searchTypes";

interface SearchbarLeftDropdownProps {
  selectedMode: Set<ComposerMode>;
  openFilePicker: () => void;
  handleSelectionChange: (mode: ComposerMode) => void;
  onOpenSlashCommandDropdown?: () => void;
  isSlashCommandDropdownOpen?: boolean;
}

interface DropdownItemConfig {
  id: NonNullable<ComposerMode>;
  label: string;
  icon: React.ReactNode;
  action?: () => void;
  isMode: boolean;
  loadingText?: string;
  description?: string;
}

const ComposerLeft = React.memo(function ComposerLeft({
  selectedMode,
  openFilePicker,
  handleSelectionChange,
  onOpenSlashCommandDropdown,
  isSlashCommandDropdownOpen = false,
}: Readonly<SearchbarLeftDropdownProps>) {
  // Locked only during the initial response (send → main_response_complete),
  // matching the send button — unlocks once the agent acknowledges the task.
  const currentMode = React.useMemo(
    () => Array.from(selectedMode)[0],
    [selectedMode],
  );

  const dropdownItems: DropdownItemConfig[] = [
    {
      id: "upload_file",
      label: "Attach Files",
      icon: <AttachmentIcon className="min-h-5 min-w-5 text-accent" />,
      action: openFilePicker,
      isMode: false,
      description: ATTACHMENT_LIMITS_HINT,
    },
  ];

  return (
    <div className="flex items-center gap-2">
      {/* Add Context Dropdown */}
      <Dropdown>
        <GaiaButton
          isIconOnly
          aria-label="Add context"
          variant="default-soft"
          tone="muted"
          className="group relative size-9 min-w-9 overflow-visible"
        >
          <PlusSignIcon className="size-5" />
          <span
            className={`absolute -top-0 -right-0 h-2 w-2 rounded-full bg-accent transition ${currentMode ? "opacity-100" : "opacity-0"}`}
            aria-hidden="true"
          />
        </GaiaButton>
        <Dropdown.Popover placement="top end" className="w-fit">
          <Menu aria-label="Add context">
            {dropdownItems.map((item) => (
              <Menu.Item
                key={item.id}
                id={item.id}
                textValue={item.label}
                onAction={() => {
                  track("chat:composer_plus_menu_clicked", {
                    item_id: item.id,
                    is_mode: item.isMode,
                  });
                  if (item.isMode)
                    handleSelectionChange(item.id as ComposerMode);
                  else if (item.action) item.action();
                }}
                className="cursor-pointer"
              >
                <div
                  className={cn(
                    "flex w-full items-center justify-between gap-3",
                    currentMode === item.id && "text-accent",
                  )}
                  title={item.description}
                >
                  <div className="flex flex-row items-center gap-2">
                    {item.icon}
                    <Label>{item.label}</Label>
                  </div>
                  {currentMode === item.id && (
                    <Tick02Icon className="min-h-5 min-w-5 text-accent" />
                  )}
                </div>
              </Menu.Item>
            ))}
          </Menu>
        </Dropdown.Popover>
      </Dropdown>

      {/* Tools Button */}
      {onOpenSlashCommandDropdown && (
        <Tooltip>
          <GaiaButton
            isIconOnly
            aria-label="Browse all tools"
            variant="default-soft"
            tone="muted"
            className="relative size-9 min-w-9 overflow-visible"
            aria-pressed={isSlashCommandDropdownOpen}
            onPress={() => {
              track("chat:tools_button_clicked", {
                is_open: isSlashCommandDropdownOpen,
              });
              onOpenSlashCommandDropdown?.();
            }}
          >
            <ToolsIcon width={20} height={20} />
            {isSlashCommandDropdownOpen && (
              <span
                className="absolute top-0 right-0 h-2 w-2 rounded-full bg-accent transition"
                aria-hidden="true"
              />
            )}
          </GaiaButton>
          <Tooltip.Content placement="right" showArrow>
            <div className="flex items-center gap-2">
              Browse all tools
              <Kbd>Press /</Kbd>
            </div>
          </Tooltip.Content>
        </Tooltip>
      )}
    </div>
  );
});

export default ComposerLeft;
