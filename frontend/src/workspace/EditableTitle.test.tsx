import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { EditableTitle } from './EditableTitle';

function setup(onRename = vi.fn().mockResolvedValue(undefined), canEdit = true) {
  render(<EditableTitle title="Old Name" canEdit={canEdit} onRename={onRename} />);
  return onRename;
}

describe('EditableTitle', () => {
  afterEach(() => vi.restoreAllMocks());

  test('shows the title and a rename affordance', () => {
    setup();
    expect(screen.getByText('Old Name')).toBeInTheDocument();
    expect(screen.getByTestId('bp-title-edit')).toBeInTheDocument();
  });

  test('no rename affordance while the project is still loading (canEdit=false)', () => {
    setup(vi.fn(), false);
    expect(screen.queryByTestId('bp-title-edit')).toBeNull();
  });

  test('editing + Enter commits exactly one rename with the trimmed value', async () => {
    const onRename = setup();
    fireEvent.click(screen.getByTestId('bp-title-edit'));
    const input = screen.getByTestId('bp-title-input');
    fireEvent.change(input, { target: { value: '  A Sharper Name  ' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(onRename).toHaveBeenCalledTimes(1));
    expect(onRename).toHaveBeenCalledWith('A Sharper Name');
    // input closes back to the heading (no lingering editor)
    await waitFor(() => expect(screen.queryByTestId('bp-title-input')).toBeNull());
  });

  test('a blank title is rejected — error shown, no rename call, stays editing', async () => {
    const onRename = setup();
    fireEvent.click(screen.getByTestId('bp-title-edit'));
    const input = screen.getByTestId('bp-title-input');
    fireEvent.change(input, { target: { value: '   ' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(onRename).not.toHaveBeenCalled();
    expect(screen.getByTestId('bp-title-input')).toBeInTheDocument();
  });

  test('an unchanged title just closes — no rename call', async () => {
    const onRename = setup();
    fireEvent.click(screen.getByTestId('bp-title-edit'));
    fireEvent.keyDown(screen.getByTestId('bp-title-input'), { key: 'Enter' });
    await waitFor(() => expect(screen.queryByTestId('bp-title-input')).toBeNull());
    expect(onRename).not.toHaveBeenCalled();
  });

  test('Escape cancels without renaming', async () => {
    const onRename = setup();
    fireEvent.click(screen.getByTestId('bp-title-edit'));
    const input = screen.getByTestId('bp-title-input');
    fireEvent.change(input, { target: { value: 'Discarded' } });
    fireEvent.keyDown(input, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByTestId('bp-title-input')).toBeNull());
    expect(onRename).not.toHaveBeenCalled();
    expect(screen.getByText('Old Name')).toBeInTheDocument();
  });

  test('a failed rename surfaces an error and keeps the editor open', async () => {
    const onRename = vi.fn().mockRejectedValue(new Error('boom'));
    setup(onRename);
    fireEvent.click(screen.getByTestId('bp-title-edit'));
    const input = screen.getByTestId('bp-title-input');
    fireEvent.change(input, { target: { value: 'New' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.getByTestId('bp-title-input')).toBeInTheDocument();
  });
});
