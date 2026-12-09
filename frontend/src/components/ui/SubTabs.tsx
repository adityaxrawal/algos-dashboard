import { useEffect, useRef } from "react";
import { isTypingTarget, nextTabIndex, subTabIndexForKey } from "./subTabKeys";

interface SubTab<Id extends string = string> {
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

function hasModifierKey(e: KeyboardEvent): boolean {
  return e.metaKey || e.ctrlKey || e.altKey;
}

function SubTabHint({ hint }: { hint?: string }) {
  return hint ? <span className="subtab-hint">{hint}</span> : null;
}

function SubTabIndex({ hotkeys, index }: { hotkeys: boolean; index: number }) {
  return hotkeys ? <span className="subtab-n">{index + 1}</span> : null;
}

function SubTabButton<Id extends string>({
  tab,
  index,
  selected,
  hotkeys,
  onSelect,
  onKeyDown,
}: {
  tab: SubTab<Id>;
  index: number;
  selected: boolean;
  hotkeys: boolean;
  onSelect: () => void;
  onKeyDown: (e: React.KeyboardEvent) => void;
}) {
  const [cls, tabIndex] = selected ? ["tab-btn active", 0] : ["tab-btn", -1];
  return (
    <button
      role="tab"
      aria-selected={selected}
      tabIndex={tabIndex}
      className={cls}
      onClick={onSelect}
      onKeyDown={onKeyDown}
    >
      <SubTabIndex hotkeys={hotkeys} index={index} />
      {tab.label}
      <SubTabHint hint={tab.hint} />
    </button>
  );
}

export function SubTabs<Id extends string>({ tabs, active, onChange, hotkeys = true }: SubTabsProps<Id>) {
  const ref = useRef<HTMLDivElement>(null);
  const tabsRef = useRef(tabs);
  const cbRef = useRef(onChange);
  // Keep the "latest value" refs fresh after commit (not during render, which React may replay or discard).
  useEffect(() => {
    tabsRef.current = tabs;
    cbRef.current = onChange;
  });

  useEffect(() => {
    if (!hotkeys) return;
    const onKey = (e: KeyboardEvent) => {
      if (hasModifierKey(e) || isTypingTarget(document.activeElement as HTMLElement | null)) return;
      const i = subTabIndexForKey(e.key, tabsRef.current.length);
      if (i === null) return;
      e.preventDefault();
      cbRef.current(tabsRef.current[i].id);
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
        <SubTabButton
          key={t.id}
          tab={t}
          index={i}
          selected={t.id === active}
          hotkeys={hotkeys}
          onSelect={() => onChange(t.id)}
          onKeyDown={(e) => onTabKey(e, i)}
        />
      ))}
    </div>
  );
}
