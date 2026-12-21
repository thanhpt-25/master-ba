// @trace scaffold
import { InputHTMLAttributes, ReactNode, useId } from 'react';

export interface ControlProps {
  id: string;
  'aria-describedby': string | undefined;
  'aria-invalid': boolean | undefined;
}

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, 'id'> & {
  label: string;
  error?: string | null;
  hint?: string;
  control?: (props: ControlProps) => ReactNode;
};

export function Field({ label, error, hint, control, required, ...input }: Props) {
  const id = useId();
  const noteId = `${id}-note`;
  const props: ControlProps = {
    id,
    'aria-describedby': error || hint ? noteId : undefined,
    'aria-invalid': error ? true : undefined,
  };
  return (
    <div className="ui-field">
      <div className="ui-field-head">
        <label htmlFor={id}>{label}</label>
        {required && <span className="ui-required">必須</span>}
      </div>
      {control ? control(props) : <input {...input} {...props} required={required} />}
      {(error || hint) && (
        <span id={noteId} className={error ? 'ui-error' : 'ui-hint'}>
          {error || hint}
        </span>
      )}
    </div>
  );
}
