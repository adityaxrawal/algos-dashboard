import { useEffect, useRef } from "react";
import { isTypingTarget, nextTabIndex, subTabIndexForKey } from "./subTabKeys";

export interface SubTab<Id extends string = string> {
  id: Id;
  label: string;
  /** Small muted tag after the label, e.g. the F-key. */
  hint?: string;
}

interface SubTabsProps<Id extends string> {
  tabs: SubTab<Id>[];
  active: Id;
  onChange: (id: Id) => void;
  /** Digit keys 1..n switch tab (ignored while typing in a form control). Only one SubTabs should enable this at a time. */
  hotkeys?: boolean;
}

export function SubTabs<Id extends string>({ tabs, active, onChange, hotkeys = true }: SubTabsProps<Id>) {
  const ref = useRef<HTMLDivElement>(null);
  const tabsRef = useRef(tabs);
  const cbRef = useRef(onChange);
  tabsRef.current = tabs;
  cbRef.current = onChange;

  useEffect(() => {
    if (!hotkeys) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || isTypingTarget(document.activeElement as HTMLElement | null)) return;
      const i = subTabIndexForKey(e.key, tabsRef.current.length);
      if (i !== null) {
        e.preventDefault();
        cbRef.current(tabsRef.current[i].id);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [hotkeys]);

  const onTabKey = (e: React.KeyboardEvent, idx: number) => {
    const n = nextTabIndex(idx, e.key, tabs.length);
    if (n === null) return;
    e.preventDefault();
    onChange(tabs[n].id);
    ref.current?.querySelectorAll<HTMLButtonElement>("[role=tab]")[n]?.focus();
  };

  return (
    <div className="tab-bar subtabs" role="tablist" ref={ref}>
      {tabs.map((t, i) => (
        <button
          key={t.id}
          role="tab"
          aria-selected={t.id === active}
          tabIndex={t.id === active ? 0 : -1}
          className={`tab-btn${t.id === active ? " active" : ""}`}
          onClick={() => onChange(t.id)}
          onKeyDown={(e) => onTabKey(e, i)}
        >
          {hotkeys && <span className="subtab-n">{i + 1}</span>}
          {t.label}
          {t.hint && <span className="subtab-hint">{t.hint}</span>}
        </button>
      ))}
    </div>
  );
}
