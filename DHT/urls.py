
from django.urls import path
from . import api, views


urlpatterns = [

    # ==============================================
    # TABLEAU DE BORD ET AUTHENTIFICATION
    # ==============================================

    path('', views.dashboard, name='incidents-dashboard'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),

    # ==============================================
    # JOURNAL DES INCIDENTS
    # ==============================================

    path(
        'incidents/<int:pk>/',
        views.incident_detail,
        name='incident-detail'
    ),

    path(
        'incidents/<int:pk>/acknowledge/',
        views.acknowledge_incident,
        name='incident-acknowledge'
    ),

    path(
        'incidents/<int:pk>/resolve/',
        views.resolve_incident,
        name='incident-resolve'
    ),

    # ==============================================
    # ARCHIVES DES INCIDENTS
    # ==============================================

    path('archives/', views.archives, name='incident-archives'),

    # ==============================================
    # GROUPE GÉNÉRAL DES OPÉRATEURS
    # ==============================================

    path('groupe/', views.team_group, name='team-group'),

    # ==============================================
    # GESTION DES OPÉRATEURS
    # ==============================================

    path('operators/', views.operators, name='operators'),

    path(
        'operators/<int:pk>/edit/',
        views.operator_edit,
        name='operator-edit'
    ),

    path(
        'operators/<int:pk>/delete/',
        views.operator_delete,
        name='operator-delete'
    ),

    # ==============================================
    # MONITORING ET EXPORT
    # ==============================================

    path(
        'monitoring/',
        views.sensor_dashboard,
        name='sensor-dashboard'
    ),

    path(
        'export-csv/',
        views.export_measurements_csv,
        name='export-measurements-csv'
    ),

    # ==============================================
    # API DU CAPTEUR DHT11
    # ==============================================

    path('list/', api.Dlist, name='dht-list'),
    path('post/', api.dht_post, name='dht-post'),

    # ==============================================
    # TEST
    # ==============================================

    path('test/', views.test, name='test'),
]
