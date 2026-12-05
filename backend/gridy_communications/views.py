import logging
from rest_framework import mixins, viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import PermissionDenied
from drf_spectacular.utils import extend_schema
from gridy_auth.models import User
from gridy_auth.permissions import IsBarangayOfficial
from gridy_communications.models import (
    Announcement,
    ActivitySchedule,
    FCMDevice,
    EmergencyHotline,
    FAQ,
    AdminNotification,
    ResidentNotification,
)
from gridy_communications.serializers import (
    AnnouncementSerializer,
    PublicAnnouncementSerializer,
    ActivityScheduleSerializer,
    FCMDeviceSerializer,
    EmergencyHotlineSerializer,
    FAQSerializer,
    AdminNotificationSerializer,
    AdminNotificationReadSerializer,
    ResidentNotificationSerializer,
    ResidentNotificationReadSerializer,
)
from gridy_communications.tasks import send_announcement_notification_task

logger = logging.getLogger(__name__)


class PublicAnnouncementListView(APIView):
    permission_classes = [permissions.AllowAny]
    throttle_scope = "public_read"

    @extend_schema(responses=PublicAnnouncementSerializer(many=True))
    def get(self, request, barangay_id):
        announcements = Announcement.objects.select_related("created_by").filter(
            created_by__barangay_id=barangay_id,
        ).order_by("-is_pinned", "-created_at")[:50]
        return Response(
            PublicAnnouncementSerializer(
                announcements,
                many=True,
                context={"request": request},
            ).data
        )


class PublicAnnouncementDetailView(APIView):
    permission_classes = [permissions.AllowAny]
    throttle_scope = "public_read"

    @extend_schema(responses=PublicAnnouncementSerializer)
    def get(self, request, announcement_id):
        try:
            announcement = Announcement.objects.select_related("created_by").get(id=announcement_id)
        except Announcement.DoesNotExist:
            return Response(
                {"detail": "Announcement not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(
            PublicAnnouncementSerializer(
                announcement,
                context={"request": request},
            ).data
        )


class ActivityScheduleViewSet(viewsets.ModelViewSet):
    lookup_value_regex = r"\d+"
    serializer_class = ActivityScheduleSerializer

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return ActivitySchedule.objects.none()
            
        if not user.barangay_id:
            return ActivitySchedule.objects.none()
            
        return ActivitySchedule.objects.filter(created_by__barangay_id=user.barangay_id).order_by('event_datetime', 'created_at')

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            # Anyone logged in (Resident or Official) can read
            return [permissions.IsAuthenticated()]
        # Only officials can write (create, update, delete)
        return [IsBarangayOfficial()]

    def perform_create(self, serializer):
        user = self.request.user
        if not user.barangay_id:
            raise PermissionDenied("A barangay assignment is required to schedule activities.")
        serializer.save(created_by=user)



class AnnouncementViewSet(viewsets.ModelViewSet):
    lookup_value_regex = r"\d+"
    serializer_class = AnnouncementSerializer

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return Announcement.objects.none()
            
        if not user.barangay_id:
            return Announcement.objects.none()
            
        return Announcement.objects.filter(created_by__barangay_id=user.barangay_id).order_by('-is_pinned', '-created_at')

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            return [permissions.IsAuthenticated()]
        return [IsBarangayOfficial()]

    def perform_create(self, serializer):
        user = self.request.user
        if not user.barangay_id:
            raise PermissionDenied("A barangay assignment is required to publish announcements.")
        instance = serializer.save(created_by=user)
        try:
            # A global topic could reach residents in unrelated barangays. Fan out
            # only to opted-in residents belonging to this announcement's tenant.
            send_announcement_notification_task.delay(
                barangay_id=user.barangay_id,
                announcement_id=instance.id,
                title=instance.title,
            )
        except Exception as e:
            logger.error(
                "Announcement FCM notification failed for record %s (%s).",
                instance.id,
                type(e).__name__,
            )

class FCMDeviceViewSet(viewsets.ModelViewSet):
    lookup_value_regex = r"\d+"
    serializer_class = FCMDeviceSerializer
    
    def get_permissions(self):
        return [permissions.IsAuthenticated()]

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return FCMDevice.objects.none()
            
        # Security: Everyone (even Admins) should only be able to view/manage THEIR OWN mobile devices
        return FCMDevice.objects.filter(user=user)

    # Clean up any existing records matching the token to prevent duplicate key crashes 
    def create(self, request, *args, **kwargs):
        token = request.data.get('token')
        if token:
            FCMDevice.objects.filter(token=token).delete()
        return super().create(request, *args, **kwargs)

    # Security: Force the device to belong to the logged-in user!
    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class EmergencyHotlineViewSet(viewsets.ModelViewSet):
    lookup_value_regex = r"\d+"
    serializer_class = EmergencyHotlineSerializer

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return EmergencyHotline.objects.none()
        
        if not user.barangay_id:
            return EmergencyHotline.objects.none()
        
        # Base query: scope to the user's barangay
        qs = EmergencyHotline.objects.filter(created_by__barangay_id=user.barangay_id)

        # Security: Residents only see the active hotlines; Officials see everything (to toggle them)
        if user.role == User.Role.RESIDENT:
            qs = qs.filter(is_active=True)

        return qs

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            # Residents can read the hotline directory
            return [permissions.IsAuthenticated()]
        # Only Officials can manage (create, edit, delete)
        return [IsBarangayOfficial()]
    
    def perform_create(self, serializer):
        user = self.request.user
        if not user.barangay_id:
            raise PermissionDenied("A barangay assignment is required to create emergency hotlines.")
        serializer.save(created_by=user)

class FAQManagerPermission(permissions.BasePermission):
    """Only assigned Barangay Admins manage local resident FAQs."""

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.role == User.Role.ADMIN
            and user.barangay_id
        )


class FAQViewSet(viewsets.ModelViewSet):
    lookup_value_regex = r"\d+"
    serializer_class = FAQSerializer

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return FAQ.objects.none()

        if not user.barangay_id:
            return FAQ.objects.none()
        faqs = FAQ.objects.select_related('barangay').filter(barangay_id=user.barangay_id)

        if user.role == User.Role.RESIDENT:
            return faqs.filter(
                audience=FAQ.Audience.RESIDENT,
                is_published=True,
            )

        if user.role == User.Role.ADMIN:
            return faqs.filter(audience=FAQ.Audience.RESIDENT)

        if user.role == User.Role.FIELD_OFFICIAL:
            return faqs.filter(
                audience=FAQ.Audience.STAFF,
                is_published=True,
            )

        return FAQ.objects.none()

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            return [permissions.IsAuthenticated()]
        return [FAQManagerPermission()]

    def perform_create(self, serializer):
        user = self.request.user
        audience = serializer.validated_data.get('audience', FAQ.Audience.STAFF)
        if user.role == User.Role.ADMIN:
            if not user.barangay_id:
                raise PermissionDenied("A Barangay assignment is required to manage local FAQs.")
            if audience != FAQ.Audience.RESIDENT:
                raise PermissionDenied("Barangay admins can create resident FAQs only.")
            serializer.save(barangay_id=user.barangay_id, audience=FAQ.Audience.RESIDENT)
            return
        raise PermissionDenied("You cannot manage FAQs.")

    def perform_update(self, serializer):
        user = self.request.user
        instance = serializer.instance
        audience = serializer.validated_data.get('audience', instance.audience)
        if user.role == User.Role.ADMIN:
            if instance.barangay_id != user.barangay_id or instance.audience != FAQ.Audience.RESIDENT:
                raise PermissionDenied("You can manage only resident FAQs for your Barangay.")
            if audience != FAQ.Audience.RESIDENT:
                raise PermissionDenied("Barangay admins can manage resident FAQs only.")
            serializer.save(barangay_id=user.barangay_id)
            return
        raise PermissionDenied("You cannot manage FAQs.")

    def perform_destroy(self, instance):
        user = self.request.user
        if user.role == User.Role.ADMIN:
            if instance.barangay_id != user.barangay_id or instance.audience != FAQ.Audience.RESIDENT:
                raise PermissionDenied("You can manage only resident FAQs for your Barangay.")
        else:
            raise PermissionDenied("You cannot manage FAQs.")
        instance.delete()
    
class IsAdminNotificationRecipient(permissions.BasePermission):
    """Allow Barangay Admins to access their own notifications."""

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.role == User.Role.ADMIN
            and user.barangay_id is not None
        )


class AdminNotificationViewSet(
    mixins.ListModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    lookup_value_regex = r"\d+"
    serializer_class = AdminNotificationSerializer
    permission_classes = [permissions.IsAuthenticated, IsAdminNotificationRecipient]
    http_method_names = ['get', 'patch', 'delete', 'post', 'head', 'options']

    def get_serializer_class(self):
        if self.action in {'update', 'partial_update'}:
            return AdminNotificationReadSerializer
        return AdminNotificationSerializer

    def get_queryset(self):
        # Notifications remain owner-scoped and tenant-role guarded.
        return AdminNotification.objects.filter(user=self.request.user)
    
    @action(detail=False, methods=['post'])
    def mark_all_read(self, request):
        # Custom endpoint to clear the notification bell badge
        self.get_queryset().filter(is_read=False).update(is_read=True)
        return Response({"status": "success", "message": "All notifications marked as read."})

    @action(detail=False, methods=['get'])
    def unread_count(self, request):
        return Response({"count": self.get_queryset().filter(is_read=False).count()})


class ResidentNotificationViewSet(
    mixins.ListModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Expose a resident's alerts and allow them to mark only their own as read."""

    lookup_value_regex = r"\d+"
    serializer_class = ResidentNotificationSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = None
    http_method_names = ["get", "patch", "head", "options"]

    def get_serializer_class(self):
        if self.action in {"update", "partial_update"}:
            return ResidentNotificationReadSerializer
        return ResidentNotificationSerializer

    def get_queryset(self):
        notifications = ResidentNotification.objects.filter(
            user=self.request.user,
        ).order_by('-created_at', '-id')
        # Bound list payloads, but leave detail lookups unsliced so the
        # resident can mark any returned notification as read.
        return notifications[:100] if self.action == "list" else notifications
