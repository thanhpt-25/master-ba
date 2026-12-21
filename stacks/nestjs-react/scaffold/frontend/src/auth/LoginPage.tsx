// @trace scaffold:identity
import { FormEvent, useState } from 'react';
import { ApiClient, ApiError } from '../api/client';
import { Button, Field, Notice, PageTitle } from '../ui';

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
    <form onSubmit={submit} aria-label="ログイン" className="ui-form">
      <PageTitle>ログイン</PageTitle>
      <Field
        label="ログインID"
        value={loginId}
        onChange={(e) => setLoginId(e.target.value)}
        autoComplete="username"
        required
      />
      <Field
        label="パスワード"
        type="password"
        value={password}
        onChange={(e) => setPassword(e.target.value)}
        autoComplete="current-password"
        required
      />
      {error && <Notice kind="error">{error}</Notice>}
      <Button type="submit" busy={busy}>
        ログイン
      </Button>
    </form>
  );
}
