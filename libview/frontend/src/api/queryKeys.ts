import type { ChangeBasis, ChangeKind } from './types';

export type SourceToken = string;

export function snapshotToken(snapshot: string | null | undefined): SourceToken {
  return snapshot ? `snapshot:${snapshot}` : 'snapshot:none';
}

export function versionToken(version: string | null | undefined): SourceToken {
  return version ? `version:${version}` : 'version:none';
}

export function sourceToken(source: {
  snapshot?: string | null;
  version?: string | null;
}): SourceToken {
  if (source.version) {
    return versionToken(source.version);
  }
  return snapshotToken(source.snapshot);
}

export const queryKeys = {
  overview: ['overview'] as const,
  runs: (offset: number, limit: number) => ['runs', offset, limit] as const,
  run: (runId: string) => ['run', runId] as const,
  changes: (
    source: SourceToken,
    basis: ChangeBasis,
    kind: ChangeKind | null,
    offset: number,
    limit: number,
  ) => ['changes', source, basis, kind, offset, limit] as const,
  graph: (source: SourceToken, focus: string | null) =>
    ['graph', source, focus] as const,
  resource: (resourceId: string, source: SourceToken) =>
    ['resource', resourceId, source] as const,
  history: (offset: number, limit: number) => ['history', offset, limit] as const,
  commit: (hash: string) => ['commit', hash] as const,
  network: ['network'] as const,
  adminSettings: ['adminSettings'] as const,
  adminChecks: ['adminChecks'] as const,
  adminAgentChecks: ['adminAgentChecks'] as const,
  adminAgent: ['adminAgent'] as const,
  adminModels: ['adminModels'] as const,
};
