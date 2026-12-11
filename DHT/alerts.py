"""
Moteur d'escalade automatique des alertes.

Principe (sans aucune dépendance externe) :

1. Un incident capteur est créé          -> message à l'Opérateur 1
2. Aucun accusé après le délai          -> relance de l'Opérateur 1
3. Aucun accusé après le délai          -> message aux Opérateurs 1 et 2
4. Aucun accusé après le délai          -> relance des Opérateurs 1 et 2
5. Aucun accusé après le délai          -> message aux Opérateurs 1, 2 et 3
6. Toujours aucun accusé                -> relance du groupe 1, 2 et 3

Chaque envoi est tracé dans OperatorAlert (journal de communication).
L'escalade s'arrête dès qu'un opérateur accuse réception, quand
l'incident est résolu/archivé, ou quand la valeur est revenue à la normale.
"""

import json
import urllib.error
import urllib.request

from django.conf import settings
from django.contrib.auth.models import User
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Max, Min
from django.utils import timezone

from .models import (
    AlertEscalation,
    Dht11,
    Incident,
    OperatorAlert,
    OperatorProfile,
)

from datetime import timedelta


# ==================================================
# DÉLAIS ET SEUILS
# ==================================================

DEFAULT_REMINDER_DELAY = 60

# Délai après un accusé de réception avant de relancer la chaîne
# si l'incident n'a toujours pas été résolu (ancien incident oublié).
RE_ALERT_AFTER_ACK = timedelta(minutes=30)

TEMP_MAX = 25
HUM_MAX = 70


def reminder_delay():
    """Délai entre deux relances, en secondes (configurable via .env)."""
    try:
        value = int(getattr(settings, 'ALERT_REMINDER_DELAY_SECONDS', DEFAULT_REMINDER_DELAY))
    except (TypeError, ValueError):
        value = DEFAULT_REMINDER_DELAY
    return max(5, value)


# ==================================================
# OPÉRATEURS ET RANGS 1 / 2 / 3
# ==================================================

def ensure_operator_profiles():
    """
    Crée les profils manquants et attribue automatiquement les rangs
    1, 2 et 3 aux comptes opérateurs existants (ordre de création).
    Idempotent : peut être appelé à chaque requête sans effet de bord.
    """
    operators = list(
        User.objects.filter(is_staff=False, is_superuser=False)
        .order_by('date_joined', 'id')
    )

    with transaction.atomic():
        for operator in operators:
            OperatorProfile.objects.get_or_create(user=operator)

        profiles = list(
            OperatorProfile.objects
            .filter(user__in=operators)
            .select_related('user')
            .order_by('user__date_joined', 'user__id')
        )

        used = {
            profile.rank
            for profile in profiles
            if profile.rank is not None
        }

        next_rank = 1

        for profile in profiles:
            if profile.rank is not None:
                continue

            while next_rank in used and next_rank <= 3:
                next_rank += 1

            if next_rank > 3:
                break

            profile.rank = next_rank
            profile.save(update_fields=['rank', 'updated_at'])
            used.add(next_rank)

    return profiles


def compact_operator_ranks():
    """
    Après une suppression de compte, renumérote les opérateurs restants
    en 1, 2, 3 (dans l'ordre de leur ancien rang).
    """
    ensure_operator_profiles()

    profiles = list(
        OperatorProfile.objects
        .filter(user__is_staff=False, user__is_superuser=False)
        .select_related('user')
        .order_by('rank', 'user__date_joined', 'user__id')
    )

    with transaction.atomic():
        OperatorProfile.objects.filter(
            pk__in=[profile.pk for profile in profiles]
        ).update(rank=None)

        for index, profile in enumerate(profiles[:3], start=1):
            OperatorProfile.objects.filter(pk=profile.pk).update(rank=index)

    return profiles[:3]


def operators_by_rank():
    """
    Retourne un dictionnaire {1: User, 2: User, 3: User}.
    Les rangs manquants sont complétés par l'ordre de création,
    ce qui évite toute alerte perdue si un profil n'est pas encore réglé.
    """
    ensure_operator_profiles()

    operators = list(
        User.objects.filter(
            is_staff=False,
            is_superuser=False,
            is_active=True
        ).select_related('operator_profile')
        .order_by('date_joined', 'id')
    )

    by_rank = {}

    for operator in operators:
        profile = getattr(operator, 'operator_profile', None)
        if profile and profile.rank in (1, 2, 3) and profile.rank not in by_rank:
            by_rank[profile.rank] = operator

    # Filet de sécurité : compléter les rangs absents dans l'ordre.
    for rank in (1, 2, 3):
        if rank in by_rank:
            continue
        for operator in operators:
            if operator.pk in {u.pk for u in by_rank.values()}:
                continue
            by_rank[rank] = operator
            break

    return by_rank


def operators_for_stage(stage):
    """Opérateurs à notifier selon l'étape d'escalade."""
    by_rank = operators_by_rank()

    if stage <= 1:
        ranks = [1]
    elif stage == 2:
        ranks = [1, 2]
    else:
        ranks = [1, 2, 3]

    return [by_rank[rank] for rank in ranks if rank in by_rank]


def operator_label(operator):
    profile = getattr(operator, 'operator_profile', None)
    name = operator.get_full_name() or operator.username
    if profile and profile.rank:
        return f"Opérateur {profile.rank} ({name})"
    return name


# ==================================================
# STATISTIQUES MIN / MAX D'UN INCIDENT
# ==================================================

def incident_stats(incident):
    """
    Min / max des mesures rattachées à l'incident.
    Compatible avec les anciens incidents qui n'ont pas encore
    de lignes IncidentMeasurement (fenêtre de temps).
    """
    mesures = Dht11.objects.filter(
        incident_measurements__incident=incident,
        temp__isnull=False,
        hum__isnull=False
    ).distinct()

    count = mesures.count()

    if count == 0 and incident.source == 'sensor':

        date_debut = incident.created_at - timedelta(seconds=1)
        date_fin = incident.resolved_at or incident.normal_returned_at or timezone.now()

        mesures = Dht11.objects.filter(
            dt__gte=date_debut,
            dt__lte=date_fin,
            temp__isnull=False,
            hum__isnull=False
        )

        count = mesures.count()

    stats = mesures.aggregate(
        temperature_min=Min('temp'),
        temperature_max=Max('temp'),
        humidite_min=Min('hum'),
        humidite_max=Max('hum')
    )

    stats['measurement_count'] = count
    return stats


def current_threshold(incident):
    if incident.sensor_kind == 'humidity':
        return HUM_MAX, '%', 'Humidité'
    return TEMP_MAX, '°C', 'Température'


def alert_title(incident):
    if incident.sensor_kind == 'humidity':
        return 'Humidité supérieure au seuil'
    if incident.sensor_kind == 'temperature':
        return 'Température supérieure au seuil'
    return incident.title


def build_alert_message(incident, stage, attempt, stats=None):
    stats = stats or incident_stats(incident)
    threshold, unit, label = current_threshold(incident)

    value = None
    if incident.last_measurement_id:
        value = (
            incident.last_measurement.hum
            if incident.sensor_kind == 'humidity'
            else incident.last_measurement.temp
        )

    lines = [
        f"ALERTE INC-{incident.pk} — {alert_title(incident)}",
        "",
        f"Niveau d'escalade : {AlertEscalation.STAGE_LABELS.get(stage, stage)}",
        f"Tentative : {attempt}",
        f"Gravité : {incident.get_severity_display()}",
    ]

    if value is not None:
        lines.append(f"Valeur actuelle : {value} {unit}")
    lines.append(f"Seuil : {threshold} {unit}")

    if stats.get('temperature_min') is not None:
        lines.append(
            "Température min / max pendant l'incident : "
            f"{stats['temperature_min']:.1f} / {stats['temperature_max']:.1f} °C"
        )

    if stats.get('humidite_min') is not None:
        lines.append(
            "Humidité min / max pendant l'incident : "
            f"{stats['humidite_min']:.1f} / {stats['humidite_max']:.1f} %"
        )

    lines += [
        f"Détection : {timezone.localtime(incident.created_at).strftime('%d/%m/%Y à %H:%M:%S')}",
        "",
        "Merci d'accuser réception de cet incident dans l'application.",
    ]

    return "\n".join(lines)


# ==================================================
# ENVOI DES MESSAGES
# ==================================================

def _send_telegram(chat_id, message):
    token = getattr(settings, 'TELEGRAM_TOKEN', '')
    if not token or not chat_id:
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = {
        "chat_id": chat_id,
        "text": message,
    }

    try:
        request = urllib.request.Request(
            url,
            data=json.dumps(data).encode('utf-8'),
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(request, timeout=8) as response:
            result = json.loads(response.read().decode('utf-8'))
            return bool(result.get('ok'))
    except (urllib.error.URLError, ValueError, OSError) as exc:
        print("Erreur Telegram opérateur :", exc)
        return False


def notify_operator(operator, message):
    """
    Envoie le message à un opérateur (Telegram personnel ou global,
    puis e-mail). Retourne la liste des canaux réellement utilisés.
    L'application elle-même est toujours un canal (journal interne).
    """
    channels = ['Application']

    profile = getattr(operator, 'operator_profile', None)

    chat_id = ''
    if profile and profile.telegram_chat_id:
        chat_id = profile.telegram_chat_id
    else:
        chat_id = getattr(settings, 'TELEGRAM_CHAT_ID', '')

    prefix = f"[{operator_label(operator)}]\n"
    if _send_telegram(chat_id, prefix + message):
        channels.append('Telegram')

    # Si l'opérateur n'a pas d'e-mail personnel, l'alerte est envoyée
    # à la boîte globale configurée (EMAIL_HOST_USER), afin qu'aucune
    # alerte ne soit perdue.
    recipient = operator.email or getattr(settings, 'EMAIL_HOST_USER', '')

    if recipient:
        try:
            send_mail(
                subject="[IoT] Alerte incident — action requise",
                message=f"{prefix}\n{message}",
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[recipient],
                fail_silently=False,
            )
            channels.append('E-mail')
        except Exception as exc:  # noqa: BLE001
            print("Erreur e-mail opérateur :", exc)

    return ', '.join(channels)


# ==================================================
# ESCALADE
# ==================================================

def _next_step(stage, attempt):
    """
    Calcule l'étape suivante de la chaîne d'alerte.

    Une minute sans accusé de réception = un envoi de plus :
      t0         -> Opérateur 1
      t0 + 1 min -> relance Opérateur 1
      t0 + 2 min -> Opérateurs 1 et 2
      t0 + 3 min -> relance Opérateurs 1 et 2
      t0 + 4 min -> Opérateurs 1, 2 et 3
      t0 + 5 min -> relance des 3 opérateurs, puis toutes les minutes.
    """
    if stage <= 1:
        if attempt <= 1:
            return 1, 2
        return 2, 1

    if stage == 2:
        if attempt <= 1:
            return 2, 2
        return 3, 1

    return 3, attempt + 1


def start_escalation(incident):
    """Démarre (ou redémarre) la chaîne d'alerte pour un incident."""
    now = timezone.now()

    escalation, created = AlertEscalation.objects.get_or_create(
        incident=incident,
        defaults={
            'stage': 1,
            'attempt': 1,
            'is_active': True,
            'next_send_at': now,
        }
    )

    if not created:
        escalation.stage = 1
        escalation.attempt = 1
        escalation.is_active = True
        escalation.closed_at = None
        escalation.next_send_at = now
        # Nouvel épisode : les anciens accusés ne doivent plus arrêter
        # la chaîne (utile après un retour à la normale).
        escalation.started_at = now
        escalation.save()

        # L'incident redevient « nouveau » : l'ancien accusé appartient
        # au cycle précédent, un opérateur doit pouvoir acquitter à nouveau.
        if incident.status in ('acknowledged', 'in_progress'):
            incident.status = 'new'
            incident.save(update_fields=['status', 'updated_at'])

    process_escalation(incident, force=True)
    return escalation


def restart_escalation(incident):
    """Une nouvelle anomalie relance la chaîne depuis l'Opérateur 1."""
    return start_escalation(incident)


def close_escalation(incident, reason='closed', acknowledged_by=None):
    """
    Ferme la chaîne d'alerte.
    reason = 'acknowledged' : l'opérateur qui a répondu est marqué ;
    reason = 'resolved' / 'normal' / 'archived' : les messages en attente
    passent à « sans réponse ».
    """
    try:
        escalation = incident.escalation
    except AlertEscalation.DoesNotExist:
        return

    now = timezone.now()

    pending = OperatorAlert.objects.filter(
        incident=incident,
        status__in=['sent', 'no_response']
    )

    if acknowledged_by is not None:
        OperatorAlert.objects.filter(
            incident=incident,
            operator=acknowledged_by,
            status__in=['sent', 'no_response']
        ).update(status='acknowledged', responded_at=now)

        pending.exclude(operator=acknowledged_by).update(status='no_response')
    else:
        pending.update(status='no_response')

    if escalation.is_active:
        escalation.is_active = False
        escalation.closed_at = now
        escalation.next_send_at = None
        escalation.save(update_fields=[
            'is_active', 'closed_at', 'next_send_at', 'updated_at'
        ])


def mark_acknowledged(incident, operator):
    """Accusé de réception : arrête l'escalade et trace la réponse."""
    escalation = getattr(incident, 'escalation', None)
    now = timezone.now()

    # L'opérateur qui acquitte peut ne pas encore avoir reçu de message
    # (par exemple l'Opérateur 2 qui répond avant l'étape 2). On trace
    # quand même sa réponse dans le journal de communication.
    if escalation is not None:
        already_logged = OperatorAlert.objects.filter(
            incident=incident,
            operator=operator,
            sent_at__gte=escalation.started_at,
        ).exists()

        if not already_logged:
            last = OperatorAlert.objects.filter(
                incident=incident
            ).order_by('-sent_at').first()

            OperatorAlert.objects.create(
                incident=incident,
                operator=operator,
                stage=escalation.stage,
                attempt=escalation.attempt,
                channel='Accusé de réception',
                message=(
                    "Accusé de réception enregistré depuis le tableau de bord."
                ),
                status='acknowledged',
                responded_at=now,
                temperature_min=last.temperature_min if last else None,
                temperature_max=last.temperature_max if last else None,
                humidity_min=last.humidity_min if last else None,
                humidity_max=last.humidity_max if last else None,
                last_value=last.last_value if last else None,
                last_unit=last.last_unit if last else '',
            )

    close_escalation(
        incident,
        reason='acknowledged',
        acknowledged_by=operator
    )


def process_escalation(incident, now=None, force=False):
    """
    Envoie le message si la date prévue est atteinte, puis programme
    la relance suivante. Retourne True si un envoi a eu lieu.
    """
    now = now or timezone.now()

    try:
        escalation = incident.escalation
    except AlertEscalation.DoesNotExist:
        return False

    if not escalation.is_active:
        return False

    if incident.is_archived or incident.status == 'resolved':
        close_escalation(incident, reason='resolved')
        return False

    if incident.receipts.filter(
        received_at__gte=escalation.started_at
    ).exists():
        close_escalation(incident, reason='acknowledged')
        return False

    # Retour à la normale : plus de relance. Une nouvelle anomalie
    # redémarrera la chaîne.
    if incident.normal_returned_at is not None:
        close_escalation(incident, reason='normal')
        return False

    if not force and escalation.next_send_at and now < escalation.next_send_at:
        return False

    sent_stage = escalation.stage
    sent_attempt = escalation.attempt

    stats = incident_stats(incident)
    message = build_alert_message(
        incident,
        sent_stage,
        sent_attempt,
        stats
    )

    threshold, unit, label = current_threshold(incident)

    last_value = None
    last_unit = unit
    if incident.last_measurement_id:
        last_value = (
            incident.last_measurement.hum
            if incident.sensor_kind == 'humidity'
            else incident.last_measurement.temp
        )

    # Les messages encore « envoyés » deviennent « sans réponse ».
    OperatorAlert.objects.filter(
        incident=incident,
        status='sent'
    ).update(status='no_response')

    targets = operators_for_stage(escalation.stage)

    for operator in targets:
        channel = notify_operator(operator, message)

        OperatorAlert.objects.create(
            incident=incident,
            operator=operator,
            stage=sent_stage,
            attempt=sent_attempt,
            channel=channel,
            message=message,
            status='sent',
            temperature_min=stats.get('temperature_min'),
            temperature_max=stats.get('temperature_max'),
            humidity_min=stats.get('humidite_min'),
            humidity_max=stats.get('humidite_max'),
            last_value=last_value,
            last_unit=last_unit,
        )

    next_stage, next_attempt = _next_step(
        escalation.stage,
        escalation.attempt
    )

    escalation.stage = next_stage
    escalation.attempt = next_attempt
    escalation.next_send_at = now + timedelta(seconds=reminder_delay())
    escalation.save(update_fields=[
        'stage', 'attempt', 'next_send_at', 'updated_at'
    ])

    print(
        f"Escalade INC-{incident.pk} : message envoyé à "
        f"{', '.join(operator_label(op) for op in targets)} "
        f"(étape {sent_stage}, tentative {sent_attempt})"
    )

    return True


def check_pending_escalations(force=False):
    """
    Parcourt les chaînes actives. Appelé après chaque mesure du capteur,
    à l'ouverture des pages, et par la commande `escalate_alerts`.
    """
    now = timezone.now()

    queryset = AlertEscalation.objects.filter(
        is_active=True
    ).select_related(
        'incident',
        'incident__last_measurement'
    )

    if not force:
        queryset = queryset.filter(
            next_send_at__isnull=False,
            next_send_at__lte=now
        )

    count = 0
    for escalation in queryset:
        try:
            if process_escalation(escalation.incident, now=now, force=force):
                count += 1
        except Exception as exc:  # noqa: BLE001
            print(f"Erreur escalade INC-{escalation.incident_id} :", exc)

    return count


def ensure_escalation_for_incident(incident):
    """
    Crée la chaîne d'alerte si elle n'existe pas encore, ou la relance
    si l'incident est resté acquitté sans être résolu (ancien incident).

    Un accusé de réception récent est respecté : l'opérateur vient de
    prendre l'incident en charge, inutile de le relancer immédiatement.
    """
    now = timezone.now()

    escalation = getattr(incident, 'escalation', None)

    if escalation is None:
        receipt = incident.receipts.order_by('received_at').first()

        if receipt and now - receipt.received_at < RE_ALERT_AFTER_ACK:
            return None

        return start_escalation(incident)

    if (
        not escalation.is_active
        and escalation.closed_at
        and now - escalation.closed_at >= RE_ALERT_AFTER_ACK
    ):
        return start_escalation(incident)

    return escalation


def active_alert_rows(limit=None):
    """
    Données prêtes à afficher dans le bandeau d'alerte du dashboard.
    """
    incidents = Incident.objects.filter(
        is_archived=False
    ).exclude(
        status='resolved'
    ).select_related(
        'last_measurement',
        'escalation'
    ).order_by('-created_at')

    if limit:
        incidents = incidents[:limit]

    rows = []

    for incident in incidents:
        stats = incident_stats(incident)
        escalation = getattr(incident, 'escalation', None)
        last_alert = incident.operator_alerts.exclude(
            channel='Accusé de réception'
        ).select_related(
            'operator'
        ).order_by('-sent_at').first()
        receipt = incident.receipts.select_related('operator').order_by(
            '-received_at'
        ).first()

        if (
            receipt is not None
            and escalation is not None
            and receipt.received_at < escalation.started_at
        ):
            receipt = None

        rows.append({
            'incident': incident,
            'stats': stats,
            'escalation': escalation,
            'last_alert': last_alert,
            'receipt': receipt,
        })

    return rows
