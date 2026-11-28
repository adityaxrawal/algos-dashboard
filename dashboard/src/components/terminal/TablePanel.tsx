import type { ReactNode } from "react";

export type TableColumn = string | { label: string; align?: "r" | "c" };

export function TableHead({ columns }: { columns: TableColumn[] }) {
  return (
    <thead>
      <tr>
        {columns.map((col, idx) => {
          const item = typeof col === "string" ? { label: col } : col;
          return (
            <th key={idx} className={item.align}>
              {item.label}
            </th>
          );
        })}
      </tr>
    </thead>
  );
}

interface TablePanelProps {
  title: ReactNode;
  headerRight?: ReactNode;
  columns?: TableColumn[];
  children: ReactNode;
}

/**
 * A panel whose table fills the panel body (flex:1 + internal scroll + sticky
 * header). It stretches to its grid cell — never a fixed pixel height.
 */
export function TablePanel({ title, headerRight, columns, children }: TablePanelProps) {
  return (
    <div className="panel">
      <div className="panel-head">
        <span>{title}</span>
        {headerRight}
      </div>
      <div className="table-wrap">
        <table className="term-table">
          {columns && <TableHead columns={columns} />}
          {children}
        </table>
      </div>
    </div>
  );
}
