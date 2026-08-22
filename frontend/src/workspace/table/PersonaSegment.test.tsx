import { describe, it, expect, vi } from 'vitest';
import { useState } from 'react';
import { render, screen, fireEvent } from '@testing-library/react';

import { PersonaSegment } from './PersonaSegment';
import type { TableAddressed } from '../api';

/** Controlled harness so a click reflects back into the selected state. */
function Harness({ start = 'editor', onChange }: { start?: TableAddressed; onChange?: (a: TableAddressed) => void }) {
  const [addressed, setAddressed] = useState<TableAddressed>(start);
  return (
    <PersonaSegment
      addressed={addressed}
      onChange={(a) => {
        onChange?.(a);
        setAddressed(a);
      }}
    />
  );
}

describe('PersonaSegment (GW3.6 slice 2 — the moved ✎/✍/· control)', () => {
  it('renders the three personas with Editor selected by default', () => {
    render(<Harness />);
    expect(screen.getByRole('button', { name: /editor/i })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: /writer/i })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('button', { name: /both/i })).toHaveAttribute('aria-pressed', 'false');
  });

  it('selecting a persona fires onChange and moves the selection', () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: /writer/i }));
    expect(onChange).toHaveBeenCalledWith('writer');
    expect(screen.getByRole('button', { name: /writer/i })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: /editor/i })).toHaveAttribute('aria-pressed', 'false');
  });

  it('exposes an addressable group label and an extra className hook', () => {
    render(
      <PersonaSegment addressed="both" onChange={() => {}} className="bp-askread-persona" />,
    );
    const group = screen.getByRole('group', { name: /address the table/i });
    expect(group).toHaveClass('bp-persona-seg', 'bp-askread-persona');
    expect(screen.getByRole('button', { name: /both/i })).toHaveAttribute('aria-pressed', 'true');
  });
});
