"use client";

import { Table } from "@heroui/react";
import type { ReactNode } from "react";
import {
  fillVariants,
  hairlineVariants,
  tableVariants,
} from "@/components/shared/controlVariants";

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
        className: fillVariants({
          fill: "card",
          className: "overflow-hidden rounded-3xl",
        }),
      })}
    >
      <Table.Content
        aria-label={ariaLabel ?? "Feature comparison"}
        className="min-w-full border-collapse"
      >
        <Table.Header>
          {columns.map((col, index) => (
            <Table.Column
              key={col.key}
              id={col.key}
              isRowHeader={index === 0}
              className={fillVariants({
                fill: "tint",
                className: hairlineVariants({
                  side: "bottom",
                  tone: "strong",
                  className: `text-sm font-medium ${col.headerClassName ?? ""}`,
                }),
              })}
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
                className={hairlineVariants({
                  side: "bottom",
                  tone: "strong",
                  className: fillVariants({
                    hoverFill: "tint",
                    className: "transition-colors",
                  }),
                })}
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
