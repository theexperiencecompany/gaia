import { Kbd, TextArea, Tooltip } from "@heroui/react";
import { ArrowUp02Icon, AttachmentIcon, PlusSignIcon, ToolsIcon } from "@icons";
import type React from "react";
import { useRef, useState } from "react";
import {
  inputVariants,
  overlayVariants,
} from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronRight } from "@/components/shared/icons";
import { Button as ShadcnButton } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import { cn } from "@/lib/utils";
import { dummyIntegrations } from "./constants";
import DummySlashCommandDropdown from "./DummySlashCommandDropdown";

const DummyComposer: React.FC<{
  hideIntegrationBanner?: boolean;
  fullWidth?: boolean;
  onSend?: (message: string) => void;
  className?: string;
}> = ({
  hideIntegrationBanner = false,
  fullWidth = false,
  onSend,
  className,
}) => {
  const [message, setMessage] = useState("");
  const [isSlashDropdownOpen, setIsSlashDropdownOpen] = useState(false);

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const composerRef = useRef<HTMLDivElement>(null);

  const handleInputChange = (value: string) => {
    setMessage(value);
    if (value.startsWith("/")) {
      setIsSlashDropdownOpen(true);
    } else if (isSlashDropdownOpen && !value.startsWith("/")) {
      setIsSlashDropdownOpen(false);
    }
  };

  const handleSlashButtonClick = () => {
    setIsSlashDropdownOpen((prev) => !prev);
  };

  const handleIntegrationsClick = () => {
    setIsSlashDropdownOpen((prev) => !prev);
  };

  const handleSend = () => {
    if (message.trim()) {
      onSend?.(message);
      setMessage("");
    }
  };

  const handleKeyPress = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey) {
      // Don't commit while an IME composition is in flight — Enter confirms
      // the CJK candidate there, it doesn't send the message.
      if (e.nativeEvent.isComposing) return;
      e.preventDefault();
      handleSend();
    }
  };

  return (
    <div
      className={cn(
        "mx-auto flex w-full max-w-7xl flex-col items-center",
        className,
      )}
    >
      {/* Composer */}
      <div className="searchbar_container relative w-full pb-1">
        {/* Slash dropdown — absolute, overlays upward into messages area */}
        <div className="searchbar absolute bottom-full z-200 -mb-3 w-full max-w-lg">
          <DummySlashCommandDropdown
            isVisible={isSlashDropdownOpen}
            onClose={() => setIsSlashDropdownOpen(false)}
            openedViaButton={true}
          />
        </div>
        {/* Integration Banner - uses searchbar class to match composer width */}
        {!hideIntegrationBanner && (
          <GaiaButton
            variant="default-soft"
            shape="pill"
            tone="subtle"
            hoverTone="muted"
            className="searchbar absolute -top-4 z-0 flex h-fit bg-zinc-800/40 text-xs hover:bg-zinc-800/70"
            onPress={handleIntegrationsClick}
            aria-label="Connect your tools to GAIA"
          >
            <div className="flex w-full items-center justify-between pt-2 pb-8">
              <span className="text-xs">Connect your tools to GAIA</span>
              <div className="flex items-center gap-1">
                {dummyIntegrations.slice(0, 7).map((integration) => (
                  <div
                    key={integration.id}
                    className="opacity-60 transition duration-200 hover:scale-150 hover:rotate-6 hover:opacity-120"
                    title={integration.name}
                  >
                    {getToolCategoryIcon(integration.id, {
                      size: 14,
                      width: 14,
                      height: 14,
                      showBackground: false,
                      className: "h-[14px] w-[14px] object-contain",
                    })}
                  </div>
                ))}
                <ChevronRight width={18} height={18} className="ml-3" />
              </div>
            </div>
          </GaiaButton>
        )}

        {/* Main Composer */}
        <div
          ref={composerRef}
          className={`relative z-2 rounded-3xl bg-zinc-800 px-1 pt-1 pb-2 ${fullWidth ? "w-full" : "searchbar"}`}
        >
          {/* Textarea Input */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleSend();
            }}
            aria-label="Demo chat input - not a real form submission"
            data-demo="true"
          >
            <div className="flex min-h-12 items-center gap-2 px-3 py-2">
              <TextArea
                ref={textareaRef}
                autoFocus
                rows={1}
                className={inputVariants({
                  variant: "bare",
                  className:
                    "field-sizing-content max-h-[17rem] w-full resize-none text-base font-light outline-none focus:ring-0",
                })}
                placeholder="What can I do for you today?"
                value={message}
                onChange={(e) => handleInputChange(e.target.value)}
                onKeyDown={handleKeyPress}
              />
              <div className="flex items-center gap-1 text-xs text-nowrap text-zinc-400">
                <Kbd className="bg-zinc-700">/</Kbd>
                for tools
              </div>
            </div>
          </form>

          {/* Toolbar */}
          <div className="flex items-center justify-between px-2 pt-1">
            <div className="flex items-center justify-start gap-2">
              {/* Add Context Dropdown */}
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <ShadcnButton
                    size="icon"
                    className="group relative h-9 w-9 rounded-full border-none bg-zinc-700 p-0 hover:bg-zinc-600/90"
                    aria-label="Add context or attach files"
                  >
                    <PlusSignIcon className="min-h-[23px] min-w-[23px] text-zinc-400!" />
                    <span
                      className="absolute -top-0 -right-0 h-2 w-2 rounded-full bg-accent opacity-0 transition"
                      aria-hidden="true"
                    />
                  </ShadcnButton>
                </DropdownMenuTrigger>
                <DropdownMenuContent
                  align="end"
                  side="top"
                  className="w-fit gap-2 rounded-xl border-none bg-zinc-900 p-1 text-white outline-2! outline-zinc-800!"
                >
                  <DropdownMenuItem className="cursor-pointer rounded-lg px-3 py-2 focus:bg-zinc-800 focus:text-white">
                    <Tooltip>
                      <Tooltip.Trigger className="w-full">
                        <div className="flex w-full items-center justify-between gap-3">
                          <div className="flex flex-col">
                            <div className="flex flex-row items-center gap-2">
                              <AttachmentIcon className="min-h-[20px] min-w-[20px] text-accent" />
                              <span>Attach Files</span>
                            </div>
                          </div>
                        </div>
                      </Tooltip.Trigger>
                      <Tooltip.Content
                        className={overlayVariants({ surface: "foreground" })}
                      >
                        <div className="max-w-[270px]">
                          Upload and analyze documents, images or other files
                        </div>
                      </Tooltip.Content>
                    </Tooltip>
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>

              {/* Tools Button */}
              <Tooltip>
                <Tooltip.Trigger aria-label="Browse all tools">
                  <ShadcnButton
                    size="icon"
                    className={`group w- relative h-9 rounded-full border-none bg-zinc-700 p-0 text-zinc-400 hover:bg-zinc-600/90 ${isSlashDropdownOpen && "border-accent/50 bg-accent/20 text-accent"}`}
                    onClick={handleSlashButtonClick}
                    aria-label="Browse all tools"
                  >
                    <ToolsIcon
                      className="min-h-[23px] min-w-[23px]"
                      width={30}
                      height={30}
                    />
                    {isSlashDropdownOpen && (
                      <span
                        className="absolute top-0 right-0 h-2 w-2 rounded-full bg-accent transition"
                        aria-hidden="true"
                      />
                    )}
                  </ShadcnButton>
                </Tooltip.Trigger>
                <Tooltip.Content
                  className={overlayVariants({ surface: "accent" })}
                  placement="right"
                  showArrow
                >
                  <Tooltip.Arrow />
                  Browse all tools
                </Tooltip.Content>
              </Tooltip>
            </div>

            {/* Send Button */}
            <ShadcnButton
              type="submit"
              onClick={handleSend}
              disabled={!message.trim()}
              className="h-9 w-9 rounded-full bg-accent p-0 text-xl hover:bg-accent/90 disabled:opacity-50"
              aria-label="Send message"
            >
              <ArrowUp02Icon
                width={40}
                height={40}
                className="min-h-5 min-w-5"
              />
            </ShadcnButton>
          </div>
        </div>
      </div>
    </div>
  );
};

export default DummyComposer;
