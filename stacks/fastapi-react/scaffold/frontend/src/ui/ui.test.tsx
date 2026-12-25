// @trace scaffold
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppShell, Button, EmptyState, Field, Notice, PageTitle, Spinner, Table } from './index';

describe('SCAFFOLD ui kit', () => {
  it('shows the shell with the user, the menu and sign-out', async () => {
    const navigate = vi.fn();
    const signOut = vi.fn();
    render(
      <AppShell
        user="admin"
        onSignOut={signOut}
        nav={[
          { id: 'a', label: '一覧' },
          { id: 'b', label: '登録' },
        ]}
        current="b"
        onNavigate={navigate}
      >
        <p>本文</p>
      </AppShell>,
    );
    expect(screen.getByText('admin さん')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '登録' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('button', { name: '一覧' })).not.toHaveAttribute('aria-current');
    await userEvent.click(screen.getByRole('button', { name: '一覧' }));
    expect(navigate).toHaveBeenCalledWith('a');
    await userEvent.click(screen.getByRole('button', { name: 'ログアウト' }));
    expect(signOut).toHaveBeenCalled();
    expect(screen.getByRole('main')).toHaveTextContent('本文');
  });

  it('shows a user only the menu entries of their roles', () => {
    const nav = [
      { id: 'menu', label: 'メニュー' },
      { id: 'a', label: '承認', roles: ['HR'] },
      { id: 'b', label: '本人情報', roles: ['HR', 'EMPLOYEE'] },
    ];
    render(
      <AppShell user="u" onSignOut={vi.fn()} nav={nav} roles={['EMPLOYEE']} current="menu" onNavigate={vi.fn()}>
        <p>本文</p>
      </AppShell>,
    );
    expect(screen.getByRole('button', { name: 'メニュー' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '本人情報' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '承認' })).toBeNull();
  });

  it('disables a busy button and defaults to type button', () => {
    render(<Button busy>送信</Button>);
    const button = screen.getByRole('button', { name: '送信' });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('aria-busy', 'true');
    expect(button).toHaveAttribute('type', 'button');
  });

  it('binds the label, the required mark and the error text to the input', () => {
    render(<Field label="氏名" error="入力してください。" required />);
    const input = screen.getByLabelText(/氏名/);
    expect(input).toBeRequired();
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveAccessibleDescription('入力してください。');
    expect(screen.getByText('必須')).toBeInTheDocument();
  });

  it('shows a hint and accepts another control', () => {
    render(
      <Field
        label="区分"
        hint="一つ選んでください。"
        control={(props) => (
          <select {...props}>
            <option>A</option>
          </select>
        )}
      />,
    );
    expect(screen.getByLabelText('区分')).toHaveAccessibleDescription('一つ選んでください。');
  });

  it('renders rows, custom cells and the empty state', () => {
    const columns = [
      { key: 'name', header: '名前' },
      { key: 'n', header: '数', render: (row: { name: string; n: number }) => `${row.n}件` },
    ];
    const { rerender } = render(<Table caption="一覧" columns={columns} rows={[{ name: 'x', n: 2 }]} rowKey={(r) => r.name} />);
    expect(screen.getByRole('table', { name: '一覧' })).toBeInTheDocument();
    expect(screen.getByText('2件')).toBeInTheDocument();
    rerender(<Table caption="一覧" columns={columns} rows={[]} rowKey={(r: { name: string }) => r.name} />);
    expect(screen.getByText('データがありません。')).toBeInTheDocument();
  });

  it('marks errors as alerts and the rest as status', () => {
    render(
      <>
        <Notice kind="error">失敗</Notice>
        <Notice kind="success">完了</Notice>
        <EmptyState title="空" />
        <Spinner />
        <PageTitle actions={<span>操作</span>}>題名</PageTitle>
      </>,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('失敗');
    expect(screen.getAllByRole('status')).toHaveLength(2);
    expect(screen.getByRole('heading', { name: '題名' })).toBeInTheDocument();
    expect(screen.getByText('操作')).toBeInTheDocument();
  });
});
