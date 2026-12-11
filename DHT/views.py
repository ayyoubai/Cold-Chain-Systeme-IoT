import csv
import io
import json
import os
from datetime import timedelta, datetime, time
from functools import wraps

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Min, Max, Q
from django.http import JsonResponse, HttpResponse, FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from . import alerts
from .forms import OperatorForm, OperatorEditForm, TeamCommentForm
from .models import (
    AlertEscalation,
    Dht11,
    Incident,
    IncidentMeasurement,
    IncidentReceipt,
    IncidentComment,
    OperatorAlert,
    OperatorProfile,
    TeamComment,
)


# =====================================================
# 1. CONTRÔLE DES ACCÈS
# =====================================================

def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


def operator_required(view):
    @wraps(view)
    @login_required
    def wrapped(request, *args, **kwargs):
        if request.user.is_staff or request.user.is_superuser:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


def _current_receipt(incident):
    """
    Accusé de réception du cycle d'alerte en cours.

    Un incident peut être acquitté, puis une nouvelle anomalie relance
    la chaîne : l'ancien accusé ne concerne plus le cycle courant.
    """
    receipt = incident.receipts.select_related('operator').order_by(
        '-received_at'
    ).first()

    if receipt is None:
        return None

    escalation = getattr(incident, 'escalation', None)

    if escalation and receipt.received_at < escalation.started_at:
        return None

    return receipt


# =====================================================
# 2. AUTHENTIFICATION
# =====================================================

def login_view(request):

    if request.user.is_authenticated:
        return redirect('incidents-dashboard')

    error = ''

    if request.method == 'POST':

        user = authenticate(
            request,
            username=request.POST.get('username'),
            password=request.POST.get('password')
        )

        if user:
            login(request, user)
            return redirect('incidents-dashboard')

        error = 'Identifiant ou mot de passe incorrect.'

    return render(request, 'DHT/login.html', {
        'error': error
    })


def logout_view(request):
    logout(request)
    return redirect('login')


# =====================================================
# 3. FILTRAGE PAR DATE
# =====================================================

def _filter_dates(queryset, request, field='created_at'):

    start = request.GET.get('start', '').strip()
    end = request.GET.get('end', '').strip()

    if start:
        queryset = queryset.filter(
            **{f'{field}__date__gte': start[:10]}
        )

    if end:
        queryset = queryset.filter(
            **{f'{field}__date__lte': end[:10]}
        )

    return queryset, start, end


# =====================================================
# 4. TABLEAU DE BORD
# =====================================================

@login_required
def dashboard(request):

    # Fait progresser les relances même sans cron : chaque ouverture
    # de page vérifie les alertes arrivées à échéance.
    alerts.ensure_operator_profiles()
    alerts.check_pending_escalations()

    if request.user.is_staff:

        active_incidents = Incident.objects.filter(
            is_archived=False
        ).exclude(status='resolved')

        return render(request, 'DHT/admin_dashboard.html', {
            'operator_count': User.objects.filter(
                is_staff=False,
                is_superuser=False
            ).count(),

            'active_operator_count': User.objects.filter(
                is_staff=False,
                is_superuser=False,
                is_active=True
            ).count(),

            'measurement_count': Dht11.objects.count(),
            'incident_count': Incident.objects.count(),
            'active_alert_count': active_incidents.count(),
            'active_alerts': alerts.active_alert_rows(limit=4),
            'operator_profiles': alerts.operators_by_rank(),
        })

    return _operator_dashboard_response(request)


def _operator_dashboard_response(request):

    incidents = Incident.objects.filter(
        is_archived=False
    ).select_related(
        'created_by',
        'assigned_to',
        'last_measurement',
        'escalation',
    ).prefetch_related(
        'receipts__operator',
    )

    incidents, start, end = _filter_dates(incidents, request)

    status_counts = {
        key: incidents.filter(status=key).count()
        for key, label in Incident.STATUS_CHOICES
    }

    severity_counts = {
        key: incidents.filter(severity=key).count()
        for key, label in Incident.SEVERITY_CHOICES
    }

    chart_rows = list(
        incidents.order_by('created_at').values(
            'created_at',
            'severity',
            'status'
        )
    )

    chart_rows = [
        {
            'date': row['created_at'].strftime('%Y-%m-%d'),
            'severity': row['severity'],
            'status': row['status']
        }
        for row in chart_rows
    ]

    incident_rows = []

    for incident in incidents.order_by('-created_at')[:30]:
        receipt = _current_receipt(incident)
        incident_rows.append({
            'incident': incident,
            'stats': alerts.incident_stats(incident),
            'receipt': receipt,
            'last_alert': incident.operator_alerts.exclude(
                channel='Accusé de réception'
            ).order_by('-sent_at').first(),
        })

    return render(request, 'DHT/incidents_dashboard.html', {
        'incidents': incidents.order_by('-created_at')[:30],
        'incident_rows': incident_rows,
        'active_alerts': alerts.active_alert_rows(limit=4),
        'total': incidents.count(),
        'status_counts': status_counts,
        'severity_counts': severity_counts,
        'chart_data': json.dumps(chart_rows),
        'start': start,
        'end': end,
    })


@login_required
def alerts_state(request):
    """
    État léger des alertes actives, utilisé par la sonnette du dashboard.
    """
    payload = []

    for row in alerts.active_alert_rows(limit=20):
        incident = row['incident']
        escalation = row['escalation']
        last_alert = row['last_alert']

        if escalation is not None:
            # La chaîne s'arrête à l'accusé de réception ; elle repart
            # si une nouvelle anomalie relance l'escalade.
            acknowledged = not escalation.is_active
        else:
            acknowledged = (
                incident.status in ('acknowledged', 'in_progress')
                or incident.receipts.exists()
            )

        payload.append({
            'id': incident.pk,
            'title': incident.title,
            'severity': incident.severity,
            'status': incident.status,
            'stage': escalation.stage if escalation else None,
            'active': bool(escalation and escalation.is_active),
            'acknowledged': acknowledged,
            'last_alert_id': last_alert.pk if last_alert else None,
        })

    return JsonResponse({'count': len(payload), 'alerts': payload})


# =====================================================
# 5. JOURNAL D'UN INCIDENT
# =====================================================

@operator_required
def incident_detail(request, pk):

    alerts.ensure_operator_profiles()
    alerts.check_pending_escalations()

    incident = get_object_or_404(
        Incident.objects.select_related(
            'created_by',
            'assigned_to',
            'last_measurement'
        ),
        pk=pk,
        is_archived=False
    )

    # Chaque message appartient à cet incident uniquement.
    if request.method == 'POST':

        if incident.status == 'resolved':
            messages.error(
                request,
                "Cet incident est résolu. La discussion est en lecture seule."
            )
            return redirect('incident-detail', pk=pk)

        # Protection multi-onglets : la page a pu être ouverte avec un
        # autre compte. On refuse le message plutôt que de l'attribuer
        # silencieusement au mauvais opérateur.
        posted_user = request.POST.get('session_user', '').strip()

        if posted_user and posted_user != str(request.user.pk):
            messages.error(
                request,
                "Le message n'a pas été publié : votre session a changé. "
                f"Vous êtes maintenant connecté en tant que "
                f"{request.user.username}. Rechargez la page avant d'écrire."
            )
            return redirect('incident-detail', pk=pk)

        content = request.POST.get('content', '').strip()

        if not content:
            messages.error(request, 'Le message ne peut pas être vide.')

        elif len(content) > 5000:
            messages.error(request, 'Votre message est trop long.')

        else:
            IncidentComment.objects.create(
                incident=incident,
                author=request.user,
                content=content
            )

            messages.success(
                request,
                f"Votre message a été publié en tant que "
                f"{request.user.username}."
            )

        return redirect('incident-detail', pk=pk)

    # Accusé de réception du cycle d'alerte en cours.
    receipts = incident.receipts.select_related(
        'operator'
    ).order_by('-received_at')

    receipt = _current_receipt(incident)
    has_receipt = receipt is not None

    # Historique de discussion de cet incident.
    comments = incident.comments.select_related(
        'author'
    ).order_by('created_at')

    # Statistiques min / max (compatibles anciens incidents).
    statistiques = alerts.incident_stats(incident)
    measurement_count = statistiques['measurement_count']

    # Journal de communication et état d'escalade.
    operator_alerts = incident.operator_alerts.select_related(
        'operator'
    ).order_by('sent_at', 'id')

    escalation = getattr(incident, 'escalation', None)

    return render(request, 'DHT/incident_detail.html', {
        'incident': incident,
        'has_receipt': has_receipt,
        'receipt': receipt,
        'is_admin': False,
        'receipts': receipts,
        'comments': comments,
        'statistiques': statistiques,
        'measurement_count': measurement_count,
        'operator_alerts': operator_alerts,
        'escalation': escalation,
        'reminder_delay': alerts.reminder_delay(),
    })


# =====================================================
# 6. ACCUSÉ DE RÉCEPTION
# UN SEUL ACCUSÉ POUR CHAQUE INCIDENT
# =====================================================

@operator_required
@require_POST
def acknowledge_incident(request, pk):

    incident = get_object_or_404(
        Incident,
        pk=pk,
        is_archived=False
    )

    if incident.status == 'resolved':
        messages.error(request, 'Cet incident est déjà résolu.')
        return redirect('incident-detail', pk=pk)

    escalation = getattr(incident, 'escalation', None)
    started_at = escalation.started_at if escalation else None

    with transaction.atomic():
        receipt = IncidentReceipt.objects.filter(
            incident=incident
        ).select_related('operator').order_by('-received_at').first()

        # Un accusé ne bloque que le cycle d'alerte en cours.
        # Après une nouvelle anomalie, l'escalade redémarre avec une date
        # plus récente : un autre opérateur peut alors accuser à son tour.
        already_taken = (
            receipt is not None
            and (
                started_at is None
                or receipt.received_at >= started_at
            )
        )

        if already_taken:
            created = False
        else:
            receipt = IncidentReceipt.objects.create(
                incident=incident,
                operator=request.user,
            )
            created = True

    if created:

        if incident.status == 'new':
            incident.status = 'acknowledged'
            incident.save(update_fields=['status', 'updated_at'])

        # Stoppe immédiatement la chaîne d'alerte et trace la réponse.
        alerts.mark_acknowledged(incident, request.user)

        messages.success(
            request,
            'Votre accusé de réception a été enregistré avec succès. '
            'Les relances automatiques sont arrêtées.'
        )

    else:

        nom = (
            receipt.operator.username
            if receipt
            else 'un autre opérateur'
        )

        messages.warning(
            request,
            f'Cet incident a déjà été pris en charge par {nom}.'
        )

    return redirect('incident-detail', pk=pk)


# =====================================================
# 7. RÉSOLUTION MANUELLE D'UN INCIDENT
# =====================================================

@operator_required
@require_POST
def resolve_incident(request, pk):

    with transaction.atomic():

        incident = get_object_or_404(
            Incident.objects.select_for_update(),
            pk=pk,
            is_archived=False
        )

        if incident.status == 'resolved':
            messages.warning(request, 'Cet incident est déjà résolu.')
            return redirect('incident-detail', pk=pk)

        # Il faut d'abord qu'un opérateur ait accusé réception.
        receipt = _current_receipt(incident)

        if receipt is None:
            messages.error(
                request,
                "Impossible de résoudre cet incident : "
                "un opérateur doit d'abord accuser réception."
            )
            return redirect('incident-detail', pk=pk)

        maintenant = timezone.now()

        incident.status = 'resolved'
        incident.resolved_at = maintenant

        incident.description += (
            f'\n\nIncident clôturé manuellement par '
            f'{request.user.username} le '
            f'{timezone.localtime(maintenant).strftime("%d/%m/%Y à %H:%M:%S")}.'
        )

        incident.summary = incident.description[:300]

        incident.save(update_fields=[
            'status',
            'resolved_at',
            'description',
            'summary',
            'updated_at'
        ])

        alerts.close_escalation(incident, reason='resolved')

    messages.success(
        request,
        f'INC-{incident.pk} a été résolu avec succès.'
    )

    return redirect('incident-detail', pk=pk)


# =====================================================
# 8. ARCHIVES DES INCIDENTS (OPÉRATEURS UNIQUEMENT)
# =====================================================

@operator_required
def archives(request):

    incidents = Incident.objects.filter(
        Q(is_archived=True) | Q(status='resolved')
    ).select_related(
        'created_by',
        'assigned_to',
        'last_measurement'
    ).prefetch_related(
        'receipts__operator'
    ).distinct()

    incidents, start, end = _filter_dates(incidents, request)

    incidents = incidents.order_by('-created_at')

    archive_rows = []

    for incident in incidents:
        receipt = _current_receipt(incident)
        archive_rows.append({
            'incident': incident,
            'stats': alerts.incident_stats(incident),
            'receipt': receipt,
        })

    resolved_count = sum(
        1 for row in archive_rows
        if row['incident'].status == 'resolved'
    )

    archived_count = sum(
        1 for row in archive_rows
        if row['incident'].is_archived
    )

    critical_count = sum(
        1 for row in archive_rows
        if row['incident'].severity == 'critical'
    )

    return render(request, 'DHT/incident_archives.html', {
        'incidents': incidents,
        'archive_rows': archive_rows,
        'total': len(archive_rows),
        'resolved_count': resolved_count,
        'archived_count': archived_count,
        'critical_count': critical_count,
        'start': start,
        'end': end,
    })


@operator_required
@require_POST
def archive_incident(request, pk):
    """
    Archive définitivement un incident résolu (lecture seule ensuite).
    """
    incident = get_object_or_404(
        Incident,
        pk=pk,
        is_archived=False
    )

    if incident.status != 'resolved':
        messages.error(
            request,
            "Seul un incident résolu peut être archivé."
        )
        return redirect('incident-detail', pk=pk)

    incident.is_archived = True
    incident.archived_at = timezone.now()
    incident.save(update_fields=['is_archived', 'archived_at', 'updated_at'])

    alerts.close_escalation(incident, reason='archived')

    messages.success(
        request,
        f'INC-{incident.pk} a été archivé. Il reste consultable dans les archives.'
    )

    return redirect('incident-archives')


@operator_required
def archived_incident_detail(request, pk):
    """Consultation en lecture seule d'un incident archivé."""
    incident = get_object_or_404(
        Incident.objects.select_related(
            'created_by',
            'assigned_to',
            'last_measurement'
        ),
        pk=pk,
        is_archived=True
    )

    return render(request, 'DHT/incident_archive_detail.html', {
        'incident': incident,
        'statistiques': alerts.incident_stats(incident),
        'receipts': incident.receipts.select_related('operator').order_by('received_at'),
        'comments': incident.comments.select_related('author').order_by('created_at'),
        'operator_alerts': incident.operator_alerts.select_related('operator').order_by('sent_at', 'id'),
    })


# =====================================================
# 9. GROUPE GÉNÉRAL DES OPÉRATEURS
# =====================================================

@operator_required
def team_group(request):

    if request.method == 'POST':

        posted_user = request.POST.get('session_user', '').strip()

        if posted_user and posted_user != str(request.user.pk):
            messages.error(
                request,
                "Le commentaire n'a pas été publié : votre session a changé. "
                f"Vous êtes maintenant connecté en tant que "
                f"{request.user.username}. Rechargez la page avant d'écrire."
            )
            return redirect('team-group')

        form = TeamCommentForm(request.POST)

        if form.is_valid():
            comment = form.save(commit=False)
            comment.author = request.user
            comment.save()

            messages.success(
                request,
                f"Votre commentaire a été publié en tant que "
                f"{request.user.username}."
            )

            return redirect('team-group')

    else:
        form = TeamCommentForm()

    return render(request, 'DHT/team_group.html', {
        'form': form,
        'comments': TeamComment.objects.select_related('author').all(),
    })


# =====================================================
# 10. GESTION DES OPÉRATEURS
# =====================================================

@admin_required
def operators(request):

    alerts.ensure_operator_profiles()

    operator_qs = User.objects.filter(
        is_staff=False,
        is_superuser=False
    ).order_by('username')

    if request.method == 'POST':

        if operator_qs.count() >= 3:
            messages.error(
                request,
                'Les trois comptes opérateurs existent déjà. '
                'Supprimez un compte avant d’en créer un autre.'
            )
            return redirect('operators')

        form = OperatorForm(request.POST)

        if form.is_valid():
            form.save()
            # Attribue automatiquement le rang libre (1, 2 ou 3).
            alerts.ensure_operator_profiles()
            messages.success(
                request,
                'Compte opérateur créé avec succès. '
                'Son rang d’appel automatique a été attribué.'
            )
            return redirect('operators')

    else:
        form = OperatorForm()

    operator_rows = []

    for operator in operator_qs:
        profile, _ = OperatorProfile.objects.get_or_create(user=operator)
        operator_rows.append({
            'user': operator,
            'profile': profile,
        })

    # Affiche les opérateurs dans l'ordre d'appel : 1, 2 puis 3.
    operator_rows.sort(key=lambda row: (
        row['profile'].rank is None,
        row['profile'].rank or 99,
        row['user'].username.lower(),
    ))

    return render(request, 'DHT/operators.html', {
        'form': form,
        'operators': operator_qs,
        'operator_rows': operator_rows,
        'can_create': operator_qs.count() < 3,
        'reminder_delay': alerts.reminder_delay(),
    })


@admin_required
def operator_edit(request, pk):

    operator = get_object_or_404(
        User.objects.filter(
            is_staff=False,
            is_superuser=False
        ),
        pk=pk
    )

    profile, _ = OperatorProfile.objects.get_or_create(user=operator)

    rank_error = ''

    if request.method == 'POST':

        form = OperatorEditForm(request.POST, instance=operator)
        rank_raw = request.POST.get('rank', '').strip()

        if form.is_valid():

            if rank_raw:
                try:
                    rank_value = int(rank_raw)
                except ValueError:
                    rank_value = None

                if rank_value not in (1, 2, 3):
                    rank_error = "Le rang doit être 1, 2 ou 3."
                else:
                    with transaction.atomic():
                        previous_rank = profile.rank

                        if previous_rank != rank_value:
                            # Si le rang visé est occupé, les deux opérateurs
                            # échangent leur rang (permet de réordonner 1/2/3).
                            other = OperatorProfile.objects.select_for_update().filter(
                                rank=rank_value
                            ).exclude(pk=profile.pk).first()

                            if other is not None:
                                # Libère d'abord le rang actuel pour respecter
                                # la contrainte d'unicité, puis échange.
                                profile.rank = None
                                profile.save(
                                    update_fields=['rank', 'updated_at']
                                )

                                other.rank = previous_rank
                                other.save(
                                    update_fields=['rank', 'updated_at']
                                )

                            profile.rank = rank_value

            if not rank_error:
                profile.telegram_chat_id = request.POST.get(
                    'telegram_chat_id', ''
                ).strip()
                profile.phone = request.POST.get('phone', '').strip()
                profile.save()

                form.save()
                messages.success(
                    request,
                    'Compte opérateur et rang d’appel modifiés.'
                )
                return redirect('operators')

    else:
        form = OperatorEditForm(instance=operator)

    return render(request, 'DHT/operator_edit.html', {
        'form': form,
        'operator': operator,
        'profile': profile,
        'rank_error': rank_error,
    })


@admin_required
@require_POST
def operator_delete(request, pk):

    operator = get_object_or_404(
        User.objects.filter(
            is_staff=False,
            is_superuser=False
        ),
        pk=pk
    )

    username = operator.username
    operator.delete()

    # Renumérote les opérateurs restants en 1, 2, 3.
    alerts.compact_operator_ranks()

    messages.success(
        request,
        f'Le compte {username} a été supprimé. '
        'Les rangs des opérateurs restants ont été renumérotés.'
    )

    return redirect('operators')


# =====================================================
# 10bis. JOURNAL DE COMMUNICATION DES OPÉRATEURS
# =====================================================

@login_required
def communications(request):

    alerts.check_pending_escalations()

    entries = OperatorAlert.objects.select_related(
        'operator',
        'incident'
    ).order_by('-sent_at', '-id')

    operator_id = request.GET.get('operator', '').strip()
    status = request.GET.get('status', '').strip()
    search = request.GET.get('q', '').strip()

    if operator_id.isdigit():
        entries = entries.filter(operator_id=int(operator_id))

    if status in dict(OperatorAlert.STATUS_CHOICES):
        entries = entries.filter(status=status)

    if search:
        entries = entries.filter(
            Q(incident__title__icontains=search)
            | Q(message__icontains=search)
            | Q(operator__username__icontains=search)
        )

    entries = entries[:300]

    return render(request, 'DHT/communications.html', {
        'entries': entries,
        'operators': User.objects.filter(
            is_staff=False,
            is_superuser=False
        ).order_by('username'),
        'statuses': OperatorAlert.STATUS_CHOICES,
        'selected_operator': operator_id,
        'selected_status': status,
        'search': search,
        'total': OperatorAlert.objects.count(),
        'sent_count': OperatorAlert.objects.filter(status='sent').count(),
        'ack_count': OperatorAlert.objects.filter(
            status='acknowledged'
        ).count(),
        'no_response_count': OperatorAlert.objects.filter(
            status='no_response'
        ).count(),
        'reminder_delay': alerts.reminder_delay(),
    })


# =====================================================
# 11. TABLEAU DE BORD DU CAPTEUR
# =====================================================

@login_required
def sensor_dashboard(request):

    file_path = os.path.join(
        os.path.dirname(__file__),
        'static',
        'DHT',
        'dashboard.html'
    )

    if not os.path.isfile(file_path):
        return HttpResponse(
            'Le fichier dashboard.html est introuvable.',
            status=404
        )

    return FileResponse(
        open(file_path, 'rb'),
        content_type='text/html'
    )


# =====================================================
# 12. EXPORT CSV DES MESURES
# =====================================================

@login_required
def export_measurements_csv(request):

    start_raw = request.GET.get('start', '').strip()
    end_raw = request.GET.get('end', '').strip()

    measurements = Dht11.objects.all().order_by('dt', 'id')

    # Conversion des dates des filtres
    def parse_bound(raw, end_of_day=False):

        if not raw:
            return None

        if len(raw) == 10:
            try:
                date_value = datetime.strptime(
                    raw, '%Y-%m-%d'
                ).date()

                if end_of_day:
                    date_value = datetime.combine(
                        date_value, time.max
                    )
                else:
                    date_value = datetime.combine(
                        date_value, time.min
                    )

                return timezone.make_aware(
                    date_value,
                    timezone.get_current_timezone()
                )

            except ValueError:
                return None

        value = parse_datetime(raw)

        if value is None:
            return None

        if timezone.is_naive(value):
            value = timezone.make_aware(
                value,
                timezone.get_current_timezone()
            )

        return value

    start = parse_bound(start_raw)
    end = parse_bound(end_raw, end_of_day=True)

    if start is not None:
        measurements = measurements.filter(dt__gte=start)

    if end is not None:
        measurements = measurements.filter(dt__lte=end)

    # Création du CSV
    output = io.StringIO(newline='')

    writer = csv.writer(
        output,
        delimiter=';',
        quoting=csv.QUOTE_MINIMAL
    )

    writer.writerow([
        'ID',
        'Date et heure',
        'Température (°C)',
        'Humidité (%)',
        'État de la mesure'
    ])

    # Parcours des mesures
    for measurement in measurements.iterator():

        if measurement.dt:
            date_text = timezone.localtime(
                measurement.dt
            ).strftime('%d/%m/%Y %H:%M:%S')

            # Force Excel à afficher la date comme texte
            date_excel = '="' + date_text + '"'
        else:
            date_excel = ''

        temperature = (
            measurement.temp
            if measurement.temp is not None
            else ''
        )

        humidite = (
            measurement.hum
            if measurement.hum is not None
            else ''
        )

        if measurement.temp is None and measurement.hum is None:
            etat = 'Mesure vide'

        elif measurement.temp is None:
            etat = 'Température manquante'

        elif measurement.hum is None:
            etat = 'Humidité manquante'

        else:
            etat = 'Mesure complète'

        writer.writerow([
            measurement.pk,
            date_excel,
            temperature,
            humidite,
            etat
        ])

    # Réponse HTTP
    response = HttpResponse(
        '\ufeff' + output.getvalue(),
        content_type='text/csv; charset=utf-8'
    )

    response['Content-Disposition'] = (
        'attachment; filename="mesures_dht11_completes.csv"'
    )

    response['Cache-Control'] = 'no-cache'

    return response


# =====================================================
# 13. RÉSUMÉ AUTOMATIQUE
# =====================================================

def generate_summary(description):

    text = ' '.join(
        (description or '').strip().split()
    )

    if not text:
        return 'Aucune description disponible.'

    sentences = [
        sentence.strip()
        for sentence in text.replace('\n', ' ').split('.')
        if sentence.strip()
    ]

    summary = '. '.join(sentences[:2])

    if len(summary) > 300:
        summary = summary[:297].rstrip() + '...'

    return (
        summary + '.'
        if summary and not summary.endswith(('.', '!', '?'))
        else summary
    )


@login_required
def summary_api(request, pk):

    incident = get_object_or_404(Incident, pk=pk)

    return JsonResponse({
        'summary': (
            incident.summary
            or generate_summary(incident.description)
        )
    })


# =====================================================
# 14. TEST DU PROJET
# =====================================================

def test(request):
    return HttpResponse('Monitoring Lot fonctionne')