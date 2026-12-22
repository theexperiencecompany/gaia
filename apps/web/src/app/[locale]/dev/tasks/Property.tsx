"use client";

import { Popover } from "@heroui/react";
import { Tick02Icon } from "@icons";
import { type ReactNode, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { cn } from "@/lib/utils";

interface PropertyProps {
  /** Its name, for screen readers; the menu it opens says it to everyone else. */
  label: string;
  icon: ReactNode;
  children: ReactNode;
  /** The word that makes the value a phrase: "Uses", "Sends to". */
  prefix?: string;
  /** Nothing is set, so it reads quieter than a value. */
  isUnset?: boolean;
  /** A colour that means something, on the icon and the value alike. */
  color?: string;
  after?: ReactNode;
}

const ROW = "-mx-2 w-[calc(100%+1rem)] min-w-0 gap-3 text-sm leading-5";

function Contents({
  icon,
  children,
  prefix,
  isUnset = false,
  color,
  after,
}: PropertyProps) {
  const value = color ?? (isUnset ? "text-zinc-500" : "text-zinc-200");
  return (
    <>
      <span
        className={cn(
          "flex size-5 shrink-0 items-center justify-center",
          color ?? "text-zinc-500",
        )}
      >
        {icon}
      </span>
      <span
        className={cn(
          "flex min-w-0 items-center gap-1.5 text-left font-normal",
          value,
        )}
      >
        {prefix && <span className="shrink-0 text-zinc-500">{prefix}</span>}
        {children}
      </span>
      {after}
    </>
  );
}

/** One property as a row you can press: its icon says what it is, its words say the value. */
export function Property({
  onPress,
  ...props
}: PropertyProps & { onPress?: () => void }) {
  return (
    <GaiaButton
      size="sm"
      variant="property"
      inset="tight"
      aria-label={props.label}
      onPress={onPress}
      className={cn(ROW, "h-8 justify-start")}
    >
      <Contents {...props} />
    </GaiaButton>
  );
}

/** The same row where there is nothing to press. */
export function StaticProperty(props: PropertyProps) {
  return (
    <div className={cn(ROW, "flex min-h-8 items-start px-2 py-1.5")}>
      <Contents {...props} />
    </div>
  );
}

/** What a dropdown sets, at its top. */
export function MenuHeading({ children }: { children: ReactNode }) {
  return (
    <p className="px-2 pt-1.5 pb-1 text-xs font-medium text-zinc-500">
      {children}
    </p>
  );
}

export interface Choice<Key extends string> {
  key: Key;
  label: string;
  icon: ReactNode;
  /** How it reads under the menu's heading, when shorter or clearer there. */
  inMenu?: string;
  /** A quiet word after its name: "Default". */
  hint?: string;
  /** Its colour, when the choice has one. */
  color?: string;
}

/** A property set from a short list. */
export function PickProperty<Key extends string>({
  label,
  heading = label,
  prefix,
  choices,
  value,
  unset,
  text,
  after,
  onPick,
}: {
  label: string;
  /** What the menu asks. */
  heading?: string;
  prefix?: string;
  choices: Choice<Key>[];
  value: Key;
  /** The choice that means nothing is set. */
  unset?: Key;
  /** Said instead of the choice, when what happened matters more than the setting. */
  text?: string;
  after?: ReactNode;
  onPick: (key: Key) => void;
}) {
  const [isOpen, setIsOpen] = useState(false);
  const current = choices.find((choice) => choice.key === value);
  if (!current) return null;
  return (
    <Popover isOpen={isOpen} onOpenChange={setIsOpen}>
      <Property
        label={label}
        icon={current.icon}
        prefix={prefix}
        color={current.color}
        isUnset={value === unset}
        after={after}
      >
        <span title={text ?? current.label} className="truncate">
          {text ?? current.label}
        </span>
        {current.hint && <span className="text-zinc-500">{current.hint}</span>}
      </Property>
      <Popover.Content
        placement="bottom start"
        offset={4}
        className={shapeVariants({
          shape: "md",
          className: "w-56 outline-none",
        })}
      >
        <div className="w-full p-1">
          <MenuHeading>{heading}</MenuHeading>
          {choices.map((choice) => (
            <GaiaButton
              key={choice.key}
              size="sm"
              variant="property"
              tone="bright"
              inset="tight"
              onPress={() => {
                onPick(choice.key);
                setIsOpen(false);
              }}
              className="h-8 w-full justify-start gap-2 text-sm font-normal"
            >
              <span className={cn("flex", choice.color ?? "text-zinc-500")}>
                {choice.icon}
              </span>
              {choice.inMenu ?? choice.label}
              {choice.hint && (
                <span className="text-zinc-500">{choice.hint}</span>
              )}
              {choice.key === value && (
                <Tick02Icon className="ml-auto size-4 text-zinc-400" />
              )}
            </GaiaButton>
          ))}
        </div>
      </Popover.Content>
    </Popover>
  );
}
