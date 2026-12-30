/**
 * The web half of `@card-kit`, the only UI module a shared tool card may import.
 * The phone half (apps/mobile/src/components/card-kit) exports the same names.
 */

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
export { Chart } from "./lazy/Chart";
export { CodeBlock } from "./lazy/CodeBlock";
export { CompactMarkdown } from "./lazy/CompactMarkdown";
export { EmailBody } from "./lazy/EmailBody";
export { FileCard } from "./lazy/FileCard";
export { Markdown } from "./lazy/Markdown";
export { Avatar, Picture } from "./media";
export { Collapse, PopIn } from "./motion";
export { OptionToggle } from "./OptionToggle";
export { ProgressBar } from "./ProgressBar";
export { Popup, TabPanels } from "./panels";
export { usePickedInk } from "./pickedInk";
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
