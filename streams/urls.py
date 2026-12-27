from django.urls import path
from . import views

app_name = "streams"

urlpatterns = [
    path('', views.index, name='index'),
    path('sls-stats/<str:publisher_key>/', views.sls_stats, name='sls_stats'),
    path('api/streams-status/', views.streams_status_json, name='streams_status_json'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('create-stream/', views.create_stream, name='create_stream'),
    path('add-player/', views.add_player, name='add_player'),
    path('add-publisher-alias/<int:stream_id>/', views.add_publisher_alias, name='add_publisher_alias'),
    path('delete-stream/<int:stream_id>/', views.delete_stream, name='delete_stream'),
    path('delete-player/<int:stream_id>/', views.delete_player, name='delete_player_by_id'),
    path('delete-player/<int:stream_id>/<str:player_key>/', views.delete_player, name='delete_player'),
    path('delete-publisher-alias/<int:stream_id>/<int:alias_id>/', views.delete_publisher_alias, name='delete_publisher_alias'),
    path('rotate-stats-key/<int:stream_id>/', views.rotate_stats_key, name='rotate_stats_key'),
]
