from django.contrib import admin
from django.db.models import Q

from .models import (
    AlertEscalation,
    Dht11,
    Incident,
    IncidentComment,
    IncidentReceipt,
    OperatorAlert,
    OperatorProfile,
)


@admin.register(Incident)
class IncidentAdmin(admin.ModelAdmin):
    list_display = ('id', 'title', 'severity', 'status', 'created_at')
    list_filter = ('severity', 'status')

    def get_queryset(self, request):
        # Les incidents archivés ou résolus ne sont pas affichés ici.
        return super().get_queryset(request).exclude(
            Q(is_archived=True) | Q(status='resolved')
        )


@admin.register(IncidentReceipt)
class IncidentReceiptAdmin(admin.ModelAdmin):
    def get_queryset(self, request):
        return super().get_queryset(request).exclude(
            Q(incident__is_archived=True) | Q(incident__status='resolved')
        )


@admin.register(IncidentComment)
class IncidentCommentAdmin(admin.ModelAdmin):
    def get_queryset(self, request):
        return super().get_queryset(request).exclude(
            Q(incident__is_archived=True) | Q(incident__status='resolved')
        )


class OperatorProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'rank', 'telegram_chat_id', 'phone')
    list_editable = ('rank', 'telegram_chat_id', 'phone')
    ordering = ('rank',)


class OperatorAlertAdmin(admin.ModelAdmin):
    list_display = (
        'incident', 'operator', 'stage', 'attempt',
        'channel', 'status', 'sent_at'
    )
    list_filter = ('status', 'operator', 'stage')
    search_fields = ('incident__title', 'operator__username', 'message')


class AlertEscalationAdmin(admin.ModelAdmin):
    list_display = (
        'incident', 'stage', 'attempt', 'is_active',
        'next_send_at', 'started_at'
    )
    list_filter = ('is_active', 'stage')


admin.site.register(Dht11)
admin.site.register(OperatorProfile, OperatorProfileAdmin)
admin.site.register(OperatorAlert, OperatorAlertAdmin)
admin.site.register(AlertEscalation, AlertEscalationAdmin)