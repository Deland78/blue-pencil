/**
 * PersonaSegment (GW3.6 slice 2).
 *
 * The `✎ Editor · ✍ Writer · Both` segmented control that sets which persona a
 * composer turn is addressed to. It used to live inside the Composer; it now
 * sits beside "Ask for a read" (UAT 3), so the composer reclaims that width for
 * a taller text pane. Controlled: the parent owns `addressed` so submit, prefill
 * and @-mention routing all agree on one value. One option is always selected.
 */
import type { TableAddressed } from '../api';

interface PersonaOption {
  value: TableAddressed;
  label: string;
  mark: string;
}

const PERSONAS: readonly PersonaOption[] = [
  { value: 'editor', label: 'Editor', mark: '✎' },
  { value: 'writer', label: 'Writer', mark: '✍' },
  { value: 'both', label: 'Both', mark: '·' },
];

export interface PersonaSegmentProps {
  addressed: TableAddressed;
  onChange: (addressed: TableAddressed) => void;
  /** Extra class on the root (e.g. to position it within a control row). */
  className?: string;
}

export function PersonaSegment({ addressed, onChange, className }: PersonaSegmentProps) {
  return (
    <div
      className={`bp-persona-seg${className ? ` ${className}` : ''}`}
      role="group"
      aria-label="Address the table"
    >
      {PERSONAS.map((persona) => {
        const active = addressed === persona.value;
        return (
          <button
            key={persona.value}
            type="button"
            className={`bp-persona-btn${active ? ' bp-on' : ''}`}
            data-persona={persona.value}
            aria-pressed={active}
            onClick={() => onChange(persona.value)}
          >
            <span className="bp-persona-mark" aria-hidden="true">{persona.mark}</span>
            {persona.label}
          </button>
        );
      })}
    </div>
  );
}
