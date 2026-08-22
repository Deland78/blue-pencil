/**
 * StudioPage (Phase 5, Task V8 — voice-studio plan §5/§6.3).
 *
 * The global Studio surface at `/studio`, replacing legacy Calibration (FDD §1).
 * The workshop behind the writing desk: the house style the editor reads by
 * (Rules & Examples), which model runs each step (Models), and the receipt for
 * every AI call (Ledger). Not project-scoped — model policy and the ledger are
 * workshop-wide.
 *
 * Lives in the Blue Pencil design language (`.bp-root` on the ink desk), NOT the
 * legacy Tailwind-slate look. A quiet three-way panel switcher up top; each
 * panel owns its own empty/loading/error states.
 */
import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { RulesPanel } from './RulesPanel';
import { ModelsPanel } from './ModelsPanel';
import { LedgerPanel } from './LedgerPanel';
import { APP_VERSION } from '../version';
import '../workspace/theme.css';
import './studio.css';

type PanelKey = 'rules' | 'models' | 'ledger';

const TABS: { key: PanelKey; label: string; note: string }[] = [
  { key: 'rules', label: 'Rules & Examples', note: 'the house style' },
  { key: 'models', label: 'Models', note: 'who runs each step' },
  { key: 'ledger', label: 'Trace Ledger', note: 'every AI call' },
];

export function StudioPage() {
  const [panel, setPanel] = useState<PanelKey>('rules');
  const navigate = useNavigate();

  // "← The desk" returns to wherever the writer opened Studio from — the Table
  // view (/write/:id) or the Library (/) — via the history stack, so a single
  // handler is correct for both entry points (GW3.6 slice 7; the old static
  // `to="/"` always dumped Table-view users at the Library). A direct load /
  // refresh of /studio has no in-app history to pop, so fall back to the Library.
  const goBack = () => {
    if (window.history.length > 1) navigate(-1);
    else navigate('/');
  };

  return (
    <div className="bp-root">
      <header className="bp-topbar">
        <Link to="/" className="bp-wordmark">
          Ghost&nbsp;Writer <span className="bp-tick">{APP_VERSION}</span>
        </Link>
        <span className="bp-crumb">
          / <b>Config</b>
        </span>
        <span className="bp-spacer" />
        <button
          type="button"
          className="bp-toplink bp-toplink-btn"
          data-testid="bp-studio-back"
          onClick={goBack}
        >
          ← The desk
        </button>
      </header>

      <div className="bp-stage">
        <main className="bp-studio">
          <div className="bp-studio-wrap">
            <nav className="bp-studio-tabs" aria-label="Studio sections">
              {TABS.map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  className={`bp-studio-tab${panel === tab.key ? ' bp-studio-tab-on' : ''}`}
                  data-testid={`bp-studio-tab-${tab.key}`}
                  onClick={() => setPanel(tab.key)}
                  aria-pressed={panel === tab.key}
                >
                  <span className="bp-studio-tab-label">{tab.label}</span>
                  <span className="bp-studio-tab-note">{tab.note}</span>
                </button>
              ))}
            </nav>

            {panel === 'rules' && <RulesPanel />}
            {panel === 'models' && <ModelsPanel />}
            {panel === 'ledger' && <LedgerPanel />}
          </div>
        </main>
      </div>
    </div>
  );
}

export default StudioPage;
