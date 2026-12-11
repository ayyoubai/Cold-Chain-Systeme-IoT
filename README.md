# Monitoring Lot – Système IoT DHT11 et gestion automatique des incidents

## Fonctionnalités

- Réception et stockage des mesures du capteur DHT11 (température, humidité, date/heure).
- Dashboard IoT avec affichage de la dernière mesure, âge de réception et graphiques historiques.
- Filtrage des graphiques par date/heure et export CSV de toutes les mesures de la période.
- Détection automatique des incidents lorsque les seuils sont dépassés.
- Un incident actif par type d'anomalie (température ou humidité) : les mesures suivantes actualisent l'incident existant.
- Enregistrement du retour à la normale, puis clôture manuelle par un opérateur.
- Escalade automatique des alertes : Opérateur 1 → Opérateurs 1 et 2 → Opérateurs 1, 2 et 3, avec relances.
- Journal de communication : chaque message envoyé ou relancé est conservé et consultable.
- Température minimale et maximale affichées dans les alertes, le dashboard et les archives.
- Notifications Telegram et e-mail (chat global ou chat personnel par opérateur).
- Trois comptes opérateurs au maximum, numérotés 1, 2 et 3, gérés par l'administrateur.
- Espace de commentaires commun aux opérateurs et discussion propre à chaque incident.
- Accusé de réception unique par incident : le premier opérateur qui répond arrête l'escalade.
- Archives des incidents résolus, consultables en lecture seule.

## Rôles

### Administrateur (`is_staff=True`)
- Consulte le tableau de bord.
- Consulte le monitoring IoT.
- Crée, modifie et supprime les comptes opérateurs.
- Ne crée, ne modifie, n'assigne et n'archive aucun incident.

### Opérateurs (`is_staff=False`)
- Consultent le dashboard des incidents et le monitoring.
- Consultent tous les incidents.
- Accusent réception d'un incident (un seul accusé par incident, le premier arrête les relances).
- Résolvent et archivent les incidents.
- Consultent les archives et le journal de communication.
- Publient des commentaires dans le groupe commun et dans la discussion de chaque incident.
- Ne créent, ne modifient et ne suppriment pas les incidents ou les comptes.

## Escalade automatique des alertes

Chaque incident généré par le capteur démarre une chaîne d'alerte :

1. Message à l'**Opérateur 1**.
2. Sans accusé de réception après le délai : relance de l'**Opérateur 1**.
3. Sans accusé : message aux **Opérateurs 1 et 2**.
4. Sans accusé : relance des **Opérateurs 1 et 2**.
5. Sans accusé : message aux **Opérateurs 1, 2 et 3**.
6. Tant qu'aucun opérateur ne répond, le groupe 1, 2 et 3 est relancé.

Règles importantes :

- Le premier accusé de réception arrête immédiatement la chaîne.
- La résolution, l'archivage ou le retour à la normale arrêtent aussi les relances.
- Un incident resté acquitté mais non résolu est relancé après 30 minutes.
- Une nouvelle anomalie après un retour à la normale redémarre la chaîne à l'Opérateur 1.

Chaque opérateur reçoit l'alerte :

- dans l'application (journal interne) ;
- sur Telegram (chat personnel s'il est renseigné, sinon chat global) ;
- par e-mail à son adresse personnelle, ou à la boîte globale `EMAIL_HOST_USER` si aucun e-mail n'est renseigné sur son compte.
- Les alertes actives s'affichent dans le dashboard des opérateurs, pas dans le dashboard administrateur.
- Une **sonnette gratuite** est disponible dans le dashboard opérateur : sonnerie en boucle générée par le navigateur (PC et téléphone) + notification Windows, qui s'arrête uniquement à l'accusé de réception. Aucun service payant, aucun fichier audio externe.
- Sur téléphone, les notifications **Telegram** (gratuites) sonnent et vibrent déjà ; le navigateur du téléphone peut aussi biper si la page est ouverte.
- Le délai entre deux relances est de 1 minute par défaut, configurable dans `.env` :

```env
ALERT_REMINDER_DELAY_SECONDS=60
```

Les rangs 1, 2 et 3 sont attribués automatiquement dans l'ordre de création des comptes (zakaria = 1, Ayyoub = 2, achraf = 3 dans la base existante) et restent modifiables depuis **Gestion des opérateurs**.

L'escalade progresse à chaque mesure reçue du capteur, à l'ouverture des pages et via la commande de surveillance :

```powershell
python manage.py escalate_alerts           # une seule vérification
python manage.py escalate_alerts --force   # force l'étape suivante (test)
python manage.py escalate_alerts --watch   # surveillance continue
```

## Installation locale (Windows PowerShell)

```powershell
cd "C:\Users\PC\Desktop\Projet IOT"
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Copier `.env.example` vers `.env`, puis renseigner les secrets dans `.env` :
- `DJANGO_SECRET_KEY`
- `DJANGO_DEBUG`
- `DJANGO_ALLOWED_HOSTS`
- `EMAIL_HOST_USER`
- `EMAIL_HOST_PASSWORD`
- `TELEGRAM_TOKEN`
- `TELEGRAM_CHAT_ID`
- `ALERT_REMINDER_DELAY_SECONDS` (facultatif, 60 par défaut)

Ne jamais publier `.env` sur GitHub ou dans un ZIP partagé.

## Migration de la base existante

Faire une copie de sauvegarde de `db.sqlite3` avant toute migration, puis :

```powershell
python manage.py migrate
python manage.py check
python manage.py runserver
```

La migration `0003_automatic_incidents_team_comments` ajoute les champs de suivi des incidents automatiques et la table de commentaires du groupe. Elle ne supprime pas les mesures, les comptes, les incidents historiques ni les accusés de réception.

Les bases SQLite locales et PythonAnywhere sont séparées. Sur PythonAnywhere, sauvegarder la base du site, faire `git pull`, exécuter `python manage.py migrate` dans la console du site, puis recharger l'application web.

## Seuils

Les seuils se trouvent dans `DHT/api.py` :
- Température maximale : `TEMP_MAX = 25`
- Humidité maximale : `HUM_MAX = 70`

Un incident est créé au premier dépassement. Les mesures anormales suivantes mettent à jour cet incident jusqu'au retour à la normale.

## Routes principales

- `/` : dashboard administrateur ou opérateur selon le rôle.
- `/alerts/state/` : état JSON des alertes actives (sonnette du dashboard).
- `/monitoring/` : dashboard IoT.
- `/export-csv/` : export CSV filtré (utilisateur connecté).
- `/groupe/` : commentaires communs (opérateurs).
- `/journal/` : journal de communication des opérateurs (messages et relances).
- `/operators/` : gestion des comptes et des rangs (administrateur).
- `/incidents/<id>/` : consultation, discussion et accusé de réception (opérateurs).
- `/incidents/<id>/archive/` : archivage d'un incident résolu (opérateurs).
- `/archives/` : archives des incidents résolus et archivés (opérateurs).
- `/archives/<id>/` : consultation en lecture seule d'un incident archivé (opérateurs).
- `/post/` : réception des mesures du capteur.
- `/list/` : historique JSON des mesures.

## Remarque sur les données existantes

Les incidents déjà présents dans la base sont conservés et identifiés comme historiques (`source='legacy'`). Les nouveaux incidents générés par le capteur sont identifiés comme automatiques (`source='sensor'`).
