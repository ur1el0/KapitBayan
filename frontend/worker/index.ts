export interface WorkerEnv {
    ASSETS: {
        fetch(request: Request): Promise<Response>;
    };
    BACKEND_ORIGIN?: string;
    FALLBACK_BACKEND_ORIGIN?: string;
}

const SECURITY_HEADERS: Record<string, string> = {
    'Content-Security-Policy':
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data: blob: https://res.cloudinary.com; connect-src 'self' ws: wss:; frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self';",
    'X-Frame-Options': 'DENY',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'strict-origin-when-cross-origin',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
};

const UPSTREAM_TIMEOUT_MS = 30_000;
const MAX_PROXY_BODY_BYTES = 10 * 1024 * 1024;

function withSecurityHeaders(response: Response): Response {
    const headers = new Headers(response.headers);
    headers.set('X-Content-Type-Options', 'nosniff');

    const contentType = response.headers.get('content-type') ?? '';
    if (contentType.includes('text/html')) {
        for (const [key, value] of Object.entries(SECURITY_HEADERS)) {
            headers.set(key, value);
        }
    }

    return new Response(response.body, {
        status: response.status,
        statusText: response.statusText,
        headers,
    });
}

const FAILOVER_STATUSES = new Set([502, 503, 504]);

function normalizeOrigin(origin?: string): string {
    return (origin ?? '').trim().replace(/\/+$/, '');
}

async function fetchUpstream(
    origin: string,
    incomingUrl: URL,
    method: string,
    headers: Headers,
    bodyBytes: ArrayBuffer | undefined,
): Promise<Response> {
    const targetUrl = `${origin}${incomingUrl.pathname}${incomingUrl.search}`;
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), UPSTREAM_TIMEOUT_MS);

    try {
        const init: RequestInit = {
            method,
            headers,
            redirect: 'manual',
            signal: controller.signal,
        };
        if (bodyBytes !== undefined) {
            init.body = bodyBytes;
        }
        return await fetch(targetUrl, init);
    } finally {
        clearTimeout(timeoutId);
    }
}

async function proxyApiRequest(request: Request, env: WorkerEnv): Promise<Response> {
    const primaryOrigin = normalizeOrigin(env.BACKEND_ORIGIN);
    const fallbackOrigin = normalizeOrigin(env.FALLBACK_BACKEND_ORIGIN);
    const candidates = [primaryOrigin, fallbackOrigin].filter(
        (origin, idx, arr) => origin.length > 0 && arr.indexOf(origin) === idx,
    );

    if (candidates.length === 0) {
        return Response.json(
            { detail: 'BACKEND_ORIGIN is not configured.' },
            { status: 503, headers: { 'Cache-Control': 'no-store' } },
        );
    }

    const incomingUrl = new URL(request.url);
    const headers = new Headers(request.headers);
    headers.delete('host');
    headers.set('x-forwarded-host', incomingUrl.host);
    headers.set('x-forwarded-proto', incomingUrl.protocol.replace(':', ''));

    const hasBody = request.method !== 'GET' && request.method !== 'HEAD';
    if (hasBody) {
        const contentLengthHeader = request.headers.get('content-length');
        const declaredLength = contentLengthHeader ? Number(contentLengthHeader) : NaN;
        if (Number.isFinite(declaredLength) && declaredLength > MAX_PROXY_BODY_BYTES) {
            return Response.json(
                { detail: 'Request payload exceeds the 10 MB proxy limit.' },
                { status: 413, headers: { 'Cache-Control': 'no-store' } },
            );
        }
    }
    const bodyBytes = hasBody ? await request.arrayBuffer() : undefined;
    if (bodyBytes && bodyBytes.byteLength > MAX_PROXY_BODY_BYTES) {
        return Response.json(
            { detail: 'Request payload exceeds the 10 MB proxy limit.' },
            { status: 413, headers: { 'Cache-Control': 'no-store' } },
        );
    }

    let lastResponse: Response | null = null;
    for (let i = 0; i < candidates.length; i += 1) {
        const origin = candidates[i];
        const hasFallback = i < candidates.length - 1;
        try {
            const upstreamResponse = await fetchUpstream(
                origin,
                incomingUrl,
                request.method,
                headers,
                bodyBytes,
            );
            if (hasFallback && FAILOVER_STATUSES.has(upstreamResponse.status)) {
                lastResponse = upstreamResponse;
                continue;
            }
            return new Response(upstreamResponse.body, {
                status: upstreamResponse.status,
                statusText: upstreamResponse.statusText,
                headers: upstreamResponse.headers,
            });
        } catch {
            if (hasFallback) {
                continue;
            }
        }
    }

    if (lastResponse) {
        return new Response(lastResponse.body, {
            status: lastResponse.status,
            statusText: lastResponse.statusText,
            headers: lastResponse.headers,
        });
    }

    return Response.json(
        { detail: 'Backend service is starting up or temporarily unavailable. Please retry.' },
        { status: 503, headers: { 'Cache-Control': 'no-store', 'Retry-After': '5' } },
    );
}

export default {
    async fetch(request: Request, env: WorkerEnv): Promise<Response> {
        const url = new URL(request.url);
        if (url.pathname.startsWith('/api/')) {
            return proxyApiRequest(request, env);
        }

        const assetResponse = await env.ASSETS.fetch(request);
        return withSecurityHeaders(assetResponse);
    },
};
