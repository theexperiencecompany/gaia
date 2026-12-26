import type { StarterPromptIcon } from "@gaia/shared/chat";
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
  Mail01Icon,
  Note01Icon,
  PencilEdit01Icon,
  QuillWrite01Icon,
  Rocket01Icon,
  SearchIcon,
  SparklesIcon,
  TaskAddIcon,
  ZapIcon,
} from "@/components/icons";
import type { GaiaIconComponent } from "@/components/icons/types";

/** The shared starter prompts' icons, drawn by the phone. */
export const STARTER_ICONS: Record<StarterPromptIcon, GaiaIconComponent> = {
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
