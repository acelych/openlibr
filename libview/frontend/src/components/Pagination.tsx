import { ChevronLeft, ChevronRight } from 'lucide-react';

export function Pagination({
  offset,
  limit,
  total,
  onChange,
  disabled = false,
}: {
  offset: number;
  limit: number;
  total: number;
  onChange: (offset: number) => void;
  disabled?: boolean;
}): JSX.Element {
  const start = total === 0 ? 0 : offset + 1;
  const end = Math.min(offset + limit, total);
  const canPrev = offset > 0;
  const canNext = offset + limit < total;

  return (
    <nav className="pagination" aria-label="分页">
      <span className="pagination__summary">
        {total === 0 ? '没有记录' : `${start}–${end} / 共 ${total}`}
      </span>
      <div className="pagination__buttons">
        <button
          type="button"
          className="button button--ghost button--small"
          disabled={disabled || !canPrev}
          onClick={() => onChange(Math.max(0, offset - limit))}
        >
          <ChevronLeft size={15} />
          上一页
        </button>
        <button
          type="button"
          className="button button--ghost button--small"
          disabled={disabled || !canNext}
          onClick={() => onChange(offset + limit)}
        >
          下一页
          <ChevronRight size={15} />
        </button>
      </div>
    </nav>
  );
}
