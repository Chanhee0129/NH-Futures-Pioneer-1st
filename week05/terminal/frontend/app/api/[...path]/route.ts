// Server-side proxy to the Python backend. The access token is attached here, on the server,
// so it never reaches the browser. Only GET is exported: every other method gets 405 from Next.
import { readFileSync } from 'node:fs';
import path from 'node:path';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

const BACKEND = process.env.THESIS_BACKEND_URL ?? 'http://127.0.0.1:8710';
const PORT = process.env.THESIS_FRONTEND_PORT ?? '3005';
const ALLOWED_HOSTS = new Set([`127.0.0.1:${PORT}`, `localhost:${PORT}`]);

function token(): string {
  if (process.env.THESIS_TERMINAL_TOKEN) return process.env.THESIS_TERMINAL_TOKEN;
  return readFileSync(path.join(process.cwd(), '..', '.runtime', 'token'), 'utf8').trim();
}

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
  });
}

export async function GET(req: Request, ctx: { params: Promise<{ path: string[] }> }) {
  if (!ALLOWED_HOSTS.has(req.headers.get('host') ?? '')) {
    return json(403, { status: 'ERROR', error: 'HOST_NOT_ALLOWED' });
  }
  const { path: parts } = await ctx.params;
  const url = `${BACKEND}/api/${parts.map(encodeURIComponent).join('/')}${new URL(req.url).search}`;
  const headers: Record<string, string> = {};
  try {
    headers['x-terminal-token'] = token();
  } catch {
    return json(503, { status: 'ERROR', error: 'BACKEND_TOKEN_UNAVAILABLE' });
  }
  const lastEventId = req.headers.get('last-event-id');
  if (lastEventId) headers['last-event-id'] = lastEventId;
  try {
    const upstream = await fetch(url, { headers, cache: 'no-store', signal: req.signal });
    return new Response(upstream.body, {
      status: upstream.status,
      headers: {
        'content-type': upstream.headers.get('content-type') ?? 'application/json',
        'cache-control': 'no-store, no-transform',
        'x-accel-buffering': 'no',
      },
    });
  } catch {
    return json(503, { status: 'ERROR', error: 'BACKEND_UNREACHABLE' });
  }
}
