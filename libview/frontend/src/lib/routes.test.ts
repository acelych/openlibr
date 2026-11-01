import { describe, expect, it } from 'vitest';
import { pageHref, parseHash } from './routes';

describe('hash routes', () => {
  it('parses a page and version parameter', () => {
    const route = parseHash('#/knowledge?version=abc123');
    expect(route.page).toBe('knowledge');
    expect(route.params.get('version')).toBe('abc123');
  });

  it('falls back to overview for unknown routes', () => {
    expect(parseHash('#/not-a-page').page).toBe('overview');
    expect(parseHash('').page).toBe('overview');
  });

  it('omits empty parameters when building hrefs', () => {
    expect(pageHref('git')).toBe('#/git');
    expect(pageHref('settings')).toBe('#/settings');
    expect(pageHref('knowledge', { version: 'abc', empty: null })).toBe(
      '#/knowledge?version=abc',
    );
  });

  it('recognizes the settings and lifecycle page', () => {
    expect(parseHash('#/settings').page).toBe('settings');
  });
});
