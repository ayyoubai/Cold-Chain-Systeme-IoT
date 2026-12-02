from django.contrib import admin
from django.db.models import Q

from .models import Dht11, Incident, IncidentReceipt, IncidentComment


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


admin.site.register(Dht11)