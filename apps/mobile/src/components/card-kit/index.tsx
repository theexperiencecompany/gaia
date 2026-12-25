/**
 * The phone half of `@card-kit`, the only UI module a shared tool card may import.
 * The web half (apps/web/src/components/card-kit) exports the same names.
 */

import { getToolCategoryIcon } from "@/features/chat/utils/tool-icons";

export { accordionVariants } from "@gaia/shared/cards/accordionVariants";
export { toneVariants } from "@gaia/shared/cards/tone";
export { CodeBlock } from "@/features/chat/components/code-block/CodeBlock";
export { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
export { Accordion } from "./accordion";
export { ActionMenu } from "./action-menu";
export { Button, LinkButton } from "./button";
export { Chart } from "./chart";
export { Chip, chipVariants } from "./chip";
export { CompactMarkdown } from "./compact-markdown";
export { CopyButton } from "./copy-button";
export { Devicon } from "./devicon";
export { Box, Text, Text as Heading, Text as Paragraph } from "./elements";
export { EmailBody } from "./email-body";
export { ExternalLink } from "./external-link";
export { Field, TextEntry } from "./field";
export { FileCard } from "./file-card";
export { Hint } from "./hint";
export { Skeleton, Spinner } from "./loading";
export { Markdown } from "./markdown";
export { Avatar, Picture } from "./media";
export { Collapse, PopIn } from "./motion";
export { usePickedInk } from "./pickedInk";
export { Popup } from "./popup";
export { OptionToggle, Press } from "./press";
export { ProgressBar } from "./progress-bar";
export { ScrollShadow } from "./scroll-shadow";
export { Separator, separatorVariants } from "./separator";
export { shapeVariants } from "./shape";
export { FormSheet, Sheet } from "./sheet";
export { ShimmerText } from "./shimmer-text";
export { TabPanels } from "./tab-panels";
export { TodoCheckbox } from "./todo-checkbox";
export { TruncatedText } from "./truncated-text";

/** An integration's mark, or null for one without a mark. */
export const toolkitIcon = (integration: string, size: number) =>
  getToolCategoryIcon(integration, { size, showBackground: false });
