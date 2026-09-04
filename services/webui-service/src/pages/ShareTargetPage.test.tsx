import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import deMedia from '../../public/locales/de/media.json';
import { ShareTargetPage } from './ShareTargetPage';

/**
 * The landing point of the share sheet has exactly one job: pass the link on
 * to the media library, and say so plainly when it cannot - a share without a
 * link, or a box without the downloader.
 */

let downloaderInstalled = true;

vi.mock('@/contexts/CapabilitiesContext', () => ({
  useFeatureInstalled: () => downloaderInstalled,
}));

const lookup = (key: string): string | undefined => {
  const value = key
    .split('.')
    .reduce<unknown>(
      (acc, part) =>
        acc && typeof acc === 'object' ? (acc as Record<string, unknown>)[part] : undefined,
      deMedia,
    );
  return typeof value === 'string' ? value : undefined;
};

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => lookup(key) ?? key,
    i18n: { language: 'de', changeLanguage: vi.fn() },
  }),
}));

const MediaProbe: React.FC = () => {
  const { search } = useLocation();
  return <div data-testid="media">{search}</div>;
};

function renderShare(entry: string) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/share" element={<ShareTargetPage />} />
        <Route path="/media" element={<MediaProbe />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('ShareTargetPage', () => {
  it('forwards a shared link to the media library as ?import=', () => {
    downloaderInstalled = true;
    renderShare('/share?url=https%3A%2F%2Fbandcamp.com%2Ftrack%2F1');

    expect(screen.getByTestId('media')).toHaveTextContent(
      'import=https%3A%2F%2Fbandcamp.com%2Ftrack%2F1',
    );
  });

  it('stays put and explains when the share holds no link', () => {
    downloaderInstalled = true;
    renderShare('/share?text=nur+ein+Hinweis');

    expect(screen.queryByTestId('media')).not.toBeInTheDocument();
    expect(screen.getByText(deMedia.share.no_url)).toBeInTheDocument();
  });

  it('does not forward when the downloader is not installed', () => {
    downloaderInstalled = false;
    renderShare('/share?url=https%3A%2F%2Fbandcamp.com%2Ftrack%2F1');

    expect(screen.queryByTestId('media')).not.toBeInTheDocument();
    expect(screen.getByText(deMedia.share.downloader_missing)).toBeInTheDocument();
  });
});
