import { afterEach, describe, expect, it, vi } from 'vitest';
import worker, { type WorkerEnv } from './index';

describe('Cloudflare Worker same-origin SPA + /api/* proxy', () => {
    const originalFetch = globalThis.fetch;

    afterEach(() => {
        globalThis.fetch = originalFetch;
        vi.restoreAllMocks();
    });

    it('proxies /api/* requests to BACKEND_ORIGIN and preserves status and cookies', async () => {
        const fetchMock = vi.fn().mockResolvedValue(
            new Response(JSON.stringify({ status: 'live' }), {
                status: 200,
                headers: {
                    'content-type': 'application/json',
                    'set-cookie': 'refresh_token=abc; HttpOnly; SameSite=Strict',
                },
            }),
        );
        globalThis.fetch = fetchMock;

        const env: WorkerEnv = {
            BACKEND_ORIGIN: 'https://kapitbayan-api.koyeb.app/',
            ASSETS: { fetch: vi.fn() },
        };

        const req = new Request('https://kapitbayan.workers.dev/api/v1/health/live/?format=json', {
            method: 'GET',
            headers: { accept: 'application/json' },
        });

        const res = await worker.fetch(req, env);
        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({ status: 'live' });
        expect(res.headers.get('set-cookie')).toContain('refresh_token=abc');
        expect(fetchMock).toHaveBeenCalledWith(
            'https://kapitbayan-api.koyeb.app/api/v1/health/live/?format=json',
            expect.objectContaining({ method: 'GET', redirect: 'manual' }),
        );
    });

    it('returns a 503 JSON fallback when the upstream backend is unreachable or cold-starting', async () => {
        globalThis.fetch = vi.fn().mockRejectedValue(new Error('connect ETIMEDOUT'));

        const env: WorkerEnv = {
            BACKEND_ORIGIN: 'https://kapitbayan-api.koyeb.app',
            ASSETS: { fetch: vi.fn() },
        };

        const req = new Request('https://kapitbayan.workers.dev/api/v1/auth/public/barangays/');
        const res = await worker.fetch(req, env);

        expect(res.status).toBe(503);
        expect(res.headers.get('retry-after')).toBe('5');
        expect(await res.json()).toEqual({
            detail: 'Backend service is starting up or temporarily unavailable. Please retry.',
        });
    });

    it('fails over to FALLBACK_BACKEND_ORIGIN when primary returns 503 and preserves POST body', async () => {
        const fetchMock = vi.fn()
            .mockResolvedValueOnce(new Response('Service Suspended', { status: 503 }))
            .mockResolvedValueOnce(new Response(JSON.stringify({ access: 'tok' }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
            }));
        globalThis.fetch = fetchMock;

        const env: WorkerEnv = {
            BACKEND_ORIGIN: 'https://gridy.onrender.com',
            FALLBACK_BACKEND_ORIGIN: 'https://kapitbayan-api.koyeb.app/',
            ASSETS: { fetch: vi.fn() },
        };

        const req = new Request('https://kapitbayan.workers.dev/api/v1/auth/login/', {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ username: 'resident1' }),
        });

        const res = await worker.fetch(req, env);
        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({ access: 'tok' });
        expect(fetchMock).toHaveBeenCalledTimes(2);
        expect(fetchMock.mock.calls[0][0]).toBe('https://gridy.onrender.com/api/v1/auth/login/');
        expect(fetchMock.mock.calls[1][0]).toBe('https://kapitbayan-api.koyeb.app/api/v1/auth/login/');
    });

    it('fails over to FALLBACK_BACKEND_ORIGIN when primary throws a network error', async () => {
        const fetchMock = vi.fn()
            .mockRejectedValueOnce(new Error('connect ETIMEDOUT'))
            .mockResolvedValueOnce(new Response(JSON.stringify({ status: 'live' }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
            }));
        globalThis.fetch = fetchMock;

        const env: WorkerEnv = {
            BACKEND_ORIGIN: 'https://gridy.onrender.com',
            FALLBACK_BACKEND_ORIGIN: 'https://kapitbayan-api.koyeb.app',
            ASSETS: { fetch: vi.fn() },
        };

        const req = new Request('https://kapitbayan.workers.dev/api/v1/health/live/');
        const res = await worker.fetch(req, env);

        expect(res.status).toBe(200);
        expect(await res.json()).toEqual({ status: 'live' });
        expect(fetchMock).toHaveBeenCalledTimes(2);
    });

    it('serves static SPA HTML with security headers', async () => {
        const env: WorkerEnv = {
            BACKEND_ORIGIN: 'https://kapitbayan-api.koyeb.app',
            ASSETS: {
                fetch: vi.fn().mockResolvedValue(
                    new Response('<!doctype html><html></html>', {
                        status: 200,
                        headers: { 'content-type': 'text/html; charset=utf-8' },
                    }),
                ),
            },
        };

        const req = new Request('https://kapitbayan.workers.dev/login');
        const res = await worker.fetch(req, env);

        expect(res.status).toBe(200);
        expect(res.headers.get('X-Frame-Options')).toBe('DENY');
        expect(res.headers.get('Content-Security-Policy')).toContain("connect-src 'self'");
    });
});
