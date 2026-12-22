"use client";

import { Popover } from "@heroui/react";
import { Tick02Icon } from "@icons";
import { createContext, type ReactNode, useContext, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { cn } from "@/lib/utils";

/** Whether a property's name shows beside it, or only in what it opens. */
export type PropertyNames = "hidden" | "shown";
export const PropertyNamesContext = createContext<PropertyNames>("hidden");

interface PropertyProps {
  /** Its name: the column when names show, otherwise for hover and screen readers. */
  label: string;
  icon: ReactNode;
  children: ReactNode;
  /** The word that makes the value a phrase while its name is hidden: "Uses", "Sends to". */
  prefix?: string;
  /** Nothing is set, so it reads quieter than a value. */
  isUnset?: boolean;
  /** A colour that means something, on the icon and the value alike. */
  color?: string;
  after?: ReactNode;
}

const ROW = "-mx-2 w-[calc(100%+1rem)] min-w-0 gap-3 text-sm leading-5";

function Contents({
  label,
  icon,
  children,
  prefix,
  isUnset = false,
  color,
  after,
}: PropertyProps) {
  const hasNames = useContext(PropertyNamesContext) === "shown";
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
      {hasNames && (
        <span className="w-16 shrink-0 text-left font-normal text-zinc-500">
          {label}
        </span>
      )}
      <span
        className={cn(
          "flex min-w-0 items-center gap-1.5 text-left font-normal",
          value,
        )}
      >
        {prefix && !hasNames && (
          <span className="shrink-0 text-zinc-500">{prefix}</span>
        )}
        {children}
      </span>
      {after}
    </>
  );
}

/** One property as a row you can press: icon, value, and its name if names show. */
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

/** The same row where there is nothing to press, or the control is its value. */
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
  /** The label where its property is already named beside it. */
  short?: string;
  /** Its colour, when the choice has one. */
  color?: string;
}

/** A property set from a short list. */
export function PickProperty<Key extends string>({
  label,
  prefix,
  choices,
  value,
  unset,
  onPick,
}: {
  label: string;
  prefix?: string;
  choices: Choice<Key>[];
  value: Key;
  /** The choice that means nothing is set. */
  unset?: Key;
  onPick: (key: Key) => void;
}) {
  const [isOpen, setIsOpen] = useState(false);
  const hasNames = useContext(PropertyNamesContext) === "shown";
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
      >
        <span className="truncate">
          {hasNames ? (current.short ?? current.label) : current.label}
        </span>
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
          <MenuHeading>{label}</MenuHeading>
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
              {choice.short ?? choice.label}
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
