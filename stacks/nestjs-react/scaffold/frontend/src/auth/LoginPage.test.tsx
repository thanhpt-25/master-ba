// @trace scaffold:identity
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiClient } from '../api/client';
import { App } from '../App';

function fakeFetch(status: number, body: unknown = {}) {
  return vi.fn(async () => new Response(JSON.stringify(body), { status, statusText: String(status) }));
}

async function signIn(loginId = 'admin', password = 'pw') {
  await userEvent.type(screen.getByLabelText('ログインID'), loginId);
  await userEvent.type(screen.getByLabelText('パスワード'), password);
  await userEvent.click(screen.getByRole('button', { name: 'ログイン' }));
}

describe('SCAFFOLD login screen', () => {
  it('signs in, sends the token afterwards and signs out', async () => {
    const fetchFn = fakeFetch(200, { accessToken: 't1', roles: ['admin'] });
    const api = new ApiClient('http://api', fetchFn);
    render(<App api={api} />);
    await signIn();
    expect(await screen.findByText('admin さん')).toBeInTheDocument();
    expect(fetchFn).toHaveBeenCalledWith('http://api/auth/login', expect.objectContaining({ method: 'POST' }));
    await api.request('GET', '/auth/me');
    const [, init] = fetchFn.mock.calls[1] as unknown as [string, RequestInit];
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer t1');
    await userEvent.click(screen.getByRole('button', { name: 'ログアウト' }));
    expect(api.signedIn).toBe(false);
    expect(screen.getByRole('heading', { name: 'ログイン' })).toBeInTheDocument();
  });

  it('shows a clear message for wrong credentials', async () => {
    render(<App api={new ApiClient('http://api', fakeFetch(401))} />);
    await signIn();
    expect(await screen.findByRole('alert')).toHaveTextContent('ログインIDまたはパスワードが正しくありません。');
  });

  it('shows a retry message when the server fails', async () => {
    render(<App api={new ApiClient('http://api', fakeFetch(500))} />);
    await signIn();
    expect(await screen.findByRole('alert')).toHaveTextContent('時間をおいて再度お試しください');
  });
});
