import type { GraphLink, GraphNode } from '../api/types';
import {
  layoutHypergraph,
  type HypergraphLayoutOptions,
  type LayoutPoint,
} from './hypergraphLayout';

export interface HypergraphWorkerRequest {
  requestId: string;
  nodes: GraphNode[];
  links: GraphLink[];
  options?: HypergraphLayoutOptions;
}

export interface HypergraphWorkerSuccess {
  requestId: string;
  positions: [string, LayoutPoint][];
}

export interface HypergraphWorkerFailure {
  requestId: string;
  message: string;
}

export type HypergraphWorkerResponse =
  | HypergraphWorkerSuccess
  | HypergraphWorkerFailure;

export function handleHypergraphWorkerRequest(
  request: HypergraphWorkerRequest,
): HypergraphWorkerResponse {
  try {
    const layout = layoutHypergraph(
      request.nodes,
      request.links,
      request.options,
    );
    return {
      requestId: request.requestId,
      positions: [...layout.entries()],
    };
  } catch (error) {
    return {
      requestId: request.requestId,
      message: error instanceof Error ? error.message : String(error),
    };
  }
}

interface WorkerScope {
  onmessage: ((event: { data: HypergraphWorkerRequest }) => void) | null;
  postMessage: (message: HypergraphWorkerResponse) => void;
}

const scope = globalThis as unknown as WorkerScope;

scope.onmessage = (event) => {
  scope.postMessage(handleHypergraphWorkerRequest(event.data));
};
