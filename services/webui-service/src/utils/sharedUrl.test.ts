import { describe, expect, it } from 'vitest';

import { extractSharedUrl } from './sharedUrl';

/**
 * Which field of a share carries the link is up to the sharing app - these
 * cases are taken from what actually arrives: a plain `url` from the browser,
 * "title + link" in `text` from podcast and video apps, and the occasional
 * share that holds no link at all.
 */
const extract = (query: string) => extractSharedUrl(new URLSearchParams(query));

describe('extractSharedUrl', () => {
  it('takes the url parameter when the app fills it', () => {
    expect(extract('url=https://bandcamp.com/track/1')).toBe('https://bandcamp.com/track/1');
  });

  it('finds the link inside a text share and keeps its query string', () => {
    expect(extract('text=Great+episode+https%3A%2F%2Fexample.org%2Fx%3Fy%3D1+listen%21')).toBe(
      'https://example.org/x?y=1',
    );
  });

  it('prefers url over text when both are present', () => {
    expect(extract('url=https://a.example/1&text=https://b.example/2')).toBe('https://a.example/1');
  });

  it('falls back to title for apps that share the link there', () => {
    expect(extract('title=https://example.org/x')).toBe('https://example.org/x');
  });

  it('drops the sentence punctuation a share ends on', () => {
    expect(extract('text=Listen%3A+https%3A%2F%2Fexample.org%2Fx.')).toBe('https://example.org/x');
  });

  it('returns null when the share holds no link', () => {
    expect(extract('text=just+a+note&title=no+link+here')).toBeNull();
  });

  it('ignores schemes that are not http(s)', () => {
    expect(extract('url=mailto:someone@example.org')).toBeNull();
    expect(extract('url=javascript:alert(1)')).toBeNull();
  });

  it('returns null for an empty share', () => {
    expect(extract('')).toBeNull();
  });
});
