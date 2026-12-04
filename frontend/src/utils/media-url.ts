const SAFE_REMOTE_PROTOCOLS = new Set(['http:', 'https:']);

export function sanitizeImageUrl(url: string | null | undefined): string | null {
    if (!url) return null;
    const trimmed = url.trim();
    if (!trimmed) return null;

    try {
        const parsed = new URL(trimmed, window.location.origin);
        if (SAFE_REMOTE_PROTOCOLS.has(parsed.protocol)) {
            return parsed.toString();
        }
        if (parsed.protocol === 'blob:') {
            const blobOrigin = new URL(parsed.pathname, window.location.origin).origin;
            if (blobOrigin === window.location.origin) {
                return parsed.toString();
            }
        }
        return null;
    } catch {
        return null;
    }
}

export function getMediaUrl(path: string | null | undefined, baseUrl?: string): string | null {
    if (!path) return null;
    const trimmed = path.trim();
    if (!trimmed) return null;

    if (/^[a-zA-Z][a-zA-Z\d+.-]*:/.test(trimmed)) {
        return sanitizeImageUrl(trimmed);
    }

    try {
        const origin = new URL(baseUrl || window.location.origin, window.location.origin).origin;
        const resolved = new URL(trimmed, origin).toString();
        return sanitizeImageUrl(resolved);
    } catch {
        return null;
    }
}
