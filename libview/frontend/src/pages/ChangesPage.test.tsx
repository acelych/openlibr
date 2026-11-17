import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import { ChangesPage } from './ChangesPage';
import {
  changesResponse,
  mockMonitor,
  renderPage,
} from '../test/libraryTestHarness';

vi.mock('../hooks/useMonitor', () => ({ useMonitor: vi.fn() }));

afterEach(() => {
  vi.restoreAllMocks();
});

describe('changes toolbar journey', () => {
  it('keeps one compact toolbar and expands field differences in place', async () => {
    mockMonitor();
    vi.spyOn(api, 'changes').mockImplementation(async (params) =>
      changesResponse(params.basis, params.kind ?? null),
    );

    renderPage(<ChangesPage />);

    await screen.findByText('事实甲');
    expect(screen.getByRole('region', { name: '比较工具栏' })).toBeVisible();
    expect(screen.queryByText('比较视图')).toBeNull();
    expect(screen.getByText('本轮已确认修改，尚未提交 Git。')).toBeVisible();
    const card = screen.getByText('事实甲').closest('details');
    expect(card).not.toBeNull();
    expect(card?.open).toBe(false);

    fireEvent.click(screen.getByText('事实甲'));
    expect(card?.open).toBe(true);
    expect(await screen.findByText('旧提示')).toBeVisible();
    expect(screen.getByText('新提示')).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: '工作区差异' }));
    await waitFor(() =>
      expect(api.changes).toHaveBeenCalledWith(
        expect.objectContaining({ basis: 'working' }),
        expect.anything(),
      ),
    );
    expect(
      await screen.findByText('相对 Git HEAD 的工作区差异，不归因于本轮。'),
    ).toBeVisible();

    fireEvent.change(screen.getByLabelText(/类型/), {
      target: { value: 'tag' },
    });
    await waitFor(() =>
      expect(api.changes).toHaveBeenCalledWith(
        expect.objectContaining({ basis: 'working', kind: 'tag' }),
        expect.anything(),
      ),
    );
  });
});
