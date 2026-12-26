import type { CSSProperties } from "react";

type CodeTheme = Record<string, CSSProperties>;

/** Visual Studio's light theme was made for pure white; these of its colours are too pale on a code block. */
const DEEPER: Record<string, string> = {
  "#36acaa": "var(--text-color-tag-teal)",
  "#2B91AF": "var(--text-color-tag-cyan)",
  "#e90": "var(--text-color-tag-orange)",
  "#ff0000": "var(--text-color-tag-red)",
};

export const forLightCode = (theme: CodeTheme): CodeTheme =>
  Object.fromEntries(
    Object.entries(theme).map(([token, style]) => [
      token,
      { ...style, color: DEEPER[String(style.color)] ?? style.color },
    ]),
  );
