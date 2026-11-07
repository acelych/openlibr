// @vitest-environment node
import {
  createServer as createHttpServer,
  type IncomingHttpHeaders,
  type IncomingMessage,
  type Server,
} from 'node:http';
import type { AddressInfo } from 'node:net';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
  createServer as createViteServer,
  mergeConfig,
  type ViteDevServer,
} from 'vite';
import viteConfig from '../vite.config';

interface ReceivedRequest {
  method: string | undefined;
  url: string | undefined;
  headers: IncomingHttpHeaders;
  body: string;
}

async function readBody(request: IncomingMessage): Promise<string> {
  const chunks: Buffer[] = [];
  for await (const chunk of request) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  return Buffer.concat(chunks).toString('utf8');
}

function addressOf(server: Server): AddressInfo {
  const address = server.address();
  if (address === null || typeof address === 'string') {
    throw new Error('expected a TCP address');
  }
  return address;
}

let backend: Server | undefined;
let vite: ViteDevServer | undefined;
let backendPort!: number;
let viteOrigin!: string;
let viteHost!: string;
const received: ReceivedRequest[] = [];

beforeAll(async () => {
  const server = createHttpServer(async (request, response) => {
    received.push({
      method: request.method,
      url: request.url,
      headers: request.headers,
      body: await readBody(request),
    });
    response.writeHead(200, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ ok: true }));
  });
  backend = server;
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  backendPort = addressOf(server).port;

  vite = await createViteServer(
    mergeConfig(viteConfig, {
      configFile: false,
      root: process.cwd(),
      logLevel: 'silent',
      server: {
        port: 0,
        proxy: {
          '/api': {
            target: `http://127.0.0.1:${backendPort}`,
          },
        },
      },
    }),
  );
  await vite.listen();
  const address = vite.httpServer?.address();
  if (address === null || address === undefined || typeof address === 'string') {
    throw new Error('expected the Vite proxy to listen on a TCP port');
  }
  viteOrigin = `http://127.0.0.1:${address.port}`;
  viteHost = `127.0.0.1:${address.port}`;
});

afterAll(async () => {
  await vite?.close();
  const activeBackend = backend;
  if (activeBackend === undefined || !activeBackend.listening) {
    return;
  }
  await new Promise<void>((resolve, reject) => {
    activeBackend.close((error) => (error ? reject(error) : resolve()));
  });
});

describe('Vite /api proxy', () => {
  it('keeps the browser Host and Origin for a same-origin POST body', async () => {
    received.length = 0;
    const payload = JSON.stringify({
      tags: [{ id: 'tag-a', title: 'A' }],
      groups: [],
    });

    const response = await fetch(`${viteOrigin}/api/layout`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Origin: viteOrigin,
        'Sec-Fetch-Site': 'same-origin',
      },
      body: payload,
    });

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ ok: true });
    expect(received).toHaveLength(1);
    const [request] = received;
    expect(request.method).toBe('POST');
    expect(request.url).toBe('/api/layout');
    expect(request.body).toBe(payload);
    expect(request.headers.host).toBe(viteHost);
    expect(request.headers.origin).toBe(viteOrigin);
    expect(request.headers['sec-fetch-site']).toBe('same-origin');
    expect(request.headers['content-type']).toBe('application/json');
  });

  it('forwards a cross-origin Origin unchanged for the backend to reject', async () => {
    received.length = 0;
    const payload = JSON.stringify({ tags: [], groups: [] });

    const response = await fetch(`${viteOrigin}/api/layout`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Origin: 'http://evil.example',
        'Sec-Fetch-Site': 'cross-site',
      },
      body: payload,
    });

    expect(response.status).toBe(200);
    expect(received).toHaveLength(1);
    const [request] = received;
    expect(request.headers.host).toBe(viteHost);
    expect(request.headers.origin).toBe('http://evil.example');
    expect(request.headers['sec-fetch-site']).toBe('cross-site');
    expect(request.body).toBe(payload);
  });
});
