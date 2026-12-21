// @trace scaffold
import { ReactNode } from 'react';

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="ui-empty">
      <p>
        <strong>{title}</strong>
      </p>
      {children}
    </div>
  );
}
