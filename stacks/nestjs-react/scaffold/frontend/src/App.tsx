// @trace scaffold
import { useState } from 'react';
import { ApiClient } from './api/client';
import { LoginPage } from './auth/LoginPage';
import { AppShell, PageTitle, type NavItem } from './ui';

// One entry per screen: add { id, label } here, with `roles` when not every role may use it, and
// show the screen below when `page` is its id.
const NAV: NavItem[] = [{ id: 'menu', label: 'メニュー' }];

export function App({ api }: { api: ApiClient }) {
  const [user, setUser] = useState<string | null>(null);
  const [page, setPage] = useState('menu');
  if (!user) {
    return <LoginPage api={api} onSignedIn={setUser} />;
  }
  return (
    <AppShell
      user={user}
      nav={NAV}
      roles={api.roles}
      current={page}
      onNavigate={setPage}
      onSignOut={() => {
        api.signOut();
        setUser(null);
      }}
    >
      {page === 'menu' && (
        <>
          <PageTitle>メニュー</PageTitle>
          <p>左のメニューから画面を選んでください。</p>
        </>
      )}
    </AppShell>
  );
}
