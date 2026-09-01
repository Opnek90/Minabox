import React from 'react';
import { Alert, Box, Collapse, FormControlLabel, InputAdornment, Switch, TextField } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { useGeneralConfigFields } from '@/hooks/useGeneralConfig';
import { ActionButton } from '@/components/ui/ActionButton';
import { SettingsBlock } from '@/components/admin/SettingsBlock';
import { HelpLabel, HelpTip } from '@/components/ui/HelpTip';

const DEFAULT_PREFIX = 'homeassistant';

/**
 * Announce the box to Home Assistant, so it appears there as a device.
 *
 * Sits under "Network", because that is the question it answers: what else on
 * the network may talk to the box. It publishes onto the broker the box
 * already runs - pointing Home Assistant at that broker is the user's side of
 * the arrangement, which is why the explanation says so rather than the field
 * asking for a second broker address.
 *
 * The prefix is only shown once the announcement is on: it is the one field
 * here that almost nobody needs, and an empty text box above an off switch
 * invites a change that does nothing.
 */
export const HomeAssistantForm: React.FC = () => {
  const { t } = useTranslation('admin');
  const { values, setValue, save, saving, error } = useGeneralConfigFields({
    homeassistant_discovery_enabled: false,
    homeassistant_discovery_prefix: DEFAULT_PREFIX,
  });

  if (!values) return null;

  return (
    <Box>
      <SettingsBlock
        title={t('homeassistant.title')}
        description={t('homeassistant.broker_note')}
        help={t('homeassistant.section_hint')}
      >
        <FormControlLabel
          control={
            <Switch
              checked={values.homeassistant_discovery_enabled}
              onChange={(e) => setValue('homeassistant_discovery_enabled', e.target.checked)}
            />
          }
          label={
            <HelpLabel
              text={t('homeassistant.enabled')}
              help={t('homeassistant.enabled_hint')}
            />
          }
        />

        <Collapse in={values.homeassistant_discovery_enabled} unmountOnExit>
          <Box sx={{ mt: 2 }}>
            <TextField
              label={t('homeassistant.prefix')}
              value={values.homeassistant_discovery_prefix}
              onChange={(e) => setValue('homeassistant_discovery_prefix', e.target.value)}
              placeholder={DEFAULT_PREFIX}
              size="small"
              fullWidth
              InputProps={{
                endAdornment: (
                  <InputAdornment position="end">
                    <HelpTip
                      title={t('homeassistant.prefix_hint')}
                      label={t('homeassistant.prefix')}
                    />
                  </InputAdornment>
                ),
              }}
            />
          </Box>
        </Collapse>
      </SettingsBlock>

      {error && <Alert severity="error">{error}</Alert>}
      <Box>
        <ActionButton actionType="primary" onClick={save} disabled={saving}>
          {t('save', { ns: 'common' })}
        </ActionButton>
      </Box>
    </Box>
  );
};
