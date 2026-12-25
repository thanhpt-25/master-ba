// @trace scaffold
import { ReactNode } from 'react';
import { Button } from './Button';

export interface NavItem {
  id: string;
  label: string;
  /** The role codes that may open the screen; left out: every signed-in user. */
  roles?: string[];
}

interface Props {
  user: string;
  onSignOut: () => void;
  nav: NavItem[];
  /** The roles of the user; an entry for other roles is not shown. */
  roles?: string[];
  current: string;
  onNavigate: (id: string) => void;
  title?: string;
  children: ReactNode;
}

const mayOpen = (item: NavItem, roles?: string[]) =>
  !item.roles || !roles || item.roles.some((role) => roles.includes(role));

export function AppShell({ user, onSignOut, nav, roles, current, onNavigate, title = '業務システム', children }: Props) {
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
          {nav.filter((item) => mayOpen(item, roles)).map((item) => (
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
