"use client";

import type { AskAction } from "@shared/api/generated";
import { type ReactNode, useMemo, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ActionDetails } from "@/features/tasks/components/asks/ActionDetails";
import { ActionListHead } from "@/features/tasks/components/asks/ActionListHead";
import { FileNames } from "@/features/tasks/components/asks/files/FileNames";
import { TickRow } from "@/features/tasks/components/asks/TickRow";
import { SearchField } from "@/features/tasks/components/SearchField";
import {
  areMessages,
  areSameSubject,
  headingOf,
  writtenOf,
} from "@/features/tasks/model/actionModel";
import type {
  OwnWords,
  ShownTicks,
} from "@/features/tasks/model/askEdits.types";
import type { Rewrite } from "@/features/tasks/model/askModel.types";
import { sharedRuns } from "@/features/tasks/model/ownParts";
import type { SameChange } from "@/features/tasks/model/sameChange";

/** A few more than this are shown rather than folded away. */
const SPARE = 3;
/** From here on, finding one by eye is work. */
const SEARCHED_FROM = 20;

const saysAnyOf = (words: string, ...texts: (string | null | undefined)[]) =>
  texts.some((text) => text?.toLowerCase().includes(words.toLowerCase()));

/** Several actions one answer is for, each a card of its own; one at a time opens to what it says. */
export function ActionList({
  actions,
  ticks,
  own,
  same,
  onRewrite,
  insteadOf,
  isFirstOpen,
  shown,
}: {
  actions: AskAction[];
  ticks: ShownTicks;
  /** Unset where they can only be read. */
  own?: OwnWords;
  /** Makes one change in all of them. */
  same?: SameChange;
  onRewrite?: Rewrite;
  /** Says what to do in place of one of them. */
  insteadOf: (id: string) => ReactNode;
  isFirstOpen: boolean;
  /** How many are listed before the rest is asked for. */
  shown: number;
}) {
  const [openId, setOpenId] = useState(
    isFirstOpen ? actions[0]?.id : undefined,
  );
  const [isWhole, setIsWhole] = useState(false);
  const [query, setQuery] = useState("");
  const changed = own?.all;
  /** What each says now, changes and all. */
  const texts = useMemo(
    () =>
      actions.map((action) => changed?.[action.id] ?? writtenOf(action) ?? ""),
    [actions, changed],
  );
  const isShared = useMemo(
    () => (areMessages(actions) ? sharedRuns(texts) : undefined),
    [actions, texts],
  );
  const isSameSubject = areSameSubject(actions);
  const isOneApp = new Set(actions.map(({ app }) => app)).size === 1;
  const words = query.trim();
  const rows = actions
    .map((action, at) => ({ action, text: texts[at] }))
    .filter(
      ({ action: { name, to, headline }, text }) =>
        !words || saysAnyOf(words, name, to, headline, text),
    );
  const isFolded = !isWhole && rows.length > shown + SPARE;
  const listed = isFolded ? rows.slice(0, shown) : rows;

  /** The other ticked ones that have a text, as they read now. */
  const othersOf = (id: string) =>
    actions.flatMap((action, at) =>
      texts[at] && action.id !== id && ticks.isTicked(action.id)
        ? [{ id: action.id, now: texts[at], to: action.to ?? undefined }]
        : [],
    );

  const changeOthers = (id: string) => (said: string) => {
    const others = othersOf(id);
    if (!same || !isShared || others.length === 0 || same.said === said)
      return null;
    return (
      <GaiaButton
        size="sm"
        variant="default-soft"
        isDisabled={same.progress !== undefined}
        onPress={() => void same.run(said, others)}
        className="text-sm"
      >
        Change the other {others.length} the same way
      </GaiaButton>
    );
  };

  return (
    <div className="space-y-2">
      <ActionListHead
        count={actions.length}
        ticks={ticks}
        own={own}
        same={same}
        hasMarks={isShared !== undefined && openId !== undefined}
      />
      {actions.length >= SEARCHED_FROM && (
        <SearchField
          value={query}
          onChange={setQuery}
          placeholder={`Find one of the ${actions.length}`}
        />
      )}
      {rows.length === 0 && (
        <p className="px-4 py-2 text-ink-muted">None of them says “{words}”.</p>
      )}
      <ul className="space-y-2">
        {listed.map(({ action, text }) => (
          <TickRow
            key={action.id}
            label={action.headline}
            isTicked={ticks.isTicked(action.id)}
            onTick={ticks.toggle && (() => ticks.toggle?.(action.id))}
            app={isOneApp ? undefined : action.app}
            {...headingOf(action, text, { isShared, isSameSubject })}
            isChanged={own?.of(action.id) !== undefined}
            glance={
              action.files.length > 0 && <FileNames files={action.files} />
            }
            isOpen={action.id === openId}
            onOpen={() =>
              setOpenId(action.id === openId ? undefined : action.id)
            }
          >
            <ActionDetails
              action={action}
              hasHeading
              words={own?.of(action.id)}
              onWords={own && ((words) => own.set(action.id, words))}
              onRewrite={onRewrite}
              instead={insteadOf(action.id)}
              isShared={isShared}
              afterChange={changeOthers(action.id)}
            />
          </TickRow>
        ))}
      </ul>
      {isFolded && (
        <GaiaButton
          fullWidth
          variant="default-soft"
          onPress={() => setIsWhole(true)}
          className="text-sm"
        >
          Show the other {rows.length - shown}
        </GaiaButton>
      )}
    </div>
  );
}
