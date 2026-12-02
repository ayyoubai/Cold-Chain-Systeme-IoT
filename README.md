# Monitoring Lot – Système IoT DHT11 et gestion automatique des incidents

## Fonctionnalités

- Réception et stockage des mesures du capteur DHT11 (température, humidité, date/heure).
- Dashboard IoT avec affichage de la dernière mesure, âge de réception et graphiques historiques.
- Filtrage des graphiques par date/heure et export CSV de toutes les mesures de la période.
- Détection automatique des incidents lorsque les seuils sont dépassés.
- Un incident actif par type d'anomalie (température ou humidité) : les mesures suivantes actualisent l'incident existant.
- Résolution automatique lorsque la valeur revient sous le seuil.
- Notifications Telegram et e-mail conservées.
- Trois comptes opérateurs au maximum, gérés par l'administrateur.
- Espace de commentaires commun aux opérateurs.
- Accusé de réception individuel de chaque incident par chaque opérateur.

## Rôles

### Administrateur (`is_staff=True`)
- Consulte le tableau de bord.
- Consulte le monitoring IoT.
- Crée, modifie et supprime les comptes opérateurs.
- Ne crée, ne modifie, n'assigne et n'archive aucun incident.

### Opérateurs (`is_staff=False`)
- Consultent le dashboard des incidents et le monitoring.
- Consultent tous les incidents.
- Accusent réception individuellement des incidents.
- Publient des commentaires dans le groupe commun.
- Ne créent, ne modifient et ne suppriment pas les incidents ou les comptes.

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

- `/` : dashboard selon le rôle.
- `/monitoring/` : dashboard IoT.
- `/export-csv/` : export CSV filtré (utilisateur connecté).
- `/groupe/` : commentaires communs (opérateurs).
- `/operators/` : gestion des comptes (administrateur).
- `/incidents/<id>/` : consultation et accusé de réception (opérateurs).
- `/post/` : réception des mesures du capteur.
- `/list/` : historique JSON des mesures.

## Remarque sur les données existantes

Les incidents déjà présents dans la base sont conservés et identifiés comme historiques (`source='legacy'`). Les nouveaux incidents générés par le capteur sont identifiés comme automatiques (`source='sensor'`).
