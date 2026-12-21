// @trace scaffold
import { ReactNode } from 'react';
import { Button } from './Button';

export interface NavItem {
  id: string;
  label: string;
}

interface Props {
  user: string;
  onSignOut: () => void;
  nav: NavItem[];
  current: string;
  onNavigate: (id: string) => void;
  title?: string;
  children: ReactNode;
}

export function AppShell({ user, onSignOut, nav, current, onNavigate, title = '業務システム', children }: Props) {
  return (
    <div className="ui-shell">
      <header className="ui-shell-header">
        <strong>{title}</strong>
        <div className="ui-shell-user">
          <span>{user} さん</span>
          <Button variant="secondary" onClick={onSignOut}>
            ログアウト
          </Button>
        </div>
      </header>
      <nav className="ui-shell-nav" aria-label="メニュー">
        <ul>
          {nav.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                aria-current={item.id === current ? 'page' : undefined}
                onClick={() => onNavigate(item.id)}
              >
                {item.label}
              </button>
            </li>
          ))}
        </ul>
      </nav>
      <main className="ui-shell-content">{children}</main>
    </div>
  );
}
