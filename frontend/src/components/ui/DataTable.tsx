import type { ReactNode } from "react";
import { ErrorCard } from "../terminal/QueryStates";
import { Loading } from "./States";

type ColumnHeader = string | { label: string; align?: "r" | "c" };

interface TableQuery {
  isPending?: boolean;
  isError: boolean;
  error: unknown;
  refetch: () => Promise<unknown>;
}

function QueryError({ query }: { query?: TableQuery }) {
  if (!query?.isError) return null;
  return <ErrorCard err={query.error} onRetry={() => void query.refetch()} />;
}

function TableBody<T>({
  headers,
  items,
  renderRow,
  wrapClassName,
}: {
  headers: ColumnHeader[];
  items: T[];
  renderRow: (item: T, index: number) => ReactNode;
  wrapClassName?: string;
}) {
  const table = (
    <table className="term-table">
      <thead>
        <tr>
          {headers.map((h, i) => {
            const col = typeof h === "string" ? { label: h } : h;
            return <th key={i} className={col.align}>{col.label}</th>;
          })}
        </tr>
      </thead>
      <tbody>{items.map(renderRow)}</tbody>
    </table>
  );
  return wrapClassName ? <div className={wrapClassName}>{table}</div> : table;
}

function EmptyTableState({ items, emptyText, query }: { items: unknown[] | undefined; emptyText?: string; query?: TableQuery }) {
  return (
    <>
      <QueryError query={query} />
      {items && emptyText ? <div className="mono muted">{emptyText}</div> : null}
    </>
  );
}

const isQueryLoading = (showLoading: boolean, query?: TableQuery) => Boolean(showLoading && query?.isPending);
const isEmptyItems = (items: unknown[] | undefined) => !items || items.length === 0;

/** Shared terminal table with optional query error/loading/empty state handling. */
export function DataTable<T>({
  headers,
  items,
  renderRow,
  emptyText,
  query,
  showLoading = false,
  wrapClassName,
}: {
  headers: ColumnHeader[];
  items: T[] | undefined;
  renderRow: (item: T, index: number) => ReactNode;
  emptyText?: string;
  query?: TableQuery;
  showLoading?: boolean;
  wrapClassName?: string;
}) {
  if (isQueryLoading(showLoading, query)) {
    return (
      <>
        <QueryError query={query} />
        <Loading />
      </>
    );
  }
  if (isEmptyItems(items)) {
    return <EmptyTableState items={items} emptyText={emptyText} query={query} />;
  }
  return (
    <>
      <QueryError query={query} />
      <TableBody headers={headers} items={items!} renderRow={renderRow} wrapClassName={wrapClassName} />
    </>
  );
}
