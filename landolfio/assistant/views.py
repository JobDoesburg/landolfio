from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.exceptions import PermissionDenied
from django.conf import settings
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import TemplateView

from accounting.models import Contact
from assistant.checks import (
    CHECKS,
    create_ticket,
    get_open_problems,
    update_problems,
)
from assistant.claude import (
    AssistantError,
    add_question,
    decide,
    do_step,
    get_last_message,
    get_state,
    has_changed,
)
from assistant.context_processors import PERMISSION
from assistant.models import Conversation, Note, Problem, ToolCall
from assistant.navigation import OPEN_PAGE, open_page
from assistant.open_points import find_open_points, find_subject
from inventory.models.asset import Asset
from inventory_frontend.context_processors import is_customer_mode
from mcp_server.tools import ToolError, call_tool

SESSION_KEY = "assistant_conversation"
PAGE_KEY = "assistant_page"
MAX_LENGTH = 4000


class AssistantMixin(PermissionRequiredMixin):
    permission_required = PERMISSION

    def dispatch(self, request, *args, **kwargs):
        if not settings.ASSISTANT_ENABLED or is_customer_mode(request):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_conversation(self, pk):
        return get_object_or_404(Conversation, pk=pk, user=self.request.user)

    def get_page_to_open(self, conversation):
        """The page that the assistant opened in the answer that is ready now."""
        asked = conversation.messages.exclude(text="").filter(role="user").last()
        call = ToolCall.objects.filter(
            message__conversation=conversation,
            message__pk__gt=asked.pk,
            name=OPEN_PAGE["name"],
            state=ToolCall.State.DONE,
        ).last()
        return open_page(call.arguments["url"]) if call else None

    def describe_start(self, conversation, page):
        """What is open on a page about which nothing was asked in the conversation."""
        path = page.partition("?")[0]
        if conversation and (
            get_state(conversation) != "idle"
            or self.request.session.get(PAGE_KEY) == path
        ):
            return {}
        subject = find_subject(path)
        if subject is None:
            return {}
        return {"subject": subject, "open_points": find_open_points(subject)}

    def show(self, conversation, is_new=False, delay=0, page=""):
        """The whole conversation. A page is only opened for an answer that is new."""
        context = {"max_length": MAX_LENGTH}
        if page:
            context |= self.describe_start(conversation, page)
        if conversation:
            conversation.refresh_from_db()
            state = get_state(conversation)
            context |= {
                "conversation": conversation,
                "entries": conversation.messages.prefetch_related("calls"),
                "state": state,
                "delay": delay,
                "is_changed": has_changed(conversation),
                "can_go_back": conversation.previous_id
                and conversation.messages.filter(role="user").exclude(text="").count()
                == 1,
            }
            if state == "waiting":
                waiting = get_last_message(conversation).calls.filter(
                    state=ToolCall.State.WAITING
                )
                context["waiting_count"] = len(waiting)
                context["email_count"] = sum(
                    bool(call.preview.get("is_email")) for call in waiting
                )
            if is_new and state == "idle":
                context["page_to_open"] = self.get_page_to_open(conversation)
        return render(self.request, "assistant/conversation.html", context)


class ConversationView(AssistantMixin, View):
    def get(self, request):
        pk = request.session.get(SESSION_KEY)
        return self.show(
            Conversation.objects.filter(pk=pk, user=request.user).first(),
            page=request.GET.get("page", ""),
        )


class NewConversationView(AssistantMixin, View):
    def post(self, request):
        request.session.pop(SESSION_KEY, None)
        return self.show(None, page=request.POST.get("page", ""))


class PreviousConversationView(AssistantMixin, View):
    def post(self, request, pk):
        conversation = self.get_conversation(pk)
        if conversation.previous:
            conversation = conversation.previous
            request.session[SESSION_KEY] = conversation.pk
        return self.show(conversation)


class AskView(AssistantMixin, View):
    def post(self, request):
        pk = request.session.get(SESSION_KEY)
        conversation = Conversation.objects.filter(pk=pk, user=request.user).first()
        text = request.POST.get("text", "").strip()[:MAX_LENGTH]
        if not text:
            return self.show(conversation)
        page = request.POST.get("page", "")
        is_busy = conversation and get_state(conversation) == "busy"
        if conversation is None or "new" in request.POST and not is_busy:
            conversation = Conversation.objects.create(
                user=request.user, previous=conversation
            )
            request.session[SESSION_KEY] = conversation.pk
        if not is_busy:
            request.session[PAGE_KEY] = page.partition("?")[0]
            try:
                add_question(conversation, text, page)
            except AssistantError:
                pass
        return self.show(conversation)


class StepView(AssistantMixin, View):
    def post(self, request, pk):
        conversation = self.get_conversation(pk)
        current = do_step(conversation, request.POST.get("page", ""))
        if current is None:
            return self.show(conversation, delay=2)
        request.session[SESSION_KEY] = current.pk
        return self.show(current, is_new=True)


class RetryView(AssistantMixin, View):
    def post(self, request, pk):
        conversation = self.get_conversation(pk)
        conversation.error = ""
        conversation.save(update_fields=["error"])
        return self.show(conversation)


class DecideView(AssistantMixin, View):
    """Approve or decline one change, or all changes that wait for that."""

    def post(self, request, pk):
        conversation = self.get_conversation(pk)
        calls = ToolCall.objects.filter(message__conversation=conversation)
        if "call" in request.POST:
            calls = calls.filter(pk=request.POST["call"])
        else:
            shown = request.POST.getlist("shown")
            calls = calls.filter(pk__in=shown)
        decide(calls, request.POST.get("decision") == "approve")
        return self.show(conversation)


class MemoryView(AssistantMixin, TemplateView):
    """What the assistant learned, to add, correct or delete."""

    template_name = "assistant/memory.html"

    def post(self, request):
        note = request.POST.get("note")
        arguments = {"note": get_object_or_404(Note, pk=note).pk} if note else {}
        name = "forget"
        if request.POST.get("action") == "save":
            name = "remember"
            arguments["text"] = request.POST.get("text", "")
        try:
            call_tool(name, arguments, request.user)
            messages.success(request, _("The memory is changed."))
        except ToolError as e:
            messages.error(request, _("This did not work:") + f" {e}")
        return redirect("assistant:memory")

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            notes=Note.objects.order_by("-pk"), max_length=Note.MAX_LENGTH, **kwargs
        )


class ProblemListView(AssistantMixin, TemplateView):
    template_name = "assistant/problems.html"

    def post(self, request):
        update_problems()
        messages.success(request, _("Everything is checked again."))
        return redirect("assistant:problems")

    def get_context_data(self, **kwargs):
        problems = sorted(
            get_open_problems(), key=lambda item: not item.details.get("solution")
        )
        names = {name for problem in problems for name in problem.details["assets"]}
        assets = {asset.name: asset for asset in Asset.objects.filter(name__in=names)}
        contacts = Contact.objects.in_bulk(
            {problem.details["contact"] for problem in problems} - {None}
        )
        groups = {}
        for problem in problems:
            details = problem.details
            problem.assets = [assets[n] for n in details["assets"] if n in assets]
            problem.contact = contacts.get(details["contact"])
            problem.solution = details.get("solution")
            groups.setdefault(problem.kind, []).append(problem)
        return super().get_context_data(
            groups=[
                {"check": check, "problems": groups[kind]}
                for kind, check in CHECKS.items()
                if kind in groups
            ],
            **kwargs,
        )


class ProblemView(AssistantMixin, View):
    def solve(self, problem):
        """Do the solution that was shown, unless something changed in the meantime."""
        update_problems()
        problem.refresh_from_db()
        solution = problem.details.get("solution") or {}
        is_same = solution.get("text") == self.request.POST.get("solution")
        if problem.resolved_at or not is_same or not solution.get("tool"):
            messages.warning(
                self.request, _("Something changed in the meantime. Look at it again.")
            )
            return
        try:
            call_tool(solution["tool"], solution["arguments"], self.request.user)
        except ToolError as e:
            messages.error(self.request, _("This did not work:") + f" {e}")
            return
        update_problems()
        messages.success(self.request, _("The solution is carried out."))

    def post(self, request, pk):
        problem = get_object_or_404(Problem, pk=pk, resolved_at=None)
        action = request.POST.get("action")
        if action == "ticket" and not problem.details["ticket"]:
            ticket = create_ticket(problem, request.user)
            messages.success(request, _("Ticket #%s is added.") % ticket.pk)
        elif action == "solve":
            self.solve(problem)
        elif action == "dismiss":
            problem.is_dismissed = True
            problem.save(update_fields=["is_dismissed"])
            messages.success(request, _("This is not shown anymore."))
        return redirect("assistant:problems")
