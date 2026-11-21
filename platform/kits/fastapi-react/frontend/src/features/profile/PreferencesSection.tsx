import { Monitor, Moon, Rows3, Rows4, Sun } from 'lucide-react';

import { ApiError } from '@/api/client';
import { Card, CardBody, CardHeader, SegmentedControl, Switch, useToast } from '@/components';
import { useUpdatePreferences, type Account, type PreferenceChanges } from './api';

/** Preferences take effect at once: appearance, density and which emails to get. */
export function PreferencesSection({ account }: { account: Account }) {
  const toast = useToast();
  const save = useUpdatePreferences();

  async function change(changes: PreferenceChanges, message: string) {
    try {
      await save.mutateAsync(changes);
      toast.success(message);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : 'Saving failed. Try again.');
    }
  }

  return (
    <div className="stack">
      <Card>
        <CardHeader title="Appearance" description="Saved to your account: the same on every device you sign in on." />
        <CardBody className="account-settings">
          <div className="account-setting">
            <div>
              <p className="account-setting-label">
                Theme
              </p>
              <p className="account-setting-hint">System follows your device's light or dark setting.</p>
            </div>
            <SegmentedControl
              label="Theme"
              value={account.theme}
              onChange={(theme) => change({ theme }, 'The theme was changed.')}
              options={[
                { value: 'light', label: 'Light', icon: Sun },
                { value: 'dark', label: 'Dark', icon: Moon },
                { value: 'system', label: 'System', icon: Monitor },
              ]}
            />
          </div>
          <div className="account-setting">
            <div>
              <p className="account-setting-label">Density</p>
              <p className="account-setting-hint">Compact fits more rows and fields on the screen.</p>
            </div>
            <SegmentedControl
              label="Density"
              value={account.density}
              onChange={(density) => change({ density }, 'The density was changed.')}
              options={[
                { value: 'comfortable', label: 'Comfortable', icon: Rows3 },
                { value: 'compact', label: 'Compact', icon: Rows4 },
              ]}
            />
          </div>
        </CardBody>
      </Card>
      <Card>
        <CardHeader title="Email notifications" description={`Sent to ${account.email}.`} />
        <CardBody className="account-settings">
          {account.notifications.map((topic) => (
            <Switch
              key={topic.key}
              label={topic.label}
              description={topic.description}
              checked={topic.enabled}
              disabled={save.isPending}
              onChange={(event) =>
                change(
                  { notifications: { [topic.key]: event.target.checked } },
                  `${topic.label} ${event.target.checked ? 'turned on' : 'turned off'}.`,
                )
              }
            />
          ))}
        </CardBody>
      </Card>
    </div>
  );
}
