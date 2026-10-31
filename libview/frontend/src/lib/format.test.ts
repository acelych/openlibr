import { describe, expect, it } from 'vitest';
import {
  baseName,
  formatBytes,
  formatCount,
  formatDuration,
  formatRate,
  formatRelative,
  shortId,
} from './format';

describe('formatDuration', () => {
  it('renders bounded durations in readable Chinese units', () => {
    expect(formatDuration(0.25)).toBe('250 毫秒');
    expect(formatDuration(6.4)).toBe('6.4 秒');
    expect(formatDuration(65)).toBe('1 分 5 秒');
    expect(formatDuration(3725)).toBe('1 小时 2 分');
  });

  it('keeps missing or invalid values unknown instead of zero', () => {
    expect(formatDuration(null)).toBe('—');
    expect(formatDuration(undefined)).toBe('—');
    expect(formatDuration(Number.NaN)).toBe('—');
    expect(formatDuration(-1)).toBe('—');
  });
});

describe('byte and rate formatting', () => {
  it('formats host counters and per-second rates', () => {
    expect(formatBytes(0)).toBe('0 B');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB');
    expect(formatRate(2048)).toBe('2.0 KB/s');
  });

  it('does not turn a missing rate into zero traffic', () => {
    expect(formatRate(null)).toBe('—');
    expect(formatBytes(undefined)).toBe('—');
  });
});

describe('identity and time helpers', () => {
  it('truncates only long ids', () => {
    expect(shortId('exp-1234567890abcdef')).toBe('exp-123456…');
    expect(shortId('short')).toBe('short');
    expect(shortId(null)).toBe('—');
  });

  it('renders relative time against an explicit clock', () => {
    const now = Date.parse('2026-10-31T12:00:00Z');
    expect(formatRelative(new Date(now - 30_000).toISOString(), now)).toBe(
      '30 秒前',
    );
    expect(formatRelative(new Date(now - 3 * 86_400_000).toISOString(), now)).toBe(
      '3 天前',
    );
    expect(formatRelative(null, now)).toBe('—');
  });

  it('handles null counts and paths', () => {
    expect(formatCount(null)).toBe('—');
    expect(formatCount(1234)).toBe('1,234');
    expect(baseName('/home/user/.config/openlibr/library')).toBe('library');
    expect(baseName(null)).toBe('—');
  });
});
