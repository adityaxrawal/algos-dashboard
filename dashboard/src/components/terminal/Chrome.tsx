import { useEffect, useRef } from "react";
import { IndexStrip } from "./IndexStrip";
import { LiveBanner } from "./LiveBanner";
import { NavBar } from "./NavBar";
import { TopBar } from "./TopBar";

/** Stacked top chrome (live banner · trading strip · index strip). Publishes its height as --chrome-h for the fixed mobile rail. */
export function Chrome() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const apply = () => document.documentElement.style.setProperty("--chrome-h", `${el.offsetHeight}px`);
    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return (
    <div className="term-chrome" ref={ref}>
      <LiveBanner />
      <TopBar />
      <IndexStrip />
      <NavBar />
    </div>
  );
}
