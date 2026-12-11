from . import alerts
from .models import Dht11, Incident, IncidentMeasurement
from .serializers import DHT11serialize

from rest_framework.decorators import api_view
from rest_framework.response import Response

from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

import json
import urllib.request


# ==================================================
# CONFIGURATION DES SEUILS
# ==================================================

TEMP_MAX = 25
HUM_MAX = 70

TEMP_MIN_VALID = 0
TEMP_MAX_VALID = 50

HUM_MIN_VALID = 0
HUM_MAX_VALID = 100


# ==================================================
# TELEGRAM
# ==================================================

def envoyer_telegram(message):

    token = settings.TELEGRAM_TOKEN
    chat_id = settings.TELEGRAM_CHAT_ID

    if not token or not chat_id:
        print("Telegram : TOKEN ou CHAT_ID manquant")
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"

    data = {
        "chat_id": chat_id,
        "text": message
    }

    try:
        request = urllib.request.Request(
            url,
            data=json.dumps(data).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST"
        )

        with urllib.request.urlopen(request, timeout=10) as response:
            resultat = json.loads(
                response.read().decode("utf-8")
            )

            if resultat.get("ok"):
                print("Notification Telegram envoyée !")
                return True

            print("Erreur Telegram :", resultat)
            return False

    except Exception as e:
        print("Erreur envoi Telegram :", e)
        return False


# ==================================================
# EMAIL
# ==================================================

def envoyer_email(message):

    destinataire = settings.EMAIL_HOST_USER

    if not destinataire or not settings.EMAIL_HOST_PASSWORD:
        print("Email : configuration manquante")
        return False

    try:
        send_mail(
            subject="Alerte - Système IoT DHT11",
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[destinataire],
            fail_silently=False,
        )

        print("Notification Email envoyée !")
        return True

    except Exception as e:
        print("Erreur envoi Email :", e)
        return False


# ==================================================
# ALERTES TELEGRAM ET EMAIL
# ==================================================

def verifier_alertes(temperature, humidite):
    """
    Filet de sécurité global.

    La chaîne d'escalade nominative (Opérateur 1 -> 1 et 2 -> 1, 2 et 3)
    est gérée par DHT.alerts. Ce broadcast global n'est donc envoyé que
    si aucun opérateur n'est encore configuré, afin d'éviter les doublons.
    """

    has_operators = bool(alerts.operators_by_rank())

    if temperature is not None and temperature > TEMP_MAX:

        if not cache.get("alerte_temperature"):

            if not has_operators:
                message = (
                    "ALERTE TEMPERATURE !\n\n"
                    f"Temperature actuelle : {temperature} °C\n"
                    f"Seuil maximum : {TEMP_MAX} °C\n\n"
                    "Attention : temperature elevee detectee !"
                )

                telegram_ok = envoyer_telegram(message)
                email_ok = envoyer_email(message)

                if telegram_ok or email_ok:
                    cache.set("alerte_temperature", True, timeout=None)
            else:
                cache.set("alerte_temperature", True, timeout=None)

    else:
        cache.delete("alerte_temperature")

    if humidite is not None and humidite > HUM_MAX:

        if not cache.get("alerte_humidite"):

            if not has_operators:
                message = (
                    "ALERTE HUMIDITE !\n\n"
                    f"Humidite actuelle : {humidite} %\n"
                    f"Seuil maximum : {HUM_MAX} %\n\n"
                    "Attention : humidite elevee detectee !"
                )

                telegram_ok = envoyer_telegram(message)
                email_ok = envoyer_email(message)

                if telegram_ok or email_ok:
                    cache.set("alerte_humidite", True, timeout=None)
            else:
                cache.set("alerte_humidite", True, timeout=None)

    else:
        cache.delete("alerte_humidite")


# ==================================================
# GESTION AUTOMATIQUE DES INCIDENTS
# ==================================================

@transaction.atomic
def mettre_a_jour_incident_capteur(kind, value, measurement):

    if value is None:
        return

    if kind == 'temperature':
        threshold = TEMP_MAX
        title = 'Température supérieure au seuil'
        label = 'Température'
        unit = '°C'

    elif kind == 'humidity':
        threshold = HUM_MAX
        title = 'Humidité supérieure au seuil'
        label = 'Humidité'
        unit = '%'

    else:
        return

    active = Incident.objects.select_for_update().filter(
        source='sensor',
        sensor_kind=kind,
        is_archived=False,
        status__in=['new', 'acknowledged', 'in_progress']
    ).order_by('-created_at').first()

    # ----------------------------------------------
    # VALEUR ANORMALE
    # ----------------------------------------------

    if value > threshold:

        severity = (
            'critical'
            if value >= threshold * 1.5
            else 'high'
        )

        anomaly_reappeared = False

        if active:

            # Une anomalie réapparaît après un retour à la normale.
            if active.normal_returned_at:

                anomaly_reappeared = True

                maintenant = timezone.now()

                active.description += (
                    f'\n\nNouvelle anomalie détectée le '
                    f'{timezone.localtime(maintenant).strftime("%d/%m/%Y à %H:%M:%S")}. '
                    f'Valeur : {value} {unit}.'
                )

                active.normal_returned_at = None

            active.description = (
                active.description.rstrip()
                + f'\nDernière valeur anormale : {value} {unit}. '
                + f'Seuil configuré : {threshold} {unit}.'
            )

            active.severity = severity
            active.last_measurement = measurement

            active.save(update_fields=[
                'description',
                'severity',
                'last_measurement',
                'normal_returned_at',
                'updated_at'
            ])

        else:

            description = (
                f'{label} anormale détectée automatiquement par le capteur DHT11. '
                f'Dernière valeur reçue : {value} {unit}. '
                f'Seuil configuré : {threshold} {unit}.'
            )

            active = Incident.objects.create(
                title=title,
                description=description,
                summary=description[:300],
                severity=severity,
                status='new',
                source='sensor',
                sensor_kind=kind,
                last_measurement=measurement
            )

            print(f"Nouvel incident créé : INC-{active.pk}")

        IncidentMeasurement.objects.get_or_create(
            incident=active,
            measurement=measurement
        )

        # Mettre à jour le résumé après les modifications.
        active.summary = active.description[:300]
        active.save(update_fields=['summary', 'updated_at'])

        # Chaîne d'alerte : première anomalie ou nouvelle anomalie.
        if anomaly_reappeared:
            alerts.restart_escalation(active)
        else:
            alerts.ensure_escalation_for_incident(active)

        print(
            f"Mesure {measurement.pk} associée à INC-{active.pk}"
        )

    # ----------------------------------------------
    # RETOUR À LA NORMALE
    # ----------------------------------------------

    elif active:

        IncidentMeasurement.objects.get_or_create(
            incident=active,
            measurement=measurement
        )

        maintenant = timezone.now()

        # Enregistrer le retour à la normale une seule fois
        # jusqu'à une éventuelle nouvelle anomalie.
        if active.normal_returned_at is None:

            active.normal_returned_at = maintenant

            active.description += (
                f'\n\nRetour à la normale détecté le '
                f'{timezone.localtime(maintenant).strftime("%d/%m/%Y à %H:%M:%S")}. '
                f'Dernière valeur : {value} {unit}. '
                f'L’incident reste ouvert en attente de sa résolution par un opérateur.'
            )

        active.last_measurement = measurement
        active.summary = active.description[:300]

        # IMPORTANT : ne pas modifier status ni resolved_at.
        active.save(update_fields=[
            'normal_returned_at',
            'last_measurement',
            'description',
            'summary',
            'updated_at'
        ])

        # La valeur est revenue sous le seuil : on arrête les relances.
        # L'incident reste ouvert et sera clôturé manuellement.
        alerts.close_escalation(active, reason='normal')

        print(
            f"Retour à la normale pour INC-{active.pk}. "
            "Incident toujours ouvert."
        )


# ==================================================
# API GET : RECUPERER LES MESURES
# ==================================================

@api_view(['GET'])
def Dlist(request):

    mesures = Dht11.objects.filter(
        temp__isnull=False,
        hum__isnull=False
    ).order_by('-dt')

    serializer = DHT11serialize(mesures, many=True)

    return Response({
        "data": serializer.data
    })


# ==================================================
# API POST : ENREGISTRER UNE MESURE
# ==================================================

@api_view(['POST'])
def dht_post(request):

    temperature_recue = request.data.get('temp')
    humidite_recue = request.data.get('hum')

    if temperature_recue in (None, ''):
        return Response({
            "message": "Température manquante. Mesure refusée.",
            "errors": {"temp": "Ce champ est obligatoire."}
        }, status=400)

    if humidite_recue in (None, ''):
        return Response({
            "message": "Humidité manquante. Mesure refusée.",
            "errors": {"hum": "Ce champ est obligatoire."}
        }, status=400)

    serializer = DHT11serialize(data=request.data)

    if not serializer.is_valid():
        return Response({
            "message": "Données invalides. Mesure refusée.",
            "errors": serializer.errors
        }, status=400)

    temperature = serializer.validated_data['temp']
    humidite = serializer.validated_data['hum']

    if not TEMP_MIN_VALID <= temperature <= TEMP_MAX_VALID:
        return Response({
            "message": "Température hors limites. Mesure refusée.",
            "errors": {
                "temp": (
                    f"La température doit être comprise entre "
                    f"{TEMP_MIN_VALID} et {TEMP_MAX_VALID} °C."
                )
            }
        }, status=400)

    if not HUM_MIN_VALID <= humidite <= HUM_MAX_VALID:
        return Response({
            "message": "Humidité hors limites. Mesure refusée.",
            "errors": {
                "hum": (
                    f"L'humidité doit être comprise entre "
                    f"{HUM_MIN_VALID} et {HUM_MAX_VALID} %."
                )
            }
        }, status=400)

    data = serializer.save()

    temperature = data.temp
    humidite = data.hum

    print("\n========== NOUVELLE MESURE ==========")
    print("ID :", data.id)
    print("Date :", data.dt)
    print("Température :", temperature, "°C")
    print("Humidité :", humidite, "%")
    print("=====================================")

    mettre_a_jour_incident_capteur(
        'temperature',
        temperature,
        data
    )

    mettre_a_jour_incident_capteur(
        'humidity',
        humidite,
        data
    )

    verifier_alertes(temperature, humidite)

    # Le capteur poste régulièrement : c'est aussi l'horloge qui fait
    # progresser les relances (aucun cron obligatoire pour la démo).
    alerts.check_pending_escalations()

    # Incident lié à cette mesure (utile pour le test manuel et l'Arduino).
    incident = Incident.objects.filter(
        last_measurement=data,
        is_archived=False,
    ).order_by('-created_at').first()

    return Response({
        "message": "Mesure enregistrée avec succès.",
        "data": DHT11serialize(data).data,
        "seuils": {
            "temperature_max": TEMP_MAX,
            "humidite_max": HUM_MAX,
        },
        "alerte": {
            "declenchee": (
                temperature > TEMP_MAX or humidite > HUM_MAX
            ),
            "incident_id": incident.pk if incident else None,
        },
    }, status=201)