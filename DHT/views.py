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
from django.db import IntegrityError, transaction
from django.db.models import Min, Max, Q
from django.http import JsonResponse, HttpResponse, FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from .forms import OperatorForm, OperatorEditForm, TeamCommentForm
from .models import (
    Dht11,
    Incident,
    IncidentMeasurement,
    IncidentReceipt,
    IncidentComment,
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

    if request.user.is_staff:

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
        })

    incidents = Incident.objects.filter(
        is_archived=False
    ).select_related(
        'created_by',
        'assigned_to',
        'last_measurement'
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

    return render(request, 'DHT/incidents_dashboard.html', {
        'incidents': incidents.order_by('-created_at')[:30],
        'total': incidents.count(),
        'status_counts': status_counts,
        'severity_counts': severity_counts,
        'chart_data': json.dumps(chart_rows),
        'start': start,
        'end': end,
    })


# =====================================================
# 5. JOURNAL D'UN INCIDENT
# =====================================================

@operator_required
def incident_detail(request, pk):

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

            messages.success(request, 'Votre message a été publié.')

        return redirect('incident-detail', pk=pk)

    # Accusé unique par incident.
    receipts = incident.receipts.select_related(
        'operator'
    ).order_by('received_at')

    receipt = receipts.first()
    has_receipt = receipt is not None

    # Historique de discussion de cet incident.
    comments = incident.comments.select_related(
        'author'
    ).order_by('created_at')

    # Mesures associées à cet incident.
    mesures = Dht11.objects.filter(
        incident_measurements__incident=incident,
        temp__isnull=False,
        hum__isnull=False
    ).distinct()

    statistiques = mesures.aggregate(
        temperature_min=Min('temp'),
        temperature_max=Max('temp'),
        humidite_min=Min('hum'),
        humidite_max=Max('hum')
    )

    measurement_count = mesures.count()

    # Compatibilité avec les anciens incidents qui n'ont pas
    # encore d'associations IncidentMeasurement.
    if incident.source == 'sensor' and measurement_count == 0:

        date_debut = incident.created_at - timedelta(seconds=1)

        # Pour un incident encore ouvert, on utilise maintenant.
        date_fin = incident.resolved_at or timezone.now()

        anciennes_mesures = Dht11.objects.filter(
            dt__gte=date_debut,
            dt__lte=date_fin,
            temp__isnull=False,
            hum__isnull=False
        )

        statistiques = anciennes_mesures.aggregate(
            temperature_min=Min('temp'),
            temperature_max=Max('temp'),
            humidite_min=Min('hum'),
            humidite_max=Max('hum')
        )

        measurement_count = anciennes_mesures.count()

    return render(request, 'DHT/incident_detail.html', {
        'incident': incident,
        'has_receipt': has_receipt,
        'receipt': receipt,
        'is_admin': False,
        'receipts': receipts,
        'comments': comments,
        'statistiques': statistiques,
        'measurement_count': measurement_count,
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

    try:
        with transaction.atomic():
            receipt, created = IncidentReceipt.objects.get_or_create(
                incident=incident,
                defaults={'operator': request.user}
            )

    except IntegrityError:
        receipt = IncidentReceipt.objects.filter(
            incident=incident
        ).select_related('operator').first()

        created = False

    if created:

        if incident.status == 'new':
            incident.status = 'acknowledged'
            incident.save(update_fields=['status', 'updated_at'])

        messages.success(
            request,
            'Votre accusé de réception a été enregistré avec succès.'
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
        receipt = incident.receipts.select_related('operator').first()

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
        'receipts'
    ).distinct()

    incidents, start, end = _filter_dates(incidents, request)

    return render(request, 'DHT/incident_archives.html', {
        'incidents': incidents.order_by('-created_at'),
        'total': incidents.count(),
        'start': start,
        'end': end,
    })


# =====================================================
# 9. GROUPE GÉNÉRAL DES OPÉRATEURS
# =====================================================

@operator_required
def team_group(request):

    if request.method == 'POST':

        form = TeamCommentForm(request.POST)

        if form.is_valid():
            comment = form.save(commit=False)
            comment.author = request.user
            comment.save()

            messages.success(
                request,
                'Votre commentaire a été publié dans le groupe.'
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
            messages.success(request, 'Compte opérateur créé avec succès.')
            return redirect('operators')

    else:
        form = OperatorForm()

    return render(request, 'DHT/operators.html', {
        'form': form,
        'operators': operator_qs,
        'can_create': operator_qs.count() < 3,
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

    if request.method == 'POST':

        form = OperatorEditForm(request.POST, instance=operator)

        if form.is_valid():
            form.save()
            messages.success(request, 'Compte opérateur modifié.')
            return redirect('operators')

    else:
        form = OperatorEditForm(instance=operator)

    return render(request, 'DHT/operator_edit.html', {
        'form': form,
        'operator': operator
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

    messages.success(
        request,
        f'Le compte {username} a été supprimé.'
    )

    return redirect('operators')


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