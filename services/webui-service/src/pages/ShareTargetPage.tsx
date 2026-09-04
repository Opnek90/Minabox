import React from 'react';
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { Alert, Stack, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { ActionButton } from '@/components/ui/ActionButton';
import { PageShell } from '@/components/common/PageShell';
import { useFeatureInstalled } from '@/contexts/CapabilitiesContext';
import { extractSharedUrl } from '@/utils/sharedUrl';

/**
 * Landing point of the phone's share sheet (`share_target` in vite.config.ts).
 *
 * It does nothing but pull the link out of the share and hand it to the media
 * library, which opens the import dialog pre-filled with it. Whether the link
 * may be imported at all is decided where it always is - against
 * `media_import_allowed_domains` in the backend, once the user has confirmed
 * the lawful-use notice in the dialog.
 *
 * The redirect is `replace`, so "back" returns to the sharing app instead of
 * bouncing through /share again. And nothing is remembered across a login:
 * /media shows the password dialog in place, with the query parameter still
 * in the address bar, so the pending URL survives by itself.
 */
export const ShareTargetPage: React.FC = () => {
  const { t } = useTranslation('media');
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const downloaderInstalled = useFeatureInstalled('media_downloader');

  const sharedUrl = extractSharedUrl(searchParams);

  if (sharedUrl && downloaderInstalled) {
    return <Navigate to={`/media?import=${encodeURIComponent(sharedUrl)}`} replace />;
  }

  return (
    <PageShell title={t('share.title')} maxWidth={560}>
      <Stack spacing={2}>
        <Alert severity="info">
          {downloaderInstalled ? t('share.no_url') : t('share.downloader_missing')}
        </Alert>
        {sharedUrl && (
          <Typography variant="body2" color="text.secondary" sx={{ wordBreak: 'break-all' }}>
            {sharedUrl}
          </Typography>
        )}
        <ActionButton actionType="primary" onClick={() => navigate('/media', { replace: true })}>
          {t('share.to_media')}
        </ActionButton>
      </Stack>
    </PageShell>
  );
};
