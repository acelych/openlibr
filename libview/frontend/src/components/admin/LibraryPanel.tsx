import { AlertTriangle, Database, Trash2 } from 'lucide-react';
import { errorMessage } from '../../api/client';
import type { AdminLibrary } from '../../api/types';
import { formatCount } from '../../lib/format';
import { Chip } from '../Chip';
import { Panel, Stat } from '../Panel';
import { InlineNotice } from '../States';

export function LibraryPanel({
  library,
  revision,
  configExists,
  writable,
  blockedReason,
  resetConfirmation,
  setResetConfirmation,
  initPending,
  resetPending,
  mutationPending,
  initError,
  resetError,
  canInitialize,
  canReset,
  onInitialize,
  onReset,
}: {
  library: AdminLibrary;
  revision: string | null;
  configExists: boolean;
  writable: boolean;
  blockedReason: string | null;
  resetConfirmation: string;
  setResetConfirmation: (value: string) => void;
  initPending: boolean;
  resetPending: boolean;
  mutationPending: boolean;
  initError: unknown;
  resetError: unknown;
  canInitialize: boolean;
  canReset: boolean;
  onInitialize: () => void;
  onReset: () => void;
}): JSX.Element {
  const counts = library.counts;

  return (
    <Panel
      eyebrow="Knowledge library"
      title="知识库管理"
      actions={
        <>
          <Chip tone={writable ? 'info' : 'warn'}>
            {writable ? '库操作可用' : '库操作不可用'}
          </Chip>
          <Chip tone={library.exists ? 'positive' : 'warn'}>
            {library.exists ? '库已存在' : '空库尚未初始化'}
          </Chip>
          <Chip tone={library.git ? 'info' : 'neutral'}>
            {library.git ? '有 Git 历史' : '无 Git 历史'}
          </Chip>
          {library.checkpointPresent ? (
            <Chip tone="warn">存在 checkpoint</Chip>
          ) : null}
        </>
      }
    >
      <div className="admin-status-grid">
        <div>
          <span>实际路径</span>
          <code className="mono break-all">
            {library.path ?? '尚未配置路径'}
          </code>
        </div>
        <div>
          <span>配置 revision</span>
          <code className="mono break-all">{revision ?? 'null'}</code>
        </div>
      </div>

      {!library.path ? (
        <InlineNotice tone="warn" title="尚未配置知识库路径">
          请先在“OpenLibr 应用”设置中填写知识库路径并保存，再初始化或重置知识库。
        </InlineNotice>
      ) : null}

      {!library.exists ? (
        <div className="library-action">
          <div>
            <h3>初始化空库</h3>
            <p className="muted">
              只在库尚不存在时创建符合既有存储约定的空库；不启动 Agent、不覆盖已有
              JSONL，也不创建空 Git 提交。
            </p>
          </div>
          <button
            type="button"
            className="button button--primary"
            onClick={onInitialize}
            disabled={!canInitialize}
          >
            <Database size={15} />
            {initPending ? '初始化中…' : '初始化空库'}
          </button>
        </div>
      ) : (
        <>
          <div className="library-counts">
            <Stat
              label="事实"
              value={counts ? formatCount(counts.facts) : '—'}
              mono
            />
            <Stat
              label="派生"
              value={counts ? formatCount(counts.derived) : '—'}
              mono
            />
            <Stat
              label="标签"
              value={counts ? formatCount(counts.tags) : '—'}
              mono
            />
            <Stat
              label="Git"
              value={library.git ? '已初始化' : '未初始化'}
            />
          </div>
          <p className="form-hint">
            初始化只创建缺失空库，不会覆盖已存在的知识库。
          </p>
        </>
      )}

      {!configExists ? (
        <p className="form-hint">需要先创建配置，才能初始化知识库。</p>
      ) : null}
      {blockedReason ? (
        <InlineNotice tone="warn" title="知识库写入已阻止">
          {blockedReason}
        </InlineNotice>
      ) : null}
      {initError ? (
        <InlineNotice tone="danger" title="初始化失败">
          {errorMessage(initError)}
        </InlineNotice>
      ) : null}

      {library.exists && library.path ? (
        <div className="danger-zone">
          <div className="danger-zone__head">
            <span className="danger-zone__icon">
              <AlertTriangle size={19} />
            </span>
            <div>
              <h3>危险重置：删除旧知识库并重新初始化</h3>
              <p>
                将删除目标知识库中的三份 JSONL 和库自身的 Git 历史，然后在原位置建立新的空库。
                不归档旧库；配置、认证、日志、会话和 checkpoint 不随此操作删除。
              </p>
            </div>
          </div>

          <div className="danger-zone__target">
            <span>目标完整路径</span>
            <code className="mono break-all">{library.path}</code>
          </div>

          <div className="danger-zone__confirm">
            <label htmlFor="admin-reset-confirmation">
              输入上述完整路径以确认删除并重新初始化
            </label>
            <input
              id="admin-reset-confirmation"
              className="text-input mono"
              type="text"
              value={resetConfirmation}
              onChange={(event) =>
                setResetConfirmation(event.target.value)
              }
              placeholder={library.path}
              autoComplete="off"
              spellCheck={false}
              disabled={mutationPending}
            />
            <button
              type="button"
              className="button button--danger"
              onClick={onReset}
              disabled={!canReset}
            >
              <Trash2 size={15} />
              {resetPending ? '重置中…' : '删除并重新初始化知识库'}
            </button>
          </div>

          <p className="form-hint">
            必须逐字输入上方完整路径。此操作删除 Git 历史且不做归档，不能撤销。
            {blockedReason ? ' 当前有阻止条件，按钮保持禁用。' : ''}
          </p>

          {resetError ? (
            <InlineNotice tone="danger" title="重置失败，未自动重试">
              <p>{errorMessage(resetError)}</p>
              <p>
                如服务端返回运行锁、checkpoint 或外部改写冲突，请先刷新并核对现场；页面不会自动
                retry 危险操作。
              </p>
            </InlineNotice>
          ) : null}
        </div>
      ) : null}
    </Panel>
  );
}
