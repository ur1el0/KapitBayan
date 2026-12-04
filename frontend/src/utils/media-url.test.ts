import { describe, expect, it } from 'vitest';
import { getMediaUrl, sanitizeImageUrl } from './media-url';

describe('media-url sanitization', () => {
    it('allows http, https, and same-origin blob URLs', () => {
        expect(sanitizeImageUrl('https://res.cloudinary.com/demo/image/upload/sample.png')).toBe(
            'https://res.cloudinary.com/demo/image/upload/sample.png',
        );
        expect(sanitizeImageUrl(`${window.location.origin}/media/announcements/a.png`)).toBe(
            `${window.location.origin}/media/announcements/a.png`,
        );
        const blobUrl = `blob:${window.location.origin}/1234-5678`;
        expect(sanitizeImageUrl(blobUrl)).toBe(blobUrl);
    });

    it('rejects javascript, data, and vbscript URLs', () => {
        expect(sanitizeImageUrl('javascript:alert(1)')).toBeNull();
        expect(sanitizeImageUrl('data:image/svg+xml,<svg onload=alert(1)>')).toBeNull();
        expect(sanitizeImageUrl('vbscript:msgbox(1)')).toBeNull();
        expect(getMediaUrl('javascript:alert(1)')).toBeNull();
        expect(getMediaUrl('data:text/html,<script>alert(1)</script>')).toBeNull();
    });

    it('resolves relative media paths safely against baseUrl', () => {
        expect(getMediaUrl('/media/profile_pictures/a.png', 'https://api.example.com/api/v1')).toBe(
            'https://api.example.com/media/profile_pictures/a.png',
        );
    });
});
