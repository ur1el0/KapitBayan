import os
import tempfile
from pathlib import Path

from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient


class ProtectedMediaViewSecurityTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.media_root = Path(self.temp_dir.name) / "media"
        self.media_root.mkdir()
        self.outside_file = Path(self.temp_dir.name) / "outside-secret.txt"
        self.outside_file.write_text("top-secret", encoding="utf-8")

        (self.media_root / "announcements").mkdir()
        (self.media_root / "announcements" / "banner.png").write_bytes(b"\x89PNG\r\n\x1a\n")

        (self.media_root / "resident_ids").mkdir()
        (self.media_root / "resident_ids" / "id.png").write_bytes(b"private-id")

        (self.media_root / "unlisted_private").mkdir()
        (self.media_root / "unlisted_private" / "doc.txt").write_text("unlisted", encoding="utf-8")

        symlink_path = self.media_root / "announcements" / "escape.txt"
        os.symlink(self.outside_file, symlink_path)

    def test_serves_allowlisted_public_media_with_security_headers(self):
        with override_settings(MEDIA_ROOT=str(self.media_root)):
            response = self.client.get("/media/announcements/banner.png")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["Content-Security-Policy"], "default-src 'none'; sandbox")
        self.assertEqual(b"".join(response.streaming_content), b"\x89PNG\r\n\x1a\n")

    def test_blocks_sensitive_and_unlisted_directories_fail_closed(self):
        with override_settings(MEDIA_ROOT=str(self.media_root)):
            for blocked_path in (
                "/media/resident_ids/id.png",
                "/media/unlisted_private/doc.txt",
            ):
                with self.subTest(path=blocked_path):
                    response = self.client.get(blocked_path)
                    self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_blocks_path_traversal_and_symlink_escape(self):
        with override_settings(MEDIA_ROOT=str(self.media_root)):
            for attack_path in (
                "/media/../outside-secret.txt",
                "/media/announcements/../../outside-secret.txt",
                "/media/announcements/escape.txt",
            ):
                with self.subTest(path=attack_path):
                    response = self.client.get(attack_path)
                    self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
