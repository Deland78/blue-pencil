/**
 * CostMeter (GW3 Phase 2, Task 7) — the desk session's running spend.
 *
 * A labeled money pill in the top bar: `$0.0413`, gold ink. It is a LABELED
 * meter (the word "cost" + a `$` figure), so the gold hue is decoration, not the
 * signal — colourblind-safe. Fetches on mount (project-guarded, like
 * useGalleyDoc), and refetches whenever `refreshSignal` changes — WorkspacePage
 * bumps it after a turn SETTLES (completed OR failed — a failed leg still bills),
 * so the meter is EVENT-DRIVEN, never polled.
 *
 * Honesty about "no data yet" (the fix): the meter reads '—' before its FIRST
 * successful fetch — while loading, and if that first fetch fails — so it never
 * fabricates a `$0.00` before any figure is known. A real zero is shown as
 * `$0.00` only once a fetch SUCCEEDS with zero spend. After a good fetch a later
 * refresh FAILURE keeps the last known figure (spend is informational, never
 * blocking); a PROJECT SWITCH resets to '—' (never show project A's spend for B).
 */
import { useEffect, useState } from 'react';
import { fmtUsd, getTableCost } from '../api';

export interface CostMeterProps {
  projectId: string;
  /** Bumped by the parent to refetch (event-driven — after a settled turn). */
  refreshSignal?: number;
}

/**
 * Meter display: '—' until a figure is known (null), an honest `$0.00` at zero,
 * four decimals once billed. Zero keeps two decimals (a clean "nothing yet");
 * a billed figure uses the shared 4-decimal `fmtUsd`.
 */
function meterLabel(total: number | null): string {
  if (total === null) return '—';
  return total > 0 ? fmtUsd(total) : '$0.00';
}

export function CostMeter({ projectId, refreshSignal = 0 }: CostMeterProps): React.ReactElement {
  // Key by project so a switch REMOUNTS the meter: its figure resets to '—'
  // (loading) with no effect-driven setState — never show project A's spend for B.
  return <CostMeterInner key={projectId} projectId={projectId} refreshSignal={refreshSignal} />;
}

function CostMeterInner({ projectId, refreshSignal = 0 }: CostMeterProps): React.ReactElement {
  // null = no successful fetch yet (loading / first-fetch error) → '—'.
  const [total, setTotal] = useState<number | null>(null);

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const cost = await getTableCost(projectId);
        if (active) setTotal(cost.total_usd);
      } catch {
        // Non-critical: keep the last known figure (if any). A FIRST-fetch
        // failure leaves total null → '—' (no fabricated $0.00 before data).
      }
    })();
    return () => {
      active = false;
    };
  }, [projectId, refreshSignal]);

  const label = meterLabel(total);
  return (
    <span className="bp-costmeter" data-testid="bp-costmeter" aria-label={`Session cost ${label}`}>
      <span className="bp-costmeter-label" aria-hidden="true">cost</span>
      <span className="bp-costmeter-val">{label}</span>
    </span>
  );
}
