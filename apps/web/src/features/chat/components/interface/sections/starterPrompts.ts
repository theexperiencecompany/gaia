/**
 * Web adapter for the shared new-chat starter prompts: same pool, labels and
 * selection rules as mobile (`@shared/chat`), mapped to web icon components.
 */

import {
  AiBrain01Icon,
  AlertCircleIcon,
  BookOpen01Icon,
  CalendarIcon,
  ChartIncreaseIcon,
  Clock01Icon,
  Github01Icon,
  GlobalIcon,
  HelpCircleIcon,
  type IconProps,
  Mail01Icon,
  Note01Icon,
  PencilEdit01Icon,
  QuillWrite01Icon,
  Rocket01Icon,
  SearchIcon,
  SparklesIcon,
  TaskAddIcon,
  ZapIcon,
} from "@icons";
import {
  pickStarterPrompts as pickSharedStarterPrompts,
  type StarterPrompt as SharedStarterPrompt,
  type StarterPromptIcon,
} from "@shared/chat";
import type { Suggestion } from "@shared/mascot/moments";
import type { ComponentType } from "react";

export interface StarterPrompt extends Pick<SharedStarterPrompt, "prompt"> {
  icon: ComponentType<IconProps>;
}

const STARTER_PROMPT_ICONS: Record<
  StarterPromptIcon,
  ComponentType<IconProps>
> = {
  brain: AiBrain01Icon,
  alert: AlertCircleIcon,
  book: BookOpen01Icon,
  calendar: CalendarIcon,
  chart: ChartIncreaseIcon,
  clock: Clock01Icon,
  github: Github01Icon,
  globe: GlobalIcon,
  help: HelpCircleIcon,
  mail: Mail01Icon,
  note: Note01Icon,
  pencil: PencilEdit01Icon,
  quill: QuillWrite01Icon,
  rocket: Rocket01Icon,
  search: SearchIcon,
  sparkles: SparklesIcon,
  task: TaskAddIcon,
  zap: ZapIcon,
};

const withIcon = ({ prompt, icon }: Suggestion): StarterPrompt => ({
  prompt,
  icon: STARTER_PROMPT_ICONS[icon],
});

export const pickStarterPrompts = (
  profession: string | null | undefined,
): StarterPrompt[] => pickSharedStarterPrompts(profession).map(withIcon);

/** The usual prompts with a few others before them, still as many. */
export const withFirst = (
  first: readonly Suggestion[],
  usual: readonly StarterPrompt[],
): StarterPrompt[] => {
  const own = new Set(first.map(({ prompt }) => prompt));
  return [
    ...first.map(withIcon),
    ...usual.filter(({ prompt }) => !own.has(prompt)),
  ].slice(0, Math.max(usual.length, first.length));
};
