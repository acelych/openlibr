import type { EventItem } from '../api/types';
import { formatClock, formatDateTime, shortId } from '../lib/format';
import { eventLevelTone } from '../lib/status';
import { Chip } from './Chip';
import { EmptyState } from './States';

export function EventTimeline({
  events,
  emptyTitle = '暂无事件',
  emptyMessage = '当前运行还没有可展示的事件记录。',
}: {
  events: EventItem[];
  emptyTitle?: string;
  emptyMessage?: string;
}): JSX.Element {
  if (events.length === 0) {
    return <EmptyState title={emptyTitle} message={emptyMessage} />;
  }

  return (
    <ol className="timeline">
      {events.map((event, index) => (
        <li
          className={`timeline__item timeline__item--${eventLevelTone(event.level)}`}
          key={`${event.timestamp}-${event.event}-${index}`}
        >
          <div className="timeline__rail" aria-hidden="true">
            <span className="timeline__dot" />
          </div>
          <div className="timeline__body">
            <div className="timeline__head">
              <span className="timeline__event mono">{event.event}</span>
              <Chip tone={eventLevelTone(event.level)}>{event.level || 'info'}</Chip>
              <time
                className="timeline__time mono"
                dateTime={event.timestamp}
                title={formatDateTime(event.timestamp)}
              >
                {formatClock(event.timestamp)}
              </time>
            </div>
            <p className="timeline__message">{event.message}</p>
            <div className="timeline__meta">
              {event.trigger ? <span>trigger · {event.trigger}</span> : null}
              {event.activity ? <span>activity · {event.activity}</span> : null}
              {event.action ? <span>action · {event.action}</span> : null}
              {event.itemId ? (
                <span title={event.itemId}>
                  item · <code className="mono">{shortId(event.itemId)}</code>
                </span>
              ) : null}
              {event.invocationId ? (
                <span title={event.invocationId}>
                  invocation · <code className="mono">{shortId(event.invocationId)}</code>
                </span>
              ) : null}
            </div>
          </div>
        </li>
      ))}
    </ol>
  );
}
