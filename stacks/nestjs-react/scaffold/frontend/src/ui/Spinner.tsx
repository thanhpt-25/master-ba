// @trace scaffold
export function Spinner({ label = '読み込み中' }: { label?: string }) {
  return (
    <span className="ui-spinner" role="status">
      {label}
    </span>
  );
}
