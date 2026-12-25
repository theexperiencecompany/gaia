import type { ComponentProps } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
/**
 * The web half of `@card-kit`, the only UI module a shared tool card may import.
 * The phone half (apps/mobile/src/components/card-kit) exports the same names.
 */

import { Skeleton } from "@heroui/react";
import dynamic from "next/dynamic";
import { ChatCodeBlock } from "@/features/chat/components/code-block/ChatCodeBlock";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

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
export { CompactMarkdown } from "@/components/ui/CompactMarkdown";
export { default as CopyButton } from "@/components/ui/CopyButton";
export { ShimmerText } from "@/features/chat/components/bubbles/bot/ShimmerText";
export { FileCard } from "@/features/chat/components/files/FileCard";
export { default as Markdown } from "@/features/chat/components/interface/MarkdownRenderer";
export { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
export { TodoCheckbox } from "@/features/todo/components/shared/TodoCheckbox";
export { ActionMenu } from "./ActionMenu";
export { Devicon } from "./Devicon";
export { EmailBody } from "./EmailBody";
export { Box, Heading, Paragraph, Text } from "./elements";
export { Field, TextEntry } from "./fields";
export { Hint } from "./Hint";
export { Avatar, Picture } from "./media";
export { Collapse, PopIn } from "./motion";
export { OptionToggle } from "./OptionToggle";
export { ProgressBar } from "./ProgressBar";
export { Popup, TabPanels } from "./panels";
export { pickedInk } from "./pickedInk";
export { ExternalLink, Press } from "./press";
export { FormSheet, Sheet } from "./sheets";

/** An integration's mark, or null for one without a mark. */
export const toolkitIcon = (integration: string, size: number) =>
  getToolCategoryIcon(integration, {
    size,
    width: size,
    height: size,
    showBackground: false,
  });

/** Lazy: few replies carry one, and it brings recharts' wrappers with it. */
export const Chart = dynamic(() => import("./Chart").then((m) => m.Chart), {
  ssr: false,
  loading: () => <Skeleton className="h-64 w-full rounded-2xl" />,
});

/** Highlighted code with its own copy button. */
export const CodeBlock = ({
  code,
  language,
}: {
  code: string;
  language: string;
}) => <ChatCodeBlock className={`language-${language}`}>{code}</ChatCodeBlock>;

/** The cards' button. The phone app draws its corners from shape; here every button already has round ends. */
export function Button({
  shape: _shape,
  ...props
}: ComponentProps<typeof GaiaButton> & { shape?: "pill" | "xl" }) {
  return <GaiaButton {...props} />;
}
