import { useCallback, useEffect, useState } from "react";

/** A string filter persisted in the URL query (`?key=value`) so views are shareable and survive reloads. */
export function useUrlState(key: string, initial = ""): [string, (v: string) => void] {
  const read = () => new URLSearchParams(window.location.search).get(key) ?? initial;
  const [value, setValue] = useState(read);
  const set = useCallback(
    (v: string) => {
      setValue(v);
      const url = new URL(window.location.href);
      if (v && v !== initial) url.searchParams.set(key, v);
      else url.searchParams.delete(key);
      window.history.replaceState(null, "", url);
    },
    [key, initial],
  );
  useEffect(() => {
    const onPop = () => setValue(read());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return [value, set];
}
