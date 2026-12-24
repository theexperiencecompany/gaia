"use client";

import { ButtonGroup, Dropdown } from "@heroui/react";
import Image from "next/image";
import { useRouter } from "next/navigation";
import React from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import {
  getEventColor,
  isTooDark,
} from "@/features/calendar/utils/calendarUtils";
import { useCalendarEventSelection } from "@/features/chat/hooks/useCalendarEventSelection";
import { useAppendToInput } from "@/stores/composerStore";
import type { CalendarItem } from "@/types/api/calendarApiTypes";
import type { GoogleCalendarEvent } from "@/types/features/calendarTypes";

interface CalendarEventAIActionsProps {
  selectedEvent: GoogleCalendarEvent;
  calendars: CalendarItem[];
}

type ActionKey = "attach-event" | "modify" | "reschedule";

interface Action {
  label: string;
  description: string;
  prompt: string;
}

const ACTIONS: Record<ActionKey, Action> = {
  "attach-event": {
    label: "Attach Event to Chat",
    description: "Add this event as context",
    prompt: "Tell me about this event",
  },
  modify: {
    label: "Modify Event",
    description: "Change event details with AI",
    prompt: "Modify this event",
  },
  reschedule: {
    label: "Reschedule Event",
    description: "Find a better time",
    prompt: "Reschedule this event",
  },
};

export default function CalendarEventAIActions({
  selectedEvent,
  calendars,
}: Readonly<CalendarEventAIActionsProps>) {
  const { selectCalendarEvent } = useCalendarEventSelection();
  const appendToInput = useAppendToInput();
  const router = useRouter();
  const [selectedAction, setSelectedAction] = React.useState<Set<ActionKey>>(
    new Set(["attach-event"]),
  );

  const selectedActionKey = Array.from(selectedAction)[0];
  const currentAction = ACTIONS[selectedActionKey];

  const handleAction = () => {
    // Get background color the same way CalendarCard does
    const calendar = calendars?.find(
      (cal) => cal.id === selectedEvent?.organizer?.email,
    );
    const color =
      calendar?.backgroundColor ||
      getEventColor(selectedEvent as GoogleCalendarEvent) ||
      "var(--color-accent)";
    const backgroundColor = isTooDark(color)
      ? "var(--color-ink-strong)"
      : color;

    // Select the calendar event first (will be persisted to localStorage)
    selectCalendarEvent({ ...selectedEvent, backgroundColor });

    // Append the prompt to the composer input
    appendToInput(currentAction.prompt);

    // Navigate to chat page
    router.push("/c");
  };

  return (
    <ButtonGroup fullWidth>
      <GaiaButton
        variant="accent-soft"
        onPress={handleAction}
        className="flex-1 cursor-pointer"
      >
        <Image
          alt="GAIA Logo"
          src="/images/logos/logo.webp"
          width={18}
          height={18}
        />
        {currentAction.label}
      </GaiaButton>
      <Dropdown>
        <GaiaButton aria-label="More options" variant="accent-soft" isIconOnly>
          <ChevronDown className="size-4" />
        </GaiaButton>
        <Dropdown.Popover placement="bottom end">
          <Dropdown.Menu
            disallowEmptySelection
            aria-label="AI Actions"
            className="min-w-65"
            selectedKeys={selectedAction}
            selectionMode="single"
            onSelectionChange={(keys) =>
              setSelectedAction(keys as Set<ActionKey>)
            }
          >
            {Object.entries(ACTIONS).map(([key, action]) => (
              <Dropdown.Item key={key} id={key} textValue={action.label}>
                <div className="flex flex-col">
                  <span>{action.label}</span>
                  <span className="text-xs text-ink-muted">
                    {action.description}
                  </span>
                </div>
              </Dropdown.Item>
            ))}
          </Dropdown.Menu>
        </Dropdown.Popover>
      </Dropdown>
    </ButtonGroup>
  );
}
