/**
 * CanonBookDoc (GW3 Phase 1, Task 5; GW 3.4 writer controls) — the canon, read
 * like a book, now editable by the writer.
 *
 * Approved facts grouped by entity (`browseCanon`): each entity a small-caps
 * heading, each fact a left-ruled line with its mono id and a quiet meta line
 * (weight · from-scene). GW 3.4 gives every row writer-held controls —
 * **Edit** (one-step supersede+approve underneath), **Retire** (confirm-gated,
 * no hard delete), and — when the parent wires `onCrosscheck` (PR 2) —
 * **Crosscheck** (fire the continuity gate scoped to this one fact against the
 * whole story; the result lands at the desk as a read-only slip) — plus a
 * header/empty "Add a fact" form. Every fact still carries a stable `data-pid`
 * (its fact id) + `data-doc="canon"` for the selection hook, so a row stays
 * quotable.
 *
 * Mutations are serialized: while ANY create/edit/retire is in flight the whole
 * surface locks (a single writer, one change at a time), so a second op can't
 * clobber the in-flight one's lock or double-submit.
 */
import { useCallback, useState } from 'react';
import {
  browseCanon,
  createCanonFact,
  updateCanonFact,
  retireCanonFact,
  errText,
  type CanonEntityGroup,
  type CanonFactBrief,
  type CanonImportance,
  type CreateCanonFactBody,
  type DedupeHintFact,
  type UpdateCanonFactBody,
} from '../api';
import { ENTITY_TYPE_OPTIONS, IMPORTANCE_OPTIONS, buildFactBody, entityLabel } from '../canonFormat';
import { useGalleyDoc } from './useGalleyDoc';

export interface CanonBookDocProps {
  projectId: string;
  /**
   * GW 3.4 PR 2 — fire a crosscheck for one fact against the whole story. When
   * present, every row grows a Crosscheck control; when absent, none renders (no
   * dead control). A fire-and-forget job submit (not a mutation) — the returned
   * promise, if any, is used ONLY to hold that row's brief busy state; the result
   * arrives at the desk as a `continuity` slip, not here.
   */
  onCrosscheck?: (factId: string) => void | Promise<void>;
}

/** The op in flight for a single row (drives that row's busy label). */
type RowOp = 'edit' | 'retire';

function entityHeading(group: CanonEntityGroup): string {
  const name = group.entity_name?.trim();
  if (name) return name;
  // Nameless entity (a place/object recorded only by type) still gets an honest
  // heading rather than a blank line.
  return group.entity_type ? group.entity_type.replace(/_/g, ' ') : 'Uncategorized';
}

function factMeta(fact: CanonFactBrief): string | null {
  const parts: string[] = [];
  if (fact.importance) parts.push(fact.importance);
  if (typeof fact.effective_from === 'number') parts.push(`from scene ${fact.effective_from}`);
  return parts.length ? parts.join(' · ') : null;
}

interface FactMetaFieldsProps {
  name: string;
  onName: (v: string) => void;
  importance: CanonImportance;
  onImportance: (v: CanonImportance) => void;
  fromScene: string;
  onFromScene: (v: string) => void;
  disabled: boolean;
}

/**
 * The entity-name / importance / from-scene trio shared verbatim by the edit and
 * add forms — one definition so the two forms never drift. (`entity_type` is NOT
 * here: it's create-only; an edit never re-types the entity.)
 */
function FactMetaFields({
  name,
  onName,
  importance,
  onImportance,
  fromScene,
  onFromScene,
  disabled,
}: FactMetaFieldsProps) {
  return (
    <>
      <input
        className="bp-canon-input"
        value={name}
        onChange={(e) => onName(e.target.value)}
        placeholder="Entity name (optional)"
        aria-label="Entity name"
        disabled={disabled}
      />
      <select
        className="bp-canon-select"
        value={importance}
        onChange={(e) => onImportance(e.target.value as CanonImportance)}
        aria-label="Importance"
        disabled={disabled}
      >
        {IMPORTANCE_OPTIONS.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
      <input
        className="bp-canon-select bp-canon-scene"
        type="number"
        min={0}
        step={1}
        value={fromScene}
        onChange={(e) => onFromScene(e.target.value)}
        placeholder="From scene"
        aria-label="From scene (optional)"
        disabled={disabled}
      />
    </>
  );
}

interface CanonFactRowProps {
  fact: CanonFactBrief;
  /** The entity's display name (from the group) — pre-fills the edit form. */
  entityName: string | null | undefined;
  /** This row's in-flight op (drives its busy label), or null. */
  busy: RowOp | null;
  /** True while ANY mutation is in flight — locks every row's controls. */
  locked: boolean;
  /** This row's sanitized server error, or null. */
  error: string | null;
  onSave: (factId: string, body: UpdateCanonFactBody) => void;
  onRetire: (factId: string) => void;
  /** Fire a crosscheck for this fact (PR 2). Undefined → no Crosscheck control. */
  onCrosscheck?: (factId: string) => void | Promise<void>;
}

/**
 * One fact line + its controls. Owns its own open/edit/confirm UI state (the
 * QueueCard split); the parent owns the in-flight lock + server error. When the
 * edit form or the retire confirm is open, the plain action cluster hides — so
 * there is never a second, ambiguous "Retire" on screen. All controls disable
 * while `locked` (any mutation in flight), even on other rows.
 */
function CanonFactRow({ fact, entityName, busy, locked, error, onSave, onRetire, onCrosscheck }: CanonFactRowProps) {
  const [editOpen, setEditOpen] = useState(false);
  const [retireOpen, setRetireOpen] = useState(false);
  // A crosscheck is a fire-and-forget job submit, NOT a mutation — so it rides a
  // lightweight per-row busy (its own local flag), never the parent's global
  // edit/retire lock/refetch machinery. The result lands at the desk, not here.
  const [crosschecking, setCrosschecking] = useState(false);
  const [text, setText] = useState(fact.text);
  const [name, setName] = useState(entityName ?? '');
  const [importance, setImportance] = useState<CanonImportance>(fact.importance ?? 'normal');
  const [fromScene, setFromScene] = useState(
    typeof fact.effective_from === 'number' ? String(fact.effective_from) : '',
  );

  const meta = factMeta(fact);

  const resetEdit = () => {
    setText(fact.text);
    setName(entityName ?? '');
    setImportance(fact.importance ?? 'normal');
    setFromScene(typeof fact.effective_from === 'number' ? String(fact.effective_from) : '');
  };

  const submitEdit = () => {
    if (locked) return;
    // NOTE: clearing a pre-filled name/from-scene to blank is a no-op, not a
    // removal — the backend supersede inherits the old value on omit (documented
    // on buildFactBody). Changing to a new value works normally.
    const body = buildFactBody(text, name, importance, fromScene);
    if (!body.text) return;
    onSave(fact.id, body);
  };

  const doCrosscheck = () => {
    if (!onCrosscheck || locked || crosschecking) return;
    setCrosschecking(true);
    // The fire may return void (a plain hand-off) or a promise (so we can hold
    // the busy label until the submit round-trips) — normalize either to a
    // promise and clear the busy flag when it settles.
    void Promise.resolve(onCrosscheck(fact.id)).finally(() => setCrosschecking(false));
  };

  return (
    <div className="bp-canon-fact" data-pid={fact.id} data-doc="canon">
      <span className="bp-canon-fid">{fact.id}</span>
      <span className="bp-canon-text">{fact.text}</span>
      {meta && <span className="bp-canon-meta">{meta}</span>}

      {error && (
        <p className="bp-canon-rowerror" role="alert">
          {error}
        </p>
      )}

      {!editOpen && !retireOpen && (
        <div className="bp-canon-actions">
          <button
            type="button"
            className="bp-canon-act"
            onClick={() => setEditOpen(true)}
            disabled={locked}
          >
            Edit
          </button>
          <button
            type="button"
            className="bp-canon-act bp-canon-act-danger"
            onClick={() => setRetireOpen(true)}
            disabled={locked}
          >
            Retire
          </button>
          {onCrosscheck && (
            <button
              type="button"
              className="bp-canon-act"
              onClick={doCrosscheck}
              disabled={locked || crosschecking}
              aria-busy={crosschecking}
            >
              {crosschecking ? 'Crosschecking…' : 'Crosscheck'}
            </button>
          )}
        </div>
      )}

      {editOpen && (
        <div className="bp-canon-edit">
          <textarea
            className="bp-canon-input"
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={2}
            aria-label="Fact text"
            disabled={locked}
          />
          <div className="bp-canon-edit-fields">
            <FactMetaFields
              name={name}
              onName={setName}
              importance={importance}
              onImportance={setImportance}
              fromScene={fromScene}
              onFromScene={setFromScene}
              disabled={locked}
            />
          </div>
          <div className="bp-canon-edit-actions">
            <button
              type="button"
              className="bp-canon-act bp-canon-act-primary"
              onClick={submitEdit}
              disabled={locked || !text.trim()}
              aria-busy={busy === 'edit'}
            >
              {busy === 'edit' ? 'Saving…' : 'Save'}
            </button>
            <button
              type="button"
              className="bp-canon-act"
              onClick={() => {
                setEditOpen(false);
                resetEdit();
              }}
              disabled={locked}
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {retireOpen && (
        <div className="bp-canon-confirm" role="group" aria-label="Confirm retire">
          <p className="bp-canon-confirm-copy">
            Retire this fact? <q>{fact.text}</q> leaves the canon and every future AI call.
          </p>
          <div className="bp-canon-edit-actions">
            <button
              type="button"
              className="bp-canon-act bp-canon-act-retire"
              onClick={() => onRetire(fact.id)}
              disabled={locked}
              aria-busy={busy === 'retire'}
            >
              {busy === 'retire' ? 'Retiring…' : 'Retire'}
            </button>
            <button
              type="button"
              className="bp-canon-act"
              onClick={() => setRetireOpen(false)}
              disabled={locked}
            >
              Keep
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

interface AddFactFormProps {
  /** True while this create is in flight (drives the Add button's busy label). */
  busy: boolean;
  /** True while ANY mutation is in flight — locks the form. */
  locked: boolean;
  error: string | null;
  onCreate: (body: CreateCanonFactBody) => void;
  onCancel: () => void;
}

/**
 * The "Add a fact" form — a writer-typed fact enters canon born-approved (no AI,
 * no queue). Rendered from the header when the book has facts and from the empty
 * state's CTA when it doesn't — one component, both entry points, no dead ends.
 * `entity_type` lives here (create only); an edit never re-types the entity.
 */
function AddFactForm({ busy, locked, error, onCreate, onCancel }: AddFactFormProps) {
  const [text, setText] = useState('');
  const [entityType, setEntityType] = useState('other');
  const [name, setName] = useState('');
  const [importance, setImportance] = useState<CanonImportance>('normal');
  const [fromScene, setFromScene] = useState('');

  const submit = () => {
    if (locked) return;
    const body = buildFactBody(text, name, importance, fromScene);
    if (!body.text) return;
    onCreate({ ...body, entity_type: entityType });
  };

  return (
    <div className="bp-canon-add" role="group" aria-label="Add a fact">
      <textarea
        className="bp-canon-input"
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={2}
        placeholder="A fact the story holds true…"
        aria-label="New fact text"
        disabled={locked}
      />
      <div className="bp-canon-edit-fields">
        <select
          className="bp-canon-select"
          value={entityType}
          onChange={(e) => setEntityType(e.target.value)}
          aria-label="Entity type"
          disabled={locked}
        >
          {ENTITY_TYPE_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        <FactMetaFields
          name={name}
          onName={setName}
          importance={importance}
          onImportance={setImportance}
          fromScene={fromScene}
          onFromScene={setFromScene}
          disabled={locked}
        />
      </div>
      {error && (
        <p className="bp-canon-rowerror" role="alert">
          {error}
        </p>
      )}
      <div className="bp-canon-edit-actions">
        <button
          type="button"
          className="bp-canon-act bp-canon-act-primary"
          onClick={submit}
          disabled={locked || !text.trim()}
          aria-busy={busy}
        >
          {busy ? 'Adding…' : 'Add fact'}
        </button>
        <button type="button" className="bp-canon-act" onClick={onCancel} disabled={locked}>
          Cancel
        </button>
      </div>
    </div>
  );
}

/**
 * The non-blocking "Similar to" note after a create — the writer's fact always
 * lands; this just flags a near-duplicate so they can Retire it if they meant to
 * (§8: the hint may point at a DIFFERENT entity, so it shows the hinted fact's
 * own name). Dismissible; never a gate.
 */
function DedupeNote({ hint, onDismiss }: { hint: DedupeHintFact; onDismiss: () => void }) {
  return (
    <div className="bp-canon-dupe" role="note" data-testid="bp-canon-dupe">
      <span className="bp-canon-dupe-body">
        Similar to: <b>{entityLabel(hint.entity_name, hint.entity_type ?? 'other')}</b> — {hint.text}
      </span>
      <button
        type="button"
        className="bp-canon-dupe-x"
        onClick={onDismiss}
        aria-label="Dismiss similar-fact note"
      >
        ×
      </button>
    </div>
  );
}

export function CanonBookDoc({ projectId, onCrosscheck }: CanonBookDocProps) {
  // Per-request project guard (Group A): a slow browseCanon(A) can never commit
  // into project B after a switch.
  const { data: browse, loading, error, retry, refetch } = useGalleyDoc(projectId, browseCanon);

  // The parent owns the in-flight lock and each row's sanitized server error. A
  // single writer changes one thing at a time, so `busy` (a row op) and
  // `addBusy` (a create) together form ONE global lock — while either is set the
  // whole surface disables, so a second op can't clobber the lock mid-flight.
  const [busy, setBusy] = useState<{ id: string; op: RowOp } | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});

  // The add-a-fact flow (one operation, two entry points: header + empty CTA).
  const [addOpen, setAddOpen] = useState(false);
  const [addBusy, setAddBusy] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const [addHint, setAddHint] = useState<DedupeHintFact | null>(null);

  const anyMutating = busy !== null || addBusy;

  const clearRowError = useCallback((factId: string) => {
    setErrors((e) => {
      if (!(factId in e)) return e;
      const next = { ...e };
      delete next[factId];
      return next;
    });
  }, []);

  const runMutation = useCallback(
    async (factId: string, op: RowOp, call: () => Promise<unknown>) => {
      setBusy({ id: factId, op });
      clearRowError(factId);
      try {
        await call();
        refetch();
      } catch (err) {
        setErrors((e) => ({ ...e, [factId]: errText(err) }));
      } finally {
        setBusy(null);
      }
    },
    [clearRowError, refetch],
  );

  const handleSave = useCallback(
    (factId: string, body: UpdateCanonFactBody) =>
      void runMutation(factId, 'edit', () => updateCanonFact(projectId, factId, body)),
    [projectId, runMutation],
  );
  const handleRetire = useCallback(
    (factId: string) => void runMutation(factId, 'retire', () => retireCanonFact(projectId, factId)),
    [projectId, runMutation],
  );

  const handleCreate = useCallback(
    async (body: CreateCanonFactBody) => {
      setAddBusy(true);
      setAddError(null);
      try {
        const created = await createCanonFact(projectId, body);
        // The fact always landed; surface any near-duplicate as a non-blocking
        // note, then close the form and resync the list.
        setAddHint(created.dedupe_hint_fact ?? null);
        setAddOpen(false);
        refetch();
      } catch (err) {
        setAddError(errText(err)); // keep the form open + populated on failure
      } finally {
        setAddBusy(false);
      }
    },
    [projectId, refetch],
  );

  const openAdd = useCallback(() => {
    setAddError(null);
    setAddHint(null);
    setAddOpen(true);
  }, []);
  const cancelAdd = useCallback(() => {
    setAddOpen(false);
    setAddError(null);
  }, []);

  if (loading) {
    return (
      <article className="bp-paper bp-galley-paper" data-doc="canon">
        <div className="bp-galley-skel" data-testid="bp-canon-loading" aria-busy="true">
          <span className="bp-skel-line bp-w-40" />
          <span className="bp-skel-line bp-w-80" />
          <span className="bp-skel-line bp-w-60" />
        </div>
      </article>
    );
  }

  if (error) {
    return (
      <article className="bp-paper bp-galley-paper" data-doc="canon">
        <div className="bp-galley-docerror" role="alert" data-testid="bp-canon-error">
          <p className="bp-galley-docerror-lead">The canon book wouldn't load.</p>
          <p className="bp-detail">{error}</p>
          <button type="button" className="bp-ms-linkbtn" onClick={retry}>
            Try again
          </button>
        </div>
      </article>
    );
  }

  const groups = browse?.groups ?? [];
  const isEmpty = groups.length === 0;
  const approvedCount = browse?.approved_count ?? 0;

  return (
    <article className="bp-paper bp-galley-paper bp-canon-doc" data-doc="canon">
      <header className="bp-ms-head bp-canon-head">
        <div className="bp-canon-head-main">
          <div className="bp-kicker">
            Canon book · {approvedCount} {approvedCount === 1 ? 'approved fact' : 'approved facts'}
          </div>
          <h1>The Canon</h1>
        </div>
        {!isEmpty && !addOpen && (
          <button type="button" className="bp-canon-act bp-canon-add-btn" onClick={openAdd}>
            + Add a fact
          </button>
        )}
      </header>

      {addHint && <DedupeNote hint={addHint} onDismiss={() => setAddHint(null)} />}

      {addOpen && (
        <AddFactForm
          busy={addBusy}
          locked={anyMutating}
          error={addError}
          onCreate={handleCreate}
          onCancel={cancelAdd}
        />
      )}

      {isEmpty && !addOpen && (
        <div className="bp-galley-empty" data-testid="bp-canon-empty">
          <span className="bp-galley-empty-big">The canon book is empty</span>
          <p>The canon book is empty — add your first fact, or let the table propose them.</p>
          <button type="button" className="bp-canon-act bp-canon-act-primary" onClick={openAdd}>
            Add a fact
          </button>
        </div>
      )}

      {groups.map((group, gi) => (
        <div className="bp-canon-group" key={group.entity_slug || group.entity_name || gi}>
          <div className="bp-canon-entity">{entityHeading(group)}</div>
          {group.facts.map((fact) => (
            <CanonFactRow
              key={fact.id}
              fact={fact}
              entityName={group.entity_name}
              busy={busy?.id === fact.id ? busy.op : null}
              locked={anyMutating}
              error={errors[fact.id] ?? null}
              onSave={handleSave}
              onRetire={handleRetire}
              onCrosscheck={onCrosscheck}
            />
          ))}
        </div>
      ))}
    </article>
  );
}
