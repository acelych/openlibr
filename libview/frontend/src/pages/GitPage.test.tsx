import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { CommitDetail, HistoryResponse } from '../api/types';
import { GitPage } from './GitPage';
import {
  makeChange,
  makeCommit,
  mockMonitor,
  renderPage,
  setScrollY,
} from '../test/libraryTestHarness';

vi.mock('../hooks/useMonitor', () => ({ useMonitor: vi.fn() }));

beforeEach(() => {
  setScrollY(0);
  mockMonitor();
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('git version journey', () => {
  beforeEach(() => {
    vi.spyOn(api, 'history').mockImplementation(async (params) => {
      const offset = params.offset ?? 0;
      return {
        items: Array.from({ length: 30 }, (_value, index) =>
          makeCommit(offset + index + 1),
        ),
        total: 60,
        offset,
        limit: 30,
        head: 'hash-60',
      } satisfies HistoryResponse;
    });
    vi.spyOn(api, 'commit').mockImplementation(async (hash) => {
      const index = Number(hash.replace('hash-', ''));
      const commit = makeCommit(index);
      return {
        commit,
        changes: [makeChange()],
        patch: 'diff --git a/fact.jsonl b/fact.jsonl',
      } satisfies CommitDetail;
    });
  });

  it('starts on the full-width commit list without opening the first commit', async () => {
    renderPage(<GitPage />);

    expect(
      await screen.findByRole('table', { name: '提交记录' }),
    ).toBeVisible();
    expect(screen.queryByText('选择一个提交')).toBeNull();
    expect(api.commit).not.toHaveBeenCalled();
    expect(
      screen.getByRole('button', { name: '打开提交 c0000001' }),
    ).toBeVisible();
  });

  it('opens each commit reader at the top, restores list scroll, and labels the version link by destination', async () => {
    renderPage(<GitPage />);

    const commitButton = await screen.findByRole('button', {
      name: '打开提交 c0000002',
    });
    setScrollY(800);
    fireEvent.click(commitButton);
    await waitFor(() => expect(window.scrollTo).toHaveBeenCalledWith(0, 0));

    const reader = await screen.findByRole('region', { name: '提交阅读' });
    expect(
      screen
        .getByRole('link', { name: /在网络图中查看该版本/ })
        .getAttribute('href'),
    ).toBe('#/knowledge?version=hash-2&view=graph');

    fireEvent.click(await within(reader).findByRole('button', { name: 'hash-1' }));
    await waitFor(() =>
      expect(api.commit).toHaveBeenCalledWith('hash-1', expect.anything()),
    );
    expect(window.scrollTo).toHaveBeenCalledTimes(2);
    expect(window.scrollTo).toHaveBeenLastCalledWith(0, 0);

    fireEvent.click(screen.getByRole('button', { name: /返回提交列表/ }));
    await waitFor(() =>
      expect(window.scrollTo).toHaveBeenLastCalledWith(0, 800),
    );
  });

  it('opens a commit reader, returns to the same page, and follows the parent version', async () => {
    renderPage(<GitPage />);

    await screen.findByRole('table', { name: '提交记录' });
    fireEvent.click(screen.getByRole('button', { name: /下一页/ }));
    await screen.findByText('31–60 / 共 60');

    fireEvent.click(
      screen.getByRole('button', { name: '打开提交 c0000045' }),
    );

    const reader = await screen.findByRole('region', { name: '提交阅读' });
    await waitFor(() => expect(api.commit).toHaveBeenCalledWith('hash-45', expect.anything()));
    expect(within(reader).getByText('提交 45')).toBeVisible();
    expect(
      screen
        .getByRole('link', { name: /在网络图中查看该版本/ })
        .getAttribute('href'),
    ).toBe('#/knowledge?version=hash-45&view=graph');

    fireEvent.click(within(reader).getByRole('button', { name: 'hash-44' }));
    await waitFor(() => expect(api.commit).toHaveBeenCalledWith('hash-44', expect.anything()));
    expect(await within(reader).findByText('提交 44')).toBeVisible();

    fireEvent.click(
      screen.getByRole('button', { name: /返回提交列表/ }),
    );
    expect(await screen.findByText('31–60 / 共 60')).toBeVisible();
    expect(
      vi.mocked(api.history).mock.calls.map(([params]) => params.offset),
    ).toContain(30);
  });
});
