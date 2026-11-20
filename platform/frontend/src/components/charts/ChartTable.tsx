import type { ReactNode } from "react";

export interface TableColumn<Row> {
  header: string;
  cell: (row: Row) => ReactNode;
  numeric?: boolean;
}

interface ChartTableProps<Row> {
  caption: string;
  rows: readonly Row[];
  columns: readonly TableColumn<Row>[];
  rowKey: (row: Row, index: number) => string;
}

/** The same numbers as the chart, as a table: identity and values never depend on colour or hover. */
export function ChartTable<Row>({ caption, rows, columns, rowKey }: ChartTableProps<Row>) {
  if (rows.length === 0) return null;
  return (
    <details className="group text-sm">
      <summary className="cursor-pointer text-xs text-muted-foreground select-none hover:text-foreground max-sm:py-3 pointer-coarse:py-3">
        Show as table
      </summary>
      <div className="mt-2 max-h-72 overflow-auto rounded-md border border-border">
        <table className="w-full border-collapse text-left">
          <caption className="sr-only">{caption}</caption>
          <thead className="sticky top-0 bg-muted text-xs text-muted-foreground">
            <tr>
              {columns.map((c) => (
                <th
                  key={c.header}
                  scope="col"
                  className={
                    c.numeric ? "px-3 py-1.5 text-right font-medium" : "px-3 py-1.5 font-medium"
                  }
                >
                  {c.header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((row, i) => (
              <tr key={rowKey(row, i)}>
                {columns.map((c) => (
                  <td
                    key={c.header}
                    className={c.numeric ? "tabular px-3 py-1.5 text-right" : "px-3 py-1.5"}
                  >
                    {c.cell(row)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
