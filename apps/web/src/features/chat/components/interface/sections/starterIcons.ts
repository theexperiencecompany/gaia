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
import type { StarterPromptIcon } from "@shared/chat";
import type { ComponentType } from "react";

/** The shared starter prompts' icons, drawn by the web. */
export const STARTER_ICONS: Record<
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
