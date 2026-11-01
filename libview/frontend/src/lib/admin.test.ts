import { describe, expect, it } from 'vitest';
import type { AdminSettingsValues } from '../api/types';
import {
  adminFieldLabel,
  deleteValue,
  diffValues,
  flattenDiff,
  getValue,
  setValue,
} from './admin';

function values(): AdminSettingsValues {
  return {
    defaultHarness: 'opencode',
    paths: { library: 'library', opencodeConfig: null },
    logging: { level: 'INFO' },
    environment: {
      common: { OPENAI_API_KEY: null, PLAIN: 'value' },
      opencode: { OPENCODE_DISABLE_PROJECT_CONFIG: 'true' },
    },
    executionEnvironment: { network: true, readOnlyPaths: ['/data'] },
    harnesses: {
      opencode: { model: null, executable: 'opencode' },
    },
  };
}

describe('admin settings diffs', () => {
  it('submits only changed leaves and never resends redacted null values', () => {
    const baseline = values();
    const next = values();
    next.logging = { level: 'DEBUG' };
    next.environment = {
      common: { OPENAI_API_KEY: null, PLAIN: 'value' },
      opencode: { OPENCODE_DISABLE_PROJECT_CONFIG: 'true' },
    };

    expect(diffValues(baseline, next)).toEqual({
      logging: { level: 'DEBUG' },
    });
  });

  it('includes explicit replacement and empty-string environment edits', () => {
    const baseline = values();
    const secret = setValue(
      baseline,
      'environment.common.OPENAI_API_KEY',
      'new-secret',
    );
    expect(diffValues(baseline, secret)).toEqual({
      environment: { common: { OPENAI_API_KEY: 'new-secret' } },
    });

    const empty = setValue(
      baseline,
      'environment.common.OPENAI_API_KEY',
      '',
    );
    expect(diffValues(baseline, empty)).toEqual({
      environment: { common: { OPENAI_API_KEY: '' } },
    });
  });

  it('replaces arrays as whole values and flattens review paths', () => {
    const baseline = values();
    const next = setValue(baseline, 'executionEnvironment.readOnlyPaths', [
      '/data',
      '/cache',
    ]);
    const patch = diffValues(baseline, next);
    expect(patch).toEqual({
      executionEnvironment: { readOnlyPaths: ['/data', '/cache'] },
    });
    expect(flattenDiff(patch)).toEqual([
      {
        path: 'executionEnvironment.readOnlyPaths',
        segments: ['executionEnvironment', 'readOnlyPaths'],
        value: ['/data', '/cache'],
      },
    ]);
    expect(adminFieldLabel('environment.common.OPENAI_API_KEY')).toBe(
      '环境变量 common · OPENAI_API_KEY',
    );
    expect(adminFieldLabel(['environment', 'my.scope', 'foo.bar'])).toBe(
      '环境变量 my.scope · foo.bar',
    );
  });

  it('keeps dotted environment scopes and names as complete keys', () => {
    const baseline = values();
    const next = setValue(
      baseline,
      ['environment', 'my.scope', 'foo.bar'],
      'complete',
    );

    expect(
      getValue(next, ['environment', 'my.scope', 'foo.bar']),
    ).toBe('complete');
    expect(getValue(next, ['environment', 'my', 'scope', 'foo', 'bar']))
      .toBeUndefined();
    expect(diffValues(baseline, next)).toEqual({
      environment: { 'my.scope': { 'foo.bar': 'complete' } },
    });
    expect(
      flattenDiff(diffValues(baseline, next))[0].segments,
    ).toEqual(['environment', 'my.scope', 'foo.bar']);
  });

  it('treats prototype-looking keys as own data without polluting prototypes', () => {
    const baseline = values();
    const next = setValue(
      baseline,
      ['environment', 'common', '__proto__'],
      { polluted: true },
    );

    expect(({} as { polluted?: boolean }).polluted).toBeUndefined();
    const common = getValue(next, ['environment', 'common']);
    expect(
      Object.prototype.hasOwnProperty.call(
        common as object,
        '__proto__',
      ),
    ).toBe(true);
    expect(
      getValue(next, ['environment', 'common', '__proto__']),
    ).toEqual({ polluted: true });
    expect(
      getValue(baseline, ['environment', 'common', 'constructor']),
    ).toBeUndefined();

    const constructorValue = setValue(
      baseline,
      ['environment', 'common', 'constructor'],
      'own',
    );
    expect(
      getValue(constructorValue, ['environment', 'common', 'constructor']),
    ).toBe('own');
    expect(({} as { polluted?: boolean }).polluted).toBeUndefined();
  });

  it('supports deleting only explicitly removed draft entries', () => {
    const baseline = values();
    const added = setValue(baseline, 'environment.common.NEW_VALUE', 'x');
    expect(getValue(added, 'environment.common.NEW_VALUE')).toBe('x');
    expect(
      getValue(deleteValue(added, 'environment.common.NEW_VALUE'), 'environment.common.NEW_VALUE'),
    ).toBeUndefined();
  });
});
