import os

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.http import FileResponse, Http404
from django.utils._os import safe_join
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView


class ProtectedMediaView(APIView):
    """
    Serves public media files securely with fail-closed directory allowlisting.
    Sensitive government IDs, billings, blotters, payment proofs, and onboarding
    records remain inaccessible under RA 10173.
    """

    permission_classes = [AllowAny]

    # Explicit allowlist of public, non-PII media prefixes (fail-closed)
    PUBLIC_DIRECTORIES = (
        "barangay_logos/",
        "profile_pictures/",
        "announcements/",
        "issue_reports/",
    )

    def get(self, request, path):
        if not path or "\x00" in path or not hasattr(settings, "MEDIA_ROOT"):
            raise Http404("File not found.")

        document_root = os.path.realpath(settings.MEDIA_ROOT)
        try:
            joined_path = safe_join(document_root, path)
        except (SuspiciousFileOperation, ValueError):
            raise Http404("Invalid file path.")

        file_path = os.path.realpath(joined_path)
        root_prefix = document_root if document_root.endswith(os.sep) else document_root + os.sep
        if not file_path.startswith(root_prefix):
            raise Http404("Invalid file path.")

        relative_path = os.path.relpath(file_path, document_root).replace(os.sep, "/")
        relative_lower = relative_path.lower()
        if not any(relative_lower.startswith(directory) for directory in self.PUBLIC_DIRECTORIES):
            raise Http404("File not found.")

        if not os.path.isfile(file_path):
            raise Http404("File not found.")

        response = FileResponse(open(file_path, "rb"))
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "default-src 'none'; sandbox"
        return response
