import { shortId } from '../lib/format';

export function IdValue({
  value,
  short = false,
  label,
  empty = '—',
}: {
  value: string | null | undefined;
  short?: boolean;
  label?: string;
  empty?: string;
}): JSX.Element {
  const text = value ? (short ? shortId(value) : value) : empty;
  return (
    <span className="id-value">
      {label ? <span className="id-value__label">{label}</span> : null}
      <code className="mono" title={value ?? undefined}>
        {text}
      </code>
    </span>
  );
}
