// @trace scaffold:identity
import { FormEvent, useState } from 'react';
import { ApiClient, ApiError } from '../api/client';

interface Props {
  api: ApiClient;
  onSignedIn: (loginId: string) => void;
}

export function LoginPage({ api, onSignedIn }: Props) {
  const [loginId, setLoginId] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.login(loginId, password);
      onSignedIn(loginId);
    } catch (caught) {
      setError(
        caught instanceof ApiError && caught.status === 401
          ? 'ログインIDまたはパスワードが正しくありません。'
          : 'ログインできませんでした。時間をおいて再度お試しください。',
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} aria-label="ログイン">
      <h1>ログイン</h1>
      <label>
        ログインID
        <input value={loginId} onChange={(e) => setLoginId(e.target.value)} autoComplete="username" required />
      </label>
      <label>
        パスワード
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
          required
        />
      </label>
      {error && <p role="alert">{error}</p>}
      <button type="submit" disabled={busy}>
        ログイン
      </button>
    </form>
  );
}
