import type { ReactNode } from "react";

/** The first columns say what a table is about; more of them have no room. */
const COLUMNS = 3;

/** The top of a sheet, fading out where there is more. */
function Sheet({ children }: { children: ReactNode }) {
  return (
    <div className="h-full overflow-hidden mask-b-from-60% px-3 py-2.5 text-xs leading-4">
      {children}
    </div>
  );
}

function FirstRows({ text }: { text: string }) {
  const rows = text.split("\n").map((line, at) => ({
    at,
    cells: line.split("\t", COLUMNS).map((cell, column) => ({ cell, column })),
  }));
  return (
    <Sheet>
      <table>
        <tbody>
          {rows.map(({ at, cells }) => (
            <tr
              key={at}
              className={at === 0 ? "font-medium text-ink" : "text-ink-body"}
            >
              {cells.map(({ cell, column }) => (
                <td
                  key={column}
                  className="max-w-12 truncate pr-2 pb-1 first:max-w-20 last:pr-0"
                >
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </Sheet>
  );
}

/** How a file begins: its first words, or the first rows of a table, whose cells are apart by tabs. */
export function FirstWords({ text }: { text: string }) {
  if (text.includes("\t")) return <FirstRows text={text} />;
  return (
    <Sheet>
      <p dir="auto" className="whitespace-pre-line text-ink-body wrap-anywhere">
        {text}
      </p>
    </Sheet>
  );
}
