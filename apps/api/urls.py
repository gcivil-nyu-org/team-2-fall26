from django.urls import path

from . import views


app_name = 'api'

urlpatterns = [
    path('session/', views.session_view, name='session'),
    path('announcement/', views.announcement_view, name='announcement'),
    path('auth/login/', views.login_view, name='login'),
    path('auth/signup/', views.signup_view, name='signup'),
    path('auth/logout/', views.logout_view, name='logout'),
    path('account/deactivate/', views.account_deactivate_view, name='account_deactivate'),
    path('account/', views.account_delete_view, name='account_delete'),
    path('auth/password-reset/', views.password_reset_request_view, name='password_reset_request'),
    path('auth/password-reset/confirm/', views.password_reset_confirm_view, name='password_reset_confirm'),
    path('profile/', views.profile_view, name='profile'),
    path('profile/picture/', views.profile_picture_view, name='profile_picture'),
    path('profile/privacy/', views.profile_privacy_view, name='profile_privacy'),
    path('auth/change-password/', views.change_password_view, name='change_password'),
    path('profile/notifications/', views.profile_notifications_view, name='profile_notifications'),
    path('dashboard/', views.dashboard_view, name='dashboard'),
    path('courses/', views.courses_view, name='courses'),
    path('courses/<int:pk>/', views.course_view, name='course'),
    path('courses/<int:pk>/assignments/', views.course_assignments_view, name='course_assignments'),
    path('courses/<int:pk>/exams/', views.course_exams_view, name='course_exams'),
    path('assignments/', views.assignments_view, name='assignments'),
    path('assignments/<int:pk>/', views.assignment_view, name='assignment'),
    path('exams/<int:pk>/', views.exam_view, name='exam'),
]
