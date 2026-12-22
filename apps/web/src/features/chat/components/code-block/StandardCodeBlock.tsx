import type React from "react";
import { useEffect } from "react";
import { PrismAsyncLight } from "react-syntax-highlighter";
import { vscDarkPlus } from "react-syntax-highlighter/dist/esm/styles/prism";
import CopyButton from "@/components/ui/CopyButton";

import DownloadButton from "./DownloadButton";
import { ensureDeviconStylesheet, getLanguageIcon } from "./languageIcons";

interface StandardCodeBlockProps {
  className?: string;
  children: React.ReactNode;
  hideToolbar?: boolean;
}

const StandardCodeBlock: React.FC<StandardCodeBlockProps> = ({
  className,
  children,
  hideToolbar,
}) => {
  const match = /language-(\w+)/.exec(className || "");
  const language = match ? match[1] : undefined;
  const iconClass = getLanguageIcon(language);
  const code = String(children).replace(/\n$/, "");
  useEffect(ensureDeviconStylesheet, []);

  return (
    <div className="relative my-2 flex flex-col gap-0 rounded-xl">
      {!hideToolbar && (
        <div className="sticky! top-0 mb-[-0.5em] flex items-center justify-between rounded-t-xl! rounded-b-none! bg-zinc-900 px-4 py-1 text-white">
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
            <CopyButton textToCopy={code} label="Copy code" variant="ghost" />
          </div>
        </div>
      )}
      <PrismAsyncLight
        showLineNumbers
        className={`overflow-x-auto ${hideToolbar ? "rounded-xl" : "rounded-b-xl"}`}
        language={match ? match[1] : undefined}
        style={vscDarkPlus}
      >
        {String(children).replace(/\n$/, "")}
      </PrismAsyncLight>
    </div>
  );
};

export default StandardCodeBlock;
