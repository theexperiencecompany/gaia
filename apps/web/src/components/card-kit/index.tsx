/**
 * The web half of `@card-kit`, the only UI module a shared tool card may import.
 * The phone half (apps/mobile/src/components/card-kit) exports the same names.
 */

import { Skeleton } from "@heroui/react";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import { clientLazy } from "@/lib/clientLazy";

export {
  Accordion,
  Chip,
  ScrollShadow,
  Separator,
  Skeleton,
  Spinner,
} from "@heroui/react";
export { accordionVariants } from "@shared/cards/accordionVariants";
export { toneVariants } from "@shared/cards/tone";
export {
  chipVariants,
  separatorVariants,
} from "@/components/shared/controlVariants";
export { LinkButton } from "@/components/shared/LinkButton";
export { shapeVariants } from "@/components/shared/shape";
export { TruncatedText } from "@/components/shared/TruncatedText";
export { default as CopyButton } from "@/components/ui/CopyButton";
export { ShimmerText } from "@/features/chat/components/bubbles/bot/ShimmerText";
export { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
export { TodoCheckbox } from "@/features/todo/components/shared/TodoCheckbox";
export { ActionMenu } from "./ActionMenu";
export { Button } from "./Button";
export { Devicon } from "./Devicon";
export { Box, Heading, Paragraph, Text } from "./elements";
export { Field, TextEntry } from "./fields";
export { Hint } from "./Hint";
export { Avatar, Picture } from "./media";
export { Collapse, PopIn } from "./motion";
export { OptionToggle } from "./OptionToggle";
export { ProgressBar } from "./ProgressBar";
export { Popup, TabPanels } from "./panels";
export { usePickedInk } from "./pickedInk";
export { ExternalLink, Press } from "./press";
export { FormSheet, Sheet } from "./sheets";

// Heavy card-only renderers stay lazy so pages importing lightweight primitives
// (Chip, Box, TodoRow, etc.) from `@card-kit` never bundle Streamdown/KaTeX,
// Prism/Mermaid, EmailBody, 95 file-type SVGs, or recharts.
export const CompactMarkdown = clientLazy(() =>
  import("@/components/ui/CompactMarkdown").then((m) => ({
    default: m.CompactMarkdown,
  })),
);
export const FileCard = clientLazy(() =>
  import("@/features/chat/components/files/FileCard").then((m) => ({
    default: m.FileCard,
  })),
);
export const Markdown = clientLazy(
  () => import("@/features/chat/components/interface/MarkdownRenderer"),
);
export const EmailBody = clientLazy(() =>
  import("./EmailBody").then((m) => ({ default: m.EmailBody })),
);

/** An integration's mark, or null for one without a mark. */
export const toolkitIcon = (integration: string, size: number) =>
  getToolCategoryIcon(integration, {
    size,
    width: size,
    height: size,
    showBackground: false,
  });

/** Lazy: few replies carry one, and it brings recharts' wrappers with it. */
export const Chart = clientLazy(
  () => import("./Chart").then((m) => ({ default: m.Chart })),
  <Skeleton className="h-64 w-full rounded-2xl" />,
);

const LazyChatCodeBlock = clientLazy(() =>
  import("@/features/chat/components/code-block/ChatCodeBlock").then((m) => ({
    default: m.ChatCodeBlock,
  })),
);

/** Highlighted code with its own copy button. */
export const CodeBlock = ({
  code,
  language,
}: {
  code: string;
  language: string;
}) => (
  <LazyChatCodeBlock className={`language-${language}`}>
    {code}
  </LazyChatCodeBlock>
);
