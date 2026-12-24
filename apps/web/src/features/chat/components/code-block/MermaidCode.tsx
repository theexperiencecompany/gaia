import dynamic from "next/dynamic";
import type { CSSProperties } from "react";
import React from "react";
import { type Theme, useTheme } from "@/lib/theme/theme";
import { forLightCode } from "./lightCodeTheme";

// Dynamic import for syntax highlighter - only load specific language
const PrismAsyncLight = dynamic(
  () => import("react-syntax-highlighter").then((mod) => mod.PrismAsyncLight),
  {
    ssr: false,
    loading: () => (
      <div className="flex h-20 items-center justify-center text-sm text-ink-faint">
        Loading syntax highlighter...
      </div>
    ),
  },
);

// Dynamic import for the theme - split separately
const loadCodeTheme = async (theme: Theme) => {
  // The ESM style module nests the token map under `default`; unwrap it so
  // PrismAsyncLight receives the actual theme rather than the namespace object.
  const mod = await (theme === "light"
    ? import("react-syntax-highlighter/dist/esm/styles/prism/vs")
    : import("react-syntax-highlighter/dist/esm/styles/prism/vsc-dark-plus"));
  return theme === "light" ? forLightCode(mod.default) : mod.default;
};

interface SyntaxHighlighterProps {
  style?: CSSProperties;
  language?: string;
  children?: React.ReactNode;
  className?: string;
  showLineNumbers?: boolean;
  lineNumberStyle?: CSSProperties;
  wrapLines?: boolean;
  wrapLongLines?: boolean;
  lineProps?: object | ((lineNumber: number) => object);
  customStyle?: CSSProperties;
  codeTagProps?: object;
  useInlineStyles?: boolean;
}

interface MermaidCodeProps {
  children: React.ReactNode;
  syntaxHighlighterProps?: SyntaxHighlighterProps;
}

const MermaidCode: React.FC<MermaidCodeProps> = ({
  children,
  syntaxHighlighterProps,
}) => {
  const pageTheme = useTheme();
  const [theme, setTheme] = React.useState<{
    [key: string]: CSSProperties;
  } | null>(null);

  React.useEffect(() => {
    let cancelled = false;
    loadCodeTheme(pageTheme)
      .then((style) => {
        if (cancelled) return;
        // The style module is loosely typed upstream; assert the runtime shape
        // (a token → CSSProperties map) without changing the value passed.
        setTheme(style as unknown as { [key: string]: CSSProperties });
      })
      .catch((error) => {
        console.error("[MermaidCode] Failed to load syntax theme:", error);
      });
    return () => {
      cancelled = true;
    };
  }, [pageTheme]);

  if (!theme) {
    return (
      <div className="flex h-20 items-center justify-center text-sm text-ink-faint">
        Loading theme...
      </div>
    );
  }

  return (
    <PrismAsyncLight
      {...syntaxHighlighterProps}
      showLineNumbers
      PreTag="div"
      className="m-0 overflow-x-auto rounded-b-xl bg-inset! p-0 text-3xs!"
      language="mermaid"
      style={theme}
      customStyle={{} as CSSProperties}
    >
      {String(children).replace(/\n$/, "")}
    </PrismAsyncLight>
  );
};

export default MermaidCode;
