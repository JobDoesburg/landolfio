from django.urls import path

from assistant import views

app_name = "assistant"

urlpatterns = [
    path("", views.ConversationView.as_view(), name="conversation"),
    path("new/", views.NewConversationView.as_view(), name="new"),
    path("ask/", views.AskView.as_view(), name="ask"),
    path("<int:pk>/step/", views.StepView.as_view(), name="step"),
    path(
        "<int:pk>/previous/",
        views.PreviousConversationView.as_view(),
        name="previous",
    ),
    path("<int:pk>/retry/", views.RetryView.as_view(), name="retry"),
    path("<int:pk>/decide/", views.DecideView.as_view(), name="decide"),
    path("memory/", views.MemoryView.as_view(), name="memory"),
    path("problems/", views.ProblemListView.as_view(), name="problems"),
    path("problems/<int:pk>/", views.ProblemView.as_view(), name="problem"),
]
