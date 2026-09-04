/**
 * Reading the link out of a Web Share Target request.
 *
 * The manifest declares `title`, `text` and `url` (see vite.config.ts), but
 * which of them actually carries the link is up to the sharing app: the
 * browser's "share page" fills `url`, while most Android apps - YouTube,
 * podcast players, messengers - put everything into `text`, often as
 * "Some episode title https://example.org/x?y=1". So `text` has to be
 * searched rather than trusted, and `title` is the last resort for the apps
 * that put the link there.
 */

/** http(s) only: a shared `mailto:` or `javascript:` has no business here. */
function isImportableUrl(value: string): boolean {
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

/**
 * The first http(s) URL in a free-text share, or `null`.
 *
 * Trailing punctuation is cut off because a shared sentence often ends on the
 * link ("... listen to this: https://example.org/x."). The closing bracket is
 * deliberately not stripped when the URL opens one itself - Wikipedia-style
 * links would otherwise lose their tail.
 */
function findUrlInText(text: string): string | null {
  const match = text.match(/https?:\/\/[^\s<>"']+/i);
  if (!match) return null;
  let candidate = match[0];
  while (candidate.length > 0 && '.,;:!?'.includes(candidate[candidate.length - 1])) {
    candidate = candidate.slice(0, -1);
  }
  if (candidate.endsWith(')') && !candidate.includes('(')) {
    candidate = candidate.slice(0, -1);
  }
  return isImportableUrl(candidate) ? candidate : null;
}

/** The link a share sheet handed over, or `null` if none of the fields holds one. */
export function extractSharedUrl(params: URLSearchParams): string | null {
  const direct = params.get('url')?.trim();
  if (direct && isImportableUrl(direct)) return direct;

  for (const field of ['text', 'title'] as const) {
    const value = params.get(field)?.trim();
    if (!value) continue;
    if (isImportableUrl(value)) return value;
    const found = findUrlInText(value);
    if (found) return found;
  }
  return null;
}
