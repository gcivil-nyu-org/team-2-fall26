from django.urls import path
from . import views

app_name = 'events'
urlpatterns = [
    path('<int:pk>/save/', views.save_event_view, name='save'),
    path('<int:pk>/invite/', views.invite_event_view, name='invite'),
    path('interests/', views.interests_view, name='interests'),
    path('recommended/', views.recommended_events_view, name='recommended'),
    path('', views.events_view, name='list'),
    path('<int:pk>/', views.event_view, name='detail'),
]
