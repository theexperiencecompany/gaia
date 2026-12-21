"use client";

import { Table } from "@heroui/react";
import type { ReactNode } from "react";
import { tableVariants } from "@/components/shared/controlVariants";

export interface ComparisonColumn {
  key: string;
  label: ReactNode;
  /** Applied to the <Table.Column> header cell */
  headerClassName?: string;
  /** Applied to each <Table.Cell> in this column */
  cellClassName?: string;
}

interface Props {
  readonly columns: ComparisonColumn[];
  readonly rows: readonly { readonly [key: string]: ReactNode }[];
  readonly ariaLabel?: string;
}

export default function ComparisonTable({ columns, rows, ariaLabel }: Props) {
  return (
    <Table
      className={tableVariants({
        surface: "plain",
        className: "overflow-hidden rounded-3xl bg-zinc-800",
      })}
    >
      <Table.Content
        aria-label={ariaLabel ?? "Feature comparison"}
        className="min-w-full border-collapse"
      >
        <Table.Header className="[&>tr]:border-b [&>tr]:border-zinc-700">
          {columns.map((col, index) => (
            <Table.Column
              key={col.key}
              id={col.key}
              isRowHeader={index === 0}
              className={`bg-zinc-800 text-sm font-medium ${col.headerClassName ?? ""}`}
            >
              {col.label}
            </Table.Column>
          ))}
        </Table.Header>
        <Table.Body>
          {rows.map((row, rowIndex) => {
            const firstCell = row[columns[0]?.key ?? ""];
            const rowId =
              typeof firstCell === "string" || typeof firstCell === "number"
                ? String(firstCell)
                : String(rowIndex);
            return (
              <Table.Row
                key={rowId}
                id={rowId}
                className="border-b border-zinc-700/50 transition-colors hover:bg-white/[0.02]"
              >
                {columns.map((col) => (
                  <Table.Cell
                    key={col.key}
                    className={`px-4 py-4 text-sm ${col.cellClassName ?? ""}`}
                  >
                    {row[col.key] ?? ""}
                  </Table.Cell>
                ))}
              </Table.Row>
            );
          })}
        </Table.Body>
      </Table.Content>
    </Table>
  );
}
