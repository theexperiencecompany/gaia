"use client";

import { Tooltip } from "@heroui/react";
import { ArrowDown01Icon, ArrowRight01Icon } from "@icons";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { MetaChip } from "../../MetaChip";
import { realTaskHref } from "../realPaths";
import type { ParityRow } from "../realTypes";
import {
  fieldLabel,
  formatValue,
  KIND_LABEL,
  rowTitle,
  STATUS_LABEL,
  STATUS_TONE,
  sortedFields,
} from "./parityModel";

/** A value that may be cut short by its column, with the whole of it on hover. */
function Clamped({ text, lines }: { text: string; lines: 1 | 3 }) {
  return (
    <Tooltip delay={200}>
      <Tooltip.Trigger
        render={(props) => (
          <span
            {...props}
            className={
              lines === 1
                ? "block min-w-0 truncate"
                : "block min-w-0 line-clamp-3 whitespace-pre-line break-words"
            }
          />
        )}
      >
        {text}
      </Tooltip.Trigger>
      <Tooltip.Content placement="top" className="max-w-96 whitespace-pre-line">
        {text}
      </Tooltip.Content>
    </Tooltip>
  );
}

function FieldTable({ row }: { row: ParityRow }) {
  return (
    <div className="space-y-px pb-3 pl-9 pr-2">
      {sortedFields(row).map(([name, field]) => (
        <div
          key={name}
          className="grid grid-cols-[6.5rem_1fr_1fr_4.5rem] items-start gap-3 py-1.5 text-[13px] leading-5"
        >
          <span className="text-zinc-500">{fieldLabel(name)}</span>
          <div className="min-w-0 text-zinc-400">
            <Clamped text={formatValue(field.old)} lines={3} />
          </div>
          <div className="min-w-0 text-zinc-200">
            <Clamped text={formatValue(field.new)} lines={3} />
            {field.note && (
              <p className="mt-0.5 text-xs text-zinc-500">{field.note}</p>
            )}
          </div>
          <span>
            <MetaChip tone={STATUS_TONE[field.status]}>
              {STATUS_LABEL[field.status]}
            </MetaChip>
          </span>
        </div>
      ))}
      {row.notes?.map((note) => (
        <p key={note} className="pt-1.5 text-[13px] leading-5 text-zinc-400">
          {note}
        </p>
      ))}
    </div>
  );
}

/** One source to-do or workflow: its name and verdict, and on expand every field before and after. */
export default function ParityRowItem({
  row,
  userIndex,
}: {
  row: ParityRow;
  userIndex: number;
}) {
  const [isOpen, setIsOpen] = useState(false);
  const title = rowTitle(row);
  const Chevron = isOpen ? ArrowDown01Icon : ArrowRight01Icon;
  return (
    <li>
      <div className="flex items-center gap-1">
        <GaiaButton
          variant="row"
          shape="md"
          inset="none"
          aria-expanded={isOpen}
          aria-label={`${title}, ${STATUS_LABEL[row.status]}`}
          onPress={() => setIsOpen((open) => !open)}
          className="h-auto min-w-0 flex-1 justify-start px-2 py-2"
        >
          <span className="flex min-w-0 flex-1 items-center gap-3 text-left">
            <Chevron className="size-4 shrink-0 text-zinc-500" />
            <span className="w-16 shrink-0 text-[13px] text-zinc-500">
              {KIND_LABEL[row.source_kind]}
            </span>
            <span className="min-w-0 flex-1 text-[15px] leading-6 text-zinc-100">
              <Clamped text={title} lines={1} />
            </span>
            <MetaChip tone={STATUS_TONE[row.status]}>
              {STATUS_LABEL[row.status]}
            </MetaChip>
          </span>
        </GaiaButton>
        <LinkButton
          href={realTaskHref(userIndex, row.task_id)}
          size="sm"
          variant="quiet"
          tone="muted"
          hoverTone="bright"
        >
          Open task
        </LinkButton>
      </div>
      {isOpen && <FieldTable row={row} />}
    </li>
  );
}
