"use client";

import { InputGroup, TextArea } from "@heroui/react";
import { Search01Icon, Tick02Icon, ViewIcon, WebhookIcon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { type ReactNode, useState } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { AppIcon } from "@/features/tasks/components/AppIcon";
import EventSettings from "@/features/tasks/components/EventSettings";
import WatchPane from "@/features/tasks/components/WatchPane";
import WebhookSettings from "@/features/tasks/components/WebhookSettings";
import { Field } from "@/features/tasks/components/WhenParts";
import { useAppName } from "@/features/tasks/hooks/useAppName";
import { firstTriggerData } from "@/features/tasks/model/firstTriggerData";
import type { TaskWhen } from "@/features/tasks/model/taskModel.types";
import { onEvent, onWebhook } from "@/features/tasks/model/whenModel";
import { useTriggerSchemas } from "@/features/tasks/triggers/hooks/useTriggerSchemas";

type Change = (when: TaskWhen) => void;

/** What the pane shows: the list to choose from, or the one chosen. */
type Choice = "list" | "watch" | "event";

/** The two kinds that belong to no app, above the apps' own events. */
const ANYWHERE = [
  {
    key: "watch",
    name: "Something changes",
    hint: "a price, a reply",
    Icon: ViewIcon,
    words: "something changes watch price page site reply down",
  },
  {
    key: "webhook",
    name: "Webhook",
    hint: "from any app",
    Icon: WebhookIcon,
    words: "webhook url link stripe github",
  },
] as const;

function choiceOf(when: TaskWhen): Choice {
  if (when.kind === "watch") return "watch";
  if (when.kind === "event") return "event";
  return "list";
}

/** What starts it, as the first setting; pressing it opens the list again. */
function Chosen({
  icon,
  name,
  onChange,
}: {
  icon: ReactNode;
  name: string;
  onChange: () => void;
}) {
  return (
    <Field label="Event">
      <GaiaButton
        size="sm"
        variant="sunken"
        shape="md"
        tone="ink"
        inset="tight"
        aria-label="Change what starts it"
        onPress={onChange}
        className="h-9 w-52 min-w-0 justify-start gap-1.5 text-sm"
      >
        {icon}
        <span title={name} className="truncate">
          {name}
        </span>
        <ChevronDown className="ml-auto size-4 shrink-0 opacity-60" />
      </GaiaButton>
    </Field>
  );
}

/** Which of an app's events count, in words. Left empty, every one does. */
function OnlyIf({ when, onChange }: { when: TaskWhen; onChange: Change }) {
  return (
    <Field label="Only if">
      <TextArea
        aria-label="Only if"
        value={when.condition ?? ""}
        onChange={(event) =>
          onChange({
            ...when,
            condition: event.target.value || undefined,
          })
        }
        placeholder="Any"
        rows={1}
        className={inputVariants({
          variant: "sunken",
          placeholder: "faint",
          className: toneVariants({
            tone: "strong",
            className:
              "field-sizing-content block w-52 resize-none text-sm leading-5",
          }),
        })}
      />
    </Field>
  );
}

/**
 * When something happens: an app's event, a webhook, or a change GAIA watches
 * for. Chosen from one list; the chosen one shows its settings in its place.
 */
export default function EventPane({
  when,
  onChange,
  limit,
}: {
  when: TaskWhen;
  onChange: Change;
  limit?: ReactNode;
}) {
  const [choice, setChoice] = useState<Choice>(() => choiceOf(when));
  const [query, setQuery] = useState("");
  const appName = useAppName();
  const { data: triggers = [] } = useTriggerSchemas();
  const relist = () => setChoice("list");

  if (choice === "watch") {
    return (
      <div className="space-y-2">
        <Chosen
          icon={<ViewIcon className="size-4 shrink-0 text-ink-muted" />}
          name="Something changes"
          onChange={relist}
        />
        <WatchPane when={when} onChange={onChange} />
      </div>
    );
  }

  if (choice === "event" && when.webhook) {
    return (
      <div className="space-y-2">
        <Chosen
          icon={<WebhookIcon className="size-4 shrink-0 text-ink-muted" />}
          name="Webhook"
          onChange={relist}
        />
        <WebhookSettings
          webhook={when.webhook}
          onChange={(webhook) => onChange({ ...when, webhook })}
        />
        {limit}
      </div>
    );
  }

  if (choice === "event" && when.trigger) {
    const { trigger } = when;
    return (
      <div className="space-y-2">
        <Chosen
          icon={<AppIcon id={when.app} size={16} />}
          name={when.label ?? trigger}
          onChange={relist}
        />
        <EventSettings
          trigger={trigger}
          data={when.triggerData ?? firstTriggerData(trigger)}
          onChange={(triggerData) => onChange({ ...when, triggerData })}
        />
        <OnlyIf when={when} onChange={onChange} />
        {limit}
      </div>
    );
  }

  const needle = query.trim().toLowerCase();
  const anywhere = ANYWHERE.filter((item) => item.words.includes(needle));
  const matches = triggers.filter((item) =>
    `${appName(item.integration_id)} ${item.name}`
      .toLowerCase()
      .includes(needle),
  );
  const matchesByApp = new Map<string, typeof matches>();
  for (const item of matches)
    matchesByApp.set(item.integration_id, [
      ...(matchesByApp.get(item.integration_id) ?? []),
      item,
    ]);

  return (
    <div className="space-y-1">
      <InputGroup
        className={inputVariants({ variant: "sunken", className: "w-full" })}
      >
        <InputGroup.Prefix>
          <Search01Icon className="size-4 shrink-0 text-ink-faint" />
        </InputGroup.Prefix>
        <InputGroup.Input
          autoFocus
          aria-label="Search events"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search apps and events"
          className={toneVariants({ tone: "strong", className: "text-sm" })}
        />
      </InputGroup>
      <div className="-mx-1 max-h-72 overflow-y-auto px-1">
        {anywhere.length > 0 && (
          <section className="pt-2">
            {anywhere.map((item) => {
              const isOn =
                item.key === "watch"
                  ? when.kind === "watch"
                  : Boolean(when.webhook);
              return (
                <GaiaButton
                  key={item.key}
                  size="sm"
                  variant="raised-ghost"
                  shape="md"
                  tone="ink"
                  onPress={() => {
                    setQuery("");
                    if (item.key === "watch") return setChoice("watch");
                    if (!isOn) onChange(onWebhook({ signing: "none" }));
                    setChoice("event");
                  }}
                  className="h-9 w-full justify-start gap-2 text-sm"
                >
                  <item.Icon className="size-4 shrink-0 text-ink-muted" />
                  {item.name}
                  <span className="truncate text-[13px] text-ink-faint">
                    {item.hint}
                  </span>
                  {isOn && (
                    <Tick02Icon className="ml-auto size-4 shrink-0 text-ink-muted" />
                  )}
                </GaiaButton>
              );
            })}
          </section>
        )}
        {[...matchesByApp].map(([app, events]) => (
          <section key={app}>
            <h4 className="px-3 pt-3 pb-1 text-xs text-ink-faint">
              {appName(app)}
            </h4>
            {events.map((item) => (
              <GaiaButton
                key={item.slug}
                size="sm"
                variant="raised-ghost"
                shape="md"
                tone="ink"
                onPress={() => {
                  if (item.slug !== when.trigger)
                    onChange(
                      onEvent(item.slug, {
                        app: item.integration_id,
                        condition: when.condition,
                        triggerData: firstTriggerData(item.slug),
                      }),
                    );
                  setQuery("");
                  setChoice("event");
                }}
                className="h-9 w-full justify-start gap-2 text-sm"
              >
                <AppIcon id={item.integration_id} size={15} />
                {item.name}
                {item.slug === when.trigger && (
                  <Tick02Icon className="ml-auto size-4 text-ink-muted" />
                )}
              </GaiaButton>
            ))}
          </section>
        ))}
        {matches.length === 0 && anywhere.length === 0 && (
          <p className="px-2 py-6 text-center text-[13px] text-ink-faint">
            Nothing matches
          </p>
        )}
      </div>
    </div>
  );
}
