from django.db import models
from django.contrib.auth.models import User


class Dht11(models.Model):
    temp = models.FloatField(null=True)
    hum = models.FloatField(null=True)
    dt = models.DateTimeField(auto_now_add=True, null=True)

    def __str__(self):
        return f"{self.temp}°C / {self.hum}% - {self.dt}"


class Incident(models.Model):

    SEVERITY_CHOICES = [
        ('low', 'Faible'),
        ('medium', 'Moyenne'),
        ('high', 'Élevée'),
        ('critical', 'Critique'),
    ]

    STATUS_CHOICES = [
        ('new', 'Nouveau'),
        ('acknowledged', 'Pris en charge'),
        ('in_progress', 'En cours'),
        ('resolved', 'Résolu'),
    ]

    SOURCE_CHOICES = [
        ('legacy', 'Historique'),
        ('sensor', 'Capteur'),
    ]

    SENSOR_KIND_CHOICES = [
        ('temperature', 'Température'),
        ('humidity', 'Humidité'),
        ('both', 'Température et humidité'),
    ]

    title = models.CharField(max_length=180)
    description = models.TextField()
    summary = models.TextField(blank=True)
    location = models.CharField(max_length=180, blank=True)

    severity = models.CharField(
        max_length=20,
        choices=SEVERITY_CHOICES,
        default='medium'
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='new'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    resolved_at = models.DateTimeField(null=True, blank=True)

    # Date du retour à la normale, sans résolution automatique.
    normal_returned_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_incidents'
    )

    assigned_to = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_incidents'
    )

    is_archived = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True, blank=True)

    source = models.CharField(
        max_length=20,
        choices=SOURCE_CHOICES,
        default='legacy'
    )

    sensor_kind = models.CharField(
        max_length=20,
        choices=SENSOR_KIND_CHOICES,
        blank=True,
        default=''
    )

    last_measurement = models.ForeignKey(
        Dht11,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='related_incidents'
    )

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"INC-{self.pk or 'NEW'} — {self.title}"


class IncidentReceipt(models.Model):

    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name='receipts'
    )

    operator = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='incident_receipts'
    )

    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        # Plusieurs accusés peuvent exister pour un même incident :
        # un par cycle d'alerte (une nouvelle anomalie relance la chaîne
        # et doit pouvoir être acquittée par un autre opérateur).
        ordering = ['-received_at']

    def __str__(self):
        return f"{self.operator.username} - INC-{self.incident_id}"


class IncidentComment(models.Model):

    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name='comments'
    )

    author = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='incident_comments'
    )

    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"{self.author.username} - INC-{self.incident_id}"


class TeamComment(models.Model):

    author = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='team_comments'
    )

    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return (
            f"Commentaire de {self.author.username} "
            f"- {self.created_at:%Y-%m-%d %H:%M}"
        )


class IncidentMeasurement(models.Model):

    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name='measurements'
    )

    measurement = models.ForeignKey(
        Dht11,
        on_delete=models.CASCADE,
        related_name='incident_measurements'
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['incident', 'measurement'],
                name='unique_incident_measurement'
            )
        ]
        ordering = ['measurement__dt']

    def __str__(self):
        return f"INC-{self.incident_id} - Mesure {self.measurement_id}"


# =====================================================
# IDENTITÉ ET RANG DES OPÉRATEURS (1, 2, 3)
# =====================================================

class OperatorProfile(models.Model):
    """
    Complète le compte Django de l'opérateur avec un rang fixe :
    Opérateur 1, Opérateur 2 ou Opérateur 3.
    C'est ce rang qui pilote l'escalade automatique des alertes.
    """

    RANK_CHOICES = [
        (1, 'Opérateur 1'),
        (2, 'Opérateur 2'),
        (3, 'Opérateur 3'),
    ]

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='operator_profile'
    )

    rank = models.PositiveSmallIntegerField(
        choices=RANK_CHOICES,
        unique=True,
        null=True,
        blank=True,
        help_text="Ordre d'appel automatique en cas d'alerte."
    )

    phone = models.CharField(
        max_length=30,
        blank=True,
        default='',
        help_text="Numéro de téléphone (facultatif)."
    )

    telegram_chat_id = models.CharField(
        max_length=64,
        blank=True,
        default='',
        help_text=(
            "Chat Telegram personnel de l'opérateur. "
            "Laisser vide pour utiliser le chat global."
        )
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['rank', 'user__username']

    def __str__(self):
        if self.rank:
            return f"Opérateur {self.rank} — {self.user.username}"
        return f"Opérateur (non classé) — {self.user.username}"

    @property
    def display_name(self):
        return self.user.get_full_name() or self.user.username


# =====================================================
# ESCALADE AUTOMATIQUE DES ALERTES
# =====================================================

class AlertEscalation(models.Model):
    """
    État de la chaîne d'alerte d'un incident.
    Étape 1 : Opérateur 1 (+ relance)
    Étape 2 : Opérateurs 1 et 2 (+ relance)
    Étape 3 : Opérateurs 1, 2 et 3 (relances successives)
    """

    STAGE_LABELS = {
        1: 'Opérateur 1',
        2: 'Opérateurs 1 et 2',
        3: 'Opérateurs 1, 2 et 3',
    }

    incident = models.OneToOneField(
        Incident,
        on_delete=models.CASCADE,
        related_name='escalation'
    )

    stage = models.PositiveSmallIntegerField(default=1)
    attempt = models.PositiveSmallIntegerField(default=1)

    is_active = models.BooleanField(default=True)

    started_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    next_send_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-started_at']

    def __str__(self):
        return (
            f"INC-{self.incident_id} — étape {self.stage} "
            f"(tentative {self.attempt})"
        )

    @property
    def stage_label(self):
        return self.STAGE_LABELS.get(self.stage, f'Étape {self.stage}')


class OperatorAlert(models.Model):
    """
    Journal de communication : chaque message réellement envoyé
    (ou à envoyer dans l'application) à un opérateur.
    """

    STATUS_CHOICES = [
        ('sent', 'Envoyé'),
        ('no_response', 'Sans réponse'),
        ('acknowledged', 'Accusé de réception'),
        ('cancelled', 'Annulé'),
    ]

    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name='operator_alerts'
    )

    operator = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='alert_messages'
    )

    stage = models.PositiveSmallIntegerField(default=1)
    attempt = models.PositiveSmallIntegerField(default=1)

    channel = models.CharField(max_length=120, default='Application')
    message = models.TextField()

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='sent'
    )

    # Photo des mesures au moment de l'alerte.
    temperature_min = models.FloatField(null=True, blank=True)
    temperature_max = models.FloatField(null=True, blank=True)
    humidity_min = models.FloatField(null=True, blank=True)
    humidity_max = models.FloatField(null=True, blank=True)
    last_value = models.FloatField(null=True, blank=True)
    last_unit = models.CharField(max_length=10, blank=True, default='')

    sent_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['sent_at', 'id']

    def __str__(self):
        return (
            f"INC-{self.incident_id} → {self.operator.username} "
            f"[{self.get_status_display()}]"
        )