import {
  Calendar03Icon,
  CalendarAdd01Icon,
  FlashIcon,
  RepeatIcon,
  ViewIcon,
} from "@icons";
import type { ComponentType } from "react";

import type { WhenKind } from "./taskModel";

type IconComponent = ComponentType<{ className?: string; size?: number }>;

export const WHEN_ICONS: Record<WhenKind, IconComponent> = {
  anytime: CalendarAdd01Icon,
  at: Calendar03Icon,
  schedule: RepeatIcon,
  event: FlashIcon,
  watch: ViewIcon,
};
