"use client";

import { Spinner } from "@heroui/react";
import { PlusSignIcon } from "@icons";
import type { TaskTemplateResponse } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { IntegrationStack } from "@/features/tasks/components/AppIcon";
import { GaiaMark } from "@/features/tasks/components/GaiaMark";
import { useCopyTemplate } from "@/features/use-cases/hooks/useCopyTemplate";

/** One ready-made task: a press makes it yours and opens it. */
function Idea({
  idea: { title, summary, apps },
  isMaking,
  isDisabled,
  onPress,
}: {
  idea: TaskTemplateResponse;
  isMaking: boolean;
  isDisabled: boolean;
  onPress: () => void;
}) {
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        className: "relative h-full overflow-hidden",
      })}
    >
      <GaiaButton
        aria-label={`Start with: ${title}`}
        variant="row"
        inset="none"
        isDisabled={isDisabled}
        onPress={onPress}
        className="absolute inset-0 h-full w-full min-w-0"
      />
      <div className="pointer-events-none relative space-y-3">
        <span className="flex h-6 w-full items-center justify-between">
          {apps.length > 0 ? (
            <IntegrationStack ids={apps.map(({ id }) => id)} size={22} />
          ) : (
            <GaiaMark size={24} />
          )}
          {isMaking ? (
            <Spinner size="sm" />
          ) : (
            <PlusSignIcon className="size-4 text-ink-faint" />
          )}
        </span>
        <div className="space-y-1">
          <p className="text-base leading-6 font-medium text-ink">{title}</p>
          <p className="line-clamp-3 text-sm leading-5 text-ink-muted">
            {summary}
          </p>
        </div>
      </div>
    </div>
  );
}

/** The Tasks page before there is a task on it: what to hand over, and three that are ready to go. */
export function FirstDay({
  ideas,
  onNew,
  onHow,
}: {
  ideas: TaskTemplateResponse[];
  onNew: () => void;
  /** Plays how the page works. */
  onHow: () => void;
}) {
  const { copy, isCopying } = useCopyTemplate();
  const [made, setMade] = useState<string>();
  return (
    <section aria-labelledby="first-day" className="space-y-10 pt-10">
      <div className="flex flex-col items-center gap-5 text-center">
        <GaiaMark size={96} />
        <div className="space-y-2">
          <h2
            id="first-day"
            className="text-2xl leading-8 font-medium text-ink-strong"
          >
            Hand me anything
          </h2>
          <p className="mx-auto max-w-md text-base leading-6 text-pretty text-ink-muted">
            Something to find out, somebody to chase, a thing you do every week
            and hate. I do it, and ask when I need you.
          </p>
        </div>
        <div className="flex flex-wrap justify-center gap-2">
          <GaiaButton variant="primary" size="lg" onPress={onNew}>
            Hand something over
          </GaiaButton>
          <GaiaButton variant="default-soft" size="lg" onPress={onHow}>
            How it works
          </GaiaButton>
        </div>
      </div>
      <div className="@container space-y-3">
        <h3 className="text-center text-sm font-normal text-ink-muted">
          Or start with one that's ready
        </h3>
        <ul className="grid grid-cols-3 gap-3 @max-xl:grid-cols-1">
          {ideas.map((idea) => (
            <li key={idea.id}>
              <Idea
                idea={idea}
                isMaking={isCopying && made === idea.id}
                isDisabled={isCopying}
                onPress={() => {
                  setMade(idea.id);
                  void copy(idea.slug);
                }}
              />
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
