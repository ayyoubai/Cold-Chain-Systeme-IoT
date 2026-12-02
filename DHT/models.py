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
        constraints = [
            models.UniqueConstraint(
                fields=['incident'],
                name='unique_receipt_per_incident'
            )
        ]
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