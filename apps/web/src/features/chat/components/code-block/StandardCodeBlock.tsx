import { Copy01Icon, Tick02Icon } from "@icons";
import type React from "react";
import { useEffect } from "react";
import type { SyntaxHighlighterProps } from "react-syntax-highlighter";
import PrismAsyncLight from "react-syntax-highlighter/dist/esm/prism-async-light";
import vs from "react-syntax-highlighter/dist/esm/styles/prism/vs";
import vscDarkPlus from "react-syntax-highlighter/dist/esm/styles/prism/vsc-dark-plus";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useTheme } from "@/lib/theme/theme";

import DownloadButton from "./DownloadButton";
import { ensureDeviconStylesheet, getLanguageIcon } from "./languageIcons";
import { forLightCode } from "./lightCodeTheme";

const LIGHT_CODE_THEME = forLightCode(vs);

/** The toolbar above the code is a card, and the code continues it. */
const LIGHT_CODE_STYLE: SyntaxHighlighterProps["customStyle"] = {
  background: "var(--color-inset)",
  border: "none",
};

interface StandardCodeBlockProps {
  className?: string;
  children: React.ReactNode;
  copied: boolean;
  onCopy: () => void;
  hideToolbar?: boolean;
}

const StandardCodeBlock: React.FC<StandardCodeBlockProps> = ({
  className,
  children,
  copied,
  onCopy,
  hideToolbar,
}) => {
  const theme = useTheme();
  const codeTheme = theme === "light" ? LIGHT_CODE_THEME : vscDarkPlus;
  const match = /language-(\w+)/.exec(className || "");
  const language = match ? match[1] : undefined;
  const iconClass = getLanguageIcon(language);
  useEffect(ensureDeviconStylesheet, []);

  return (
    <div className="relative my-2 flex flex-col gap-0 rounded-xl">
      {!hideToolbar && (
        <div className="sticky! top-0 mb-[-0.5em] flex items-center justify-between rounded-t-xl! rounded-b-none! bg-inset px-4 py-1 text-ink-strong">
          <span className="monospace flex items-center gap-2 font-mono text-xs">
            <div className="text-base">
              {iconClass && <i className={`${iconClass} colored`} />}
            </div>
            {language || ""}
          </span>
          <div className="flex items-center gap-1">
            <DownloadButton
              content={String(children)}
              language={match ? match[1] : undefined}
            />
            <GaiaButton
              aria-label="Copy code"
              className="text-xs"
              tone="muted"
              hoverTone="body"
              size="sm"
              isIconOnly
              variant="ghost"
              onPress={onCopy}
            >
              {copied ? (
                <Tick02Icon width={18} height={18} />
              ) : (
                <Copy01Icon width={18} height={18} />
              )}
            </GaiaButton>
          </div>
        </div>
      )}
      <PrismAsyncLight
        showLineNumbers
        className={`overflow-x-auto ${hideToolbar ? "rounded-xl" : "rounded-b-xl"}`}
        language={match ? match[1] : undefined}
        style={codeTheme}
        customStyle={theme === "light" ? LIGHT_CODE_STYLE : undefined}
      >
        {String(children).replace(/\n$/, "")}
      </PrismAsyncLight>
    </div>
  );
};

export default StandardCodeBlock;
