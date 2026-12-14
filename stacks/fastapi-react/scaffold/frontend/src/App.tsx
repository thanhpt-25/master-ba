// @trace scaffold
import { useState } from 'react';
import { ApiClient } from './api/client';
import { LoginPage } from './auth/LoginPage';

export function App({ api }: { api: ApiClient }) {
  const [user, setUser] = useState<string | null>(null);
  if (!user) {
    return <LoginPage api={api} onSignedIn={setUser} />;
  }
  return (
    <main>
      <header>
        <span>{user} さん</span>
        <button
          onClick={() => {
            api.signOut();
            setUser(null);
          }}
        >
          ログアウト
        </button>
      </header>
      <h1>メニュー</h1>
    </main>
  );
}
