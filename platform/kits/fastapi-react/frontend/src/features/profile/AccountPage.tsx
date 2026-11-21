import { useNavigate, useParams } from 'react-router-dom';

import { apiAssetUrl } from '@/api/client';
import { roleLabel } from '@/app/config';
import { Avatar, Badge, ErrorState, LoadingState, PageHeader, Progress, TabPanel, Tabs } from '@/components';
import { ActivitySection } from './ActivitySection';
import { useAccount, type Account } from './api';
import { PreferencesSection } from './PreferencesSection';
import { ProfileSection } from './ProfileSection';
import { SecuritySection } from './SecuritySection';
import { ACCOUNT_TABS } from './tabs';
import './account.css';

/** How much of the optional profile is filled in: a photo, a display name, a job title, a phone. */
function completeness(account: Account): number {
  const parts = [account.avatar_url, account.display_name, account.job_title, account.phone, account.timezone];
  return Math.round(((1 + parts.filter(Boolean).length) / (parts.length + 1)) * 100);
}

/** The account area: Profile, Preferences, Security and Activity in a settings side navigation. */
export function AccountPage() {
  const { tab = 'profile' } = useParams();
  const navigate = useNavigate();
  const account = useAccount();
  const current = ACCOUNT_TABS.find((item) => item.key === tab) ?? ACCOUNT_TABS[0];

  if (account.isLoading) return <LoadingState label="Loading your account" />;
  if (account.isError || !account.data) {
    return <ErrorState message={(account.error as Error | null)?.message ?? 'Your account could not be loaded.'} onRetry={() => account.refetch()} />;
  }
  const data = account.data;
  const percent = completeness(data);
  return (
    <>
      <PageHeader title="Your account" description={current.description} />
      <div className="account-summary">
        <Avatar name={data.display_name || data.full_name} src={apiAssetUrl(data.avatar_url)} size={56} />
        <div className="account-summary-text">
          <p className="account-summary-name">
            {data.full_name}
            <Badge tone="primary" size="sm">
              {roleLabel(data.role)}
            </Badge>
          </p>
          <p className="account-summary-meta">{[data.job_title, data.email].filter(Boolean).join(' · ')}</p>
        </div>
        {percent < 100 ? (
          <div className="account-summary-progress">
            <Progress value={percent} label="Profile complete" showValue size="sm" />
          </div>
        ) : null}
      </div>
      <div className="account-layout">
        <Tabs
          label="Account sections"
          orientation="vertical"
          idBase="account"
          tabs={ACCOUNT_TABS}
          value={current.key}
          onChange={(key) => navigate(ACCOUNT_TABS.find((item) => item.key === key)?.path ?? '/profile')}
        />
        <TabPanel id={`account-${current.key}`} tabId={`account-tab-${current.key}`} className="account-panel">
          {current.key === 'profile' ? <ProfileSection account={data} /> : null}
          {current.key === 'preferences' ? <PreferencesSection account={data} /> : null}
          {current.key === 'security' ? <SecuritySection account={data} /> : null}
          {current.key === 'activity' ? <ActivitySection /> : null}
        </TabPanel>
      </div>
    </>
  );
}
