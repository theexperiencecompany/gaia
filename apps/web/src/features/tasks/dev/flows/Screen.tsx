"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AppMark } from "@/features/tasks/components/asks/AppMark";
import { AskItemLine } from "@/features/tasks/components/asks/AskItemLine";
import { AskPage } from "@/features/tasks/components/asks/AskPage";
import { DeckCardBody } from "@/features/tasks/components/deck/DeckCardBody";
import { DeckControls } from "@/features/tasks/components/deck/DeckControls";
import { TaskPage } from "@/features/tasks/components/page/TaskPage";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import type { Shown } from "@/features/tasks/dev/flows/flow.types";
import { type CardDeck, useDeckCard } from "@/features/tasks/hooks/useDeckCard";
import { isAsking } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { toTask } from "@/features/tasks/model/toTask";

/** Nothing on the board is sent anywhere. */
const PRETEND: CardDeck = {
  rewrite: async (_, now) => now,
  say: async () => true,
};
const nothing = () => undefined;
/** As tall as a phone. The sheet these pages load has only the heights our real pages use. */
const SCREEN = { height: 760 };

/** The card a link from a chat app opens, as big as a phone. */
function PhoneCard({ task }: { task: AskingTask }) {
  const card = useDeckCard(task, PRETEND);
  return (
    <div className="flex flex-col gap-4 bg-page px-4 pt-4 pb-5" style={SCREEN}>
      <div className="min-h-0 flex-1 overflow-hidden rounded-3xl bg-panel">
        <DeckCardBody
          task={task}
          card={card}
          onLeaveOut={card.no && !card.yes ? nothing : undefined}
        />
      </div>
      <DeckControls task={task} deck={PRETEND} onThrow={nothing} />
    </div>
  );
}

/** A task as its row in the list. */
function Row({ task }: { task: Task }) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <div className="bg-page p-4">
      {isAsking(task) ? (
        <ul>
          <AskItemLine
            item={task}
            isOpen={isOpen}
            onToggle={() => setIsOpen(!isOpen)}
            onOpenPage={nothing}
          />
        </ul>
      ) : (
        <TaskRows tasks={[task]} onToggleDone={nothing} onOpen={nothing} />
      )}
    </div>
  );
}

/** What GAIA writes in Telegram, WhatsApp or iMessage, with the answers under it. */
function Message({ text, buttons = [] }: { text: string; buttons?: string[] }) {
  return (
    <div className="flex items-end gap-2 bg-page p-4">
      <AppMark id="gaia" size={28} />
      <div className="min-w-0 flex-1 space-y-1.5">
        <p
          className={surfaceVariants({
            className: "text-base leading-6 whitespace-pre-line text-ink",
          })}
        >
          {text}
        </p>
        {buttons.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {buttons.map((label) => (
              <GaiaButton
                key={label}
                size="sm"
                variant="default-soft"
                className="flex-1 text-sm"
              >
                {label}
              </GaiaButton>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

/** One of our own screens, fed with a moment's task. */
export function Screen({ shows }: { shows: Shown }) {
  if (shows.on === "message")
    return <Message text={shows.text} buttons={shows.buttons} />;
  const task = toTask(shows.task);
  if (shows.on === "row") return <Row task={task} />;
  if (!isAsking(task))
    return (
      <div className="bg-page" style={SCREEN}>
        <TaskPage
          saved={task}
          place={{ at: 1, of: 1 }}
          onOpen={nothing}
          onClose={nothing}
        />
      </div>
    );
  if (shows.on === "phone") return <PhoneCard task={task} />;
  return (
    <div className="bg-page" style={SCREEN}>
      <AskPage
        task={task}
        place={{ at: 1, of: 1 }}
        onOpen={nothing}
        onClose={nothing}
      />
    </div>
  );
}
