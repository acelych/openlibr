import type {
  Elapsed,
  LivenessStatus,
  Run,
} from '../api/types';
import { isRunInFlight } from './status';

const emptyElapsed: Elapsed = { state: null, action: null, item: null };

function finiteSeconds(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? Math.max(0, value) : null;
}

function parseSeconds(value: string | null | undefined): number | null {
  if (!value) {
    return null;
  }
  const milliseconds = Date.parse(value);
  if (!Number.isFinite(milliseconds)) {
    return null;
  }
  return milliseconds / 1000;
}

function duration(start: number | null, end: number | null): number | null {
  if (start === null || end === null) {
    return null;
  }
  return Math.max(0, end - start);
}

export function normalizeElapsed(value: unknown): Elapsed {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    return { ...emptyElapsed };
  }
  const record = value as Record<string, unknown>;
  return {
    state: finiteSeconds(record.state),
    action: finiteSeconds(record.action),
    item: finiteSeconds(record.item),
  };
}

export function computeElapsed(
  run: Run,
  livenessStatus: LivenessStatus,
  observedAt: string | null | undefined,
): Elapsed {
  const current = run.current;
  const stored = normalizeElapsed(current?.elapsed);
  const live =
    !run.historical &&
    livenessStatus === 'running' &&
    isRunInFlight(run.status);
  const observed = live ? parseSeconds(observedAt) : null;
  const updated = parseSeconds(run.updatedAt);
  const fixedEnd = parseSeconds(run.endedAt ?? run.updatedAt);
  const liveDelta =
    observed !== null && updated !== null ? Math.max(0, observed - updated) : 0;
  const starts = {
    state: parseSeconds(current?.stateEnteredAt),
    action: parseSeconds(current?.actionStartedAt),
    item: parseSeconds(current?.itemStartedAt),
  };

  const value = (key: keyof Elapsed): number | null => {
    const computed = duration(starts[key], live ? observed : fixedEnd);
    if (live) {
      if (computed !== null) {
        return computed;
      }
      return stored[key] === null ? null : stored[key] + liveDelta;
    }
    return stored[key] ?? computed;
  };

  return {
    state: value('state'),
    action: value('action'),
    item: value('item'),
  };
}
