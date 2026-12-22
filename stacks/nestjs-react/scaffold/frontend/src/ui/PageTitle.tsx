// @trace scaffold
import { ReactNode } from 'react';

export function PageTitle({ children, actions }: { children: ReactNode; actions?: ReactNode }) {
  return (
    <div className="ui-page-title">
      <h1>{children}</h1>
      {actions && <div>{actions}</div>}
    </div>
  );
}
