import type { TrialPreview } from "../../api/v1";
import { describeTrialPreview } from "../../utils/researchNotice";

const NOTICE_CLS: Record<string, string> = { crit: "neg", warn: "amber" };

/** Hold-out lock / trial-count line above the RUN button (frontend plan PRC-1, PRC-2). */
export function ResearchNotice({ preview }: { preview: TrialPreview | undefined }) {
  const n = describeTrialPreview(preview);
  if (!n) return null;
  const cls = NOTICE_CLS[n.tone] ?? "muted";
  return (
    <div className={`mono fs-chrome ${cls}`} role={n.tone === "crit" ? "alert" : "status"} data-testid="research-notice">
      {n.text}
    </div>
  );
}
