export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonValue[] | { [key: string]: JsonValue };

export interface Source {
  config: string | null;
  state: string | null;
  library: string | null;
  logs: string | null;
}

export interface IssueList {
  issues: string[];
}

export type LivenessStatus = 'running' | 'stopped' | 'unknown';

export interface Liveness {
  status: LivenessStatus;
  pid: number | null;
  evidence: string;
  lockHeld: boolean | null;
}

export type StageStatus = 'pending' | 'active' | 'completed' | 'stopped';

export interface Stage {
  id: string;
  label: string;
  description: string;
  actions: string[];
  status: StageStatus;
  enteredAt: string | null;
  endedAt: string | null;
}

export interface EventItem {
  timestamp: string;
  event: string;
  trigger: string | null;
  activity: string | null;
  action: string | null;
  itemId: string | null;
  invocationId: string | null;
  level: string;
  message: string;
}

export interface Elapsed {
  state: number | null;
  action: number | null;
  item: number | null;
}

export interface CurrentObservation {
  itemId?: string | null;
  invocationId?: string | null;
  processingStage?: string | null;
  runtimeStatus?: string | null;
  stateEnteredAt?: string | null;
  actionStartedAt?: string | null;
  itemStartedAt?: string | null;
  elapsed?: Elapsed | null;
  complete?: boolean | null;
  [key: string]: unknown;
}

export interface Run {
  runId: string;
  operation: string | null;
  status: string | null;
  activity: string | null;
  action: string | null;
  startedAt: string | null;
  updatedAt: string | null;
  endedAt: string | null;
  reason: JsonValue;
  current: CurrentObservation | null;
  progress: { [key: string]: JsonValue };
  checkpointPresent: boolean;
  historical: boolean;
}

export interface Counts {
  facts: number;
  derived: number;
  tags: number;
}

export interface ChangeCounts {
  added: number;
  updated: number;
  deleted: number;
}

export interface GitInfo {
  available: boolean;
  head: string | null;
  branch: string | null;
  dirty: boolean | null;
  error: string | null;
}

export interface Overview {
  configuration?: 'missing' | 'ready' | 'invalid';
  observedAt: string;
  snapshotId: string | null;
  source: Source;
  issues: string[];
  consistent: boolean;
  liveness: Liveness;
  run: Run | null;
  stages: Stage[];
  events: EventItem[];
  counts: Counts | null;
  changes: ChangeCounts | null;
  git: GitInfo;
}

export type ResourceKind = 'fact' | 'derived' | 'tag';

export interface Resource {
  id: string;
  kind: ResourceKind;
  title: string;
  fields: { [key: string]: JsonValue };
}

export type ChangeKind = 'fact' | 'derived' | 'tag';
export type ChangeDirection = 'added' | 'updated' | 'deleted';

export interface Change {
  id: string;
  kind: ChangeKind;
  change: ChangeDirection;
  title: string;
  fields: string[];
  before: Resource | null;
  after: Resource | null;
}

export interface Commit {
  hash: string;
  shortHash: string;
  parent: string | null;
  date: string;
  subject: string;
  files: string[];
}

export interface Page<T> {
  items: T[];
  total: number;
  offset: number;
  limit: number;
}

export interface RunsPage extends Page<Run> {}

export interface RunDetail {
  run: Run;
  stages: Stage[];
  events: EventItem[];
  issues: string[];
}

export type ChangeBasis = 'iteration' | 'working';

export interface ChangesResponse extends Page<Change> {
  snapshotId: string | null;
  basis: ChangeBasis;
  label: string;
  available: boolean;
  reason: string | null;
  counts: ChangeCounts;
  patch: string;
}

export interface GraphNode {
  id: string;
  kind: ResourceKind;
  title: string;
}

export interface GraphLink {
  source: string;
  target: string;
  relation: string;
  reason: string | null;
}

export interface GraphAssociation {
  tag: { id: string; kind: "tag"; title: string };
  relation: string;
  reason: string | null;
}

export interface GraphMembership {
  experience: { id: string; kind: "fact" | "derived"; title: string };
  associations: GraphAssociation[];
}

export interface GraphLayoutTag {
  id: string;
  title: string;
}

export interface GraphLayoutGroup {
  tagIds: string[];
  count: number;
}

export interface GraphLayoutPoint {
  x: number;
  y: number;
}

export interface GraphLayoutResponse {
  positions: [string, GraphLayoutPoint][];
}

export interface GraphResponse {
  snapshotId: string | null;
  nodes: GraphNode[];
  links: GraphLink[];
  memberships: GraphMembership[];
  total: number;
  truncated: boolean;
}

export interface ResourceResponse {
  snapshotId: string | null;
  resource: Resource;
}

export interface HistoryResponse extends Page<Commit> {
  head: string | null;
}

export interface CommitDetail {
  commit: Commit;
  changes: Change[];
  patch: string;
}

export type AdminJsonObject = { [key: string]: JsonValue };
export type AdminSettingsValues = AdminJsonObject;

export interface AgentProduct {
  name: string;
  description: string;
  providerRequired: boolean;
  providerId: string | null;
}

export interface AdminLibrary {
  path: string | null;
  exists: boolean;
  counts: Counts | null;
  git: boolean;
  checkpointPresent: boolean;
  writable: boolean;
  blockedReason: string | null;
}

export interface SettingsView {
  configPath: string;
  exists: boolean;
  revision: string | null;
  values: AdminSettingsValues;
  redactedFields: string[];
  library: AdminLibrary;
  writable: boolean;
  blockedReason: string | null;
  editableFields: string[];
}

export type AdminCheckStatus = 'ready' | 'missing' | 'unsupported' | 'unavailable';

export interface AdminCheck {
  name: string;
  status: AdminCheckStatus;
  detail: string;
}

export interface AdminChecks {
  checks: AdminCheck[];
}

export interface AgentModelEntry {
  selector: string;
  label: string;
  provider: string;
  name: string;
  reasoning: string | null;
  contextWindow: number | null;
}

export interface AdminModels {
  harness: string | null;
  sourceRevision: number | null;
  available: boolean;
  stale: boolean;
  discoveredAt: string | null;
  models: string[];
  entries: AgentModelEntry[];
  reason: string | null;
}

export interface AgentProviderModel {
  name: string;
  reasoning?: string;
  context_window?: number;
  max_tokens?: number;
}

export interface AgentProvider {
  gateway: string;
  api_key: string;
  models: AgentProviderModel[];
}

export type AgentProviderConfig = { [name: string]: AgentProvider };

export interface AgentHarnessView {
  name: string;
}

export interface AgentSettingsView {
  configPath: string;
  contextsPath: string;
  exists: boolean;
  revision: string | null;
  writable: boolean;
  blockedReason: string | null;
  values: AdminJsonObject | null;
  redactedFields: string[];
  harness: AgentHarnessView | null;
  models: AdminModels;
  contexts: string[];
  products: AgentProduct[];
  fieldNotes?: Record<string, string>;
  problem?: string;
}

export interface LibraryMutation {
  path: string;
  status: string;
  counts: Counts;
  git: boolean;
  settings: SettingsView;
}

export type NetworkStatus = 'observed' | 'idle' | 'unavailable';

export interface ProcessInfo {
  pid: number;
  parentPid: number | null;
  name: string;
  status: string;
  startedAt: string | null;
}

export interface ConnectionInfo {
  pid: number;
  process: string;
  local: string;
  remote: string;
  state: string;
}

export interface InterfaceInfo {
  name: string;
  state: string;
  rxBytes: number;
  txBytes: number;
  rxRate: number | null;
  txRate: number | null;
}

export interface NetworkResponse {
  observedAt: string;
  status: NetworkStatus;
  label: string;
  liveness: Liveness;
  processes: ProcessInfo[];
  connections: ConnectionInfo[];
  interfaces: InterfaceInfo[];
  issues: string[];
  note: string;
}
