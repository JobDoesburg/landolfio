from datetime import timedelta
from unittest import mock

import anthropic
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounting.models import Contact
from assistant.claude import do_step, get_tools
from assistant.models import Conversation, Note, ToolCall
from assistant.navigation import describe_page, open_page
from assistant.templatetags.assistant_tags import as_answer
from inventory.models.asset import Asset
from inventory.models.remarks import Remark
from inventory_frontend.context_processors import CUSTOMER_MODE_COOKIE
from inventory_frontend.tests.base import FrontendTestCase
from mcp_server.tools import ToolError
from tickets.models import Ticket


def say(text):
    return {"type": "text", "text": text}


def use(name, pk="call_1", **arguments):
    return {"type": "tool_use", "id": pk, "name": name, "input": arguments}


def make_rate_limit(message):
    return anthropic.RateLimitError(message, response=mock.Mock(), body=None)


@override_settings(ASSISTANT_ENABLED=True)
class AssistantTestCase(FrontendTestCase):
    needs_explanation = False

    def setUp(self):
        super().setUp()
        self.violin = self.create_asset("V1", location=self.shop)
        patch = mock.patch("assistant.claude.ask_claude", side_effect=self.answer)
        self.ask_claude = patch.start()
        self.addCleanup(patch.stop)
        if not self.needs_explanation:
            patch = mock.patch("assistant.claude.find_objection", return_value=None)
            patch.start()
            self.addCleanup(patch.stop)
        self.answers = []
        self.requests = []

    def answer(self, messages, instructions, tools):
        self.requests.append([dict(message) for message in messages])
        content = self.answers.pop(0)
        response = mock.Mock()
        response.to_dict.return_value = {"content": content, "usage": {}}
        return response

    def post(self, name, *args, **data):
        return self.client.post(reverse(f"assistant:{name}", args=args), data)

    def ask(self, text, *answers, page="/new/dashboard/"):
        """Ask something, and do steps until the assistant is ready."""
        self.answers += answers
        response = self.post("ask", text=text, page=page)
        self.conversation = Conversation.objects.latest("pk")
        return self.finish(response)

    def finish(self, response):
        while response.context["state"] == "busy":
            response = self.post("step", self.conversation.pk)
        return response

    def decide(self, decision, **data):
        response = self.post("decide", self.conversation.pk, decision=decision, **data)
        return self.finish(response)

    def get_remarks(self):
        return [remark.remark for remark in Remark.objects.all()]


class ConversationTest(AssistantTestCase):
    def test_look_something_up(self):
        response = self.ask(
            "Waar is deze?",
            [use("get_asset", number="V1")],
            [say("In **Shop**.")],
            page=self.violin.get_absolute_url(),
        )
        self.assertContains(response, "<strong>Shop</strong>")
        self.assertEqual(response.context["state"], "idle")
        self.assertIn("(asset V1, ", self.requests[0][0]["content"][0]["text"])
        result = self.requests[1][-1]["content"][0]
        self.assertEqual(result["tool_use_id"], "call_1")
        self.assertIn('"number": "V1"', result["content"][0]["text"])
        self.assertFalse(result["is_error"])

    def test_history_only_grows(self):
        self.ask("Een", [use("get_asset", number="V1")], [say("Ja")])
        self.ask("Twee", [say("Nee")])
        for earlier, later in zip(self.requests, self.requests[1:]):
            self.assertEqual(later[: len(earlier)], earlier)

    def test_change_only_after_approval(self):
        response = self.ask(
            "Zet erbij", [use("add_remark", number="V1", remark="Kras")]
        )
        self.assertEqual(response.context["state"], "waiting")
        self.assertContains(response, "Kras")
        self.post("step", self.conversation.pk)
        self.assertEqual(self.get_remarks(), [])
        self.answers.append([say("Klaar")])
        call = ToolCall.objects.get()
        self.decide("approve", call=call.pk)
        self.assertEqual(self.get_remarks(), ["Kras"])
        self.decide("approve", call=call.pk)
        self.assertEqual(self.get_remarks(), ["Kras"])

    def test_numbers_are_readable_for_the_browser(self):
        self.ask("Hoi", [say("Hallo")])
        message = self.conversation.messages.last()
        for pk in (1234, 1235):
            message.calls.create(
                pk=pk,
                tool_use_id=str(pk),
                name="add_remark",
                arguments={},
                state="waiting",
                preview={"subject": "V1"},
            )
        response = self.client.get(reverse("assistant:conversation"))
        self.assertContains(response, 'maxlength="4000"')
        self.assertContains(response, 'name="call" value="1234"')
        self.assertContains(response, 'name="shown" value="1235"')

    def test_decline(self):
        self.ask("Zet erbij", [use("add_remark", number="V1", remark="Kras")])
        self.answers.append([say("Goed")])
        self.decide("decline", call=ToolCall.objects.get().pk)
        self.assertEqual(self.get_remarks(), [])
        self.assertTrue(self.requests[-1][-1]["content"][0]["is_error"])

    def test_approve_all_that_were_shown(self):
        response = self.ask(
            "Twee",
            [
                use("add_remark", "a", number="V1", remark="Een"),
                use("add_remark", "b", number="V1", remark="Twee"),
            ],
        )
        self.assertEqual(response.context["waiting_count"], 2)
        first, second = ToolCall.objects.all()
        self.decide("approve", shown=[first.pk])
        self.assertEqual(self.get_remarks(), [])
        self.answers.append([say("Klaar")])
        self.decide("approve", shown=[first.pk, second.pk])
        self.assertEqual(sorted(self.get_remarks()), ["Een", "Twee"])
        results = self.requests[-1][-1]["content"]
        self.assertEqual([item["tool_use_id"] for item in results], ["a", "b"])

    def test_other_question_declines(self):
        self.ask("Zet erbij", [use("add_remark", number="V1", remark="Kras")])
        self.ask("Laat maar", [say("Goed")])
        self.assertEqual(self.get_remarks(), [])
        self.assertEqual(ToolCall.objects.get().state, "declined")
        kinds = [block["type"] for block in self.requests[-1][-1]["content"]]
        self.assertEqual(kinds, ["tool_result", "text", "text"])

    def test_wrong_change_is_not_shown(self):
        response = self.ask(
            "Zet erbij",
            [use("add_remark", number="X9", remark="Kras")],
            [say("Die is er niet")],
        )
        self.assertEqual(response.context["state"], "idle")
        self.assertEqual(ToolCall.objects.get().state, "failed")

    def test_preview_has_names_and_old_values(self):
        contact = Contact.objects.create(first_name="Clara", last_name="Schumann")
        self.ask(
            "Verhuur",
            [
                use(
                    "change_status",
                    number="V1",
                    status="issued_rent",
                    contact=contact.pk,
                    date="2026-02-20",
                )
            ],
        )
        rows = {row["new"] for row in ToolCall.objects.get().preview["rows"]}
        self.assertIn("Clara Schumann", rows)
        self.assertNotIn("issued_rent", rows)
        self.assertEqual(Asset.objects.get(name="V1").current_status, "available")

    def test_only_one_step_at_a_time(self):
        self.post("ask", text="Hoi", page="/")
        conversation = Conversation.objects.get()
        later = timezone.now() + timedelta(minutes=1)
        Conversation.objects.update(busy_until=later)
        self.assertFalse(do_step(conversation))
        self.ask_claude.assert_not_called()

    def test_interrupted_change_is_not_repeated(self):
        self.ask("Zet erbij", [use("add_remark", number="V1", remark="Kras")])
        ToolCall.objects.update(state="running")
        self.answers.append([say("Ik kijk het na")])
        self.post("step", self.conversation.pk)
        self.assertEqual(self.get_remarks(), [])
        self.assertEqual(ToolCall.objects.get().state, "failed")

    def test_error_and_retry(self):
        patch = mock.patch("assistant.claude.ask_claude", wraps=None)
        with patch as ask_claude:
            ask_claude.side_effect = ValueError
            with self.assertLogs("assistant.claude", "ERROR"):
                response = self.ask("Hoi")
        self.assertEqual(response.context["state"], "failed")
        self.answers.append([say("Hallo")])
        response = self.finish(self.post("retry", self.conversation.pk))
        self.assertContains(response, "Hallo")


class ExplanationTest(AssistantTestCase):
    needs_explanation = True
    change = use("add_remark", number="V1", remark="Kras")
    explanation = use(
        "explain_situation",
        "call_2",
        situation="De viool is **terug**.",
        checks=[
            {"subject": "Borg", "state": "open", "finding": "Nog niet teruggestort."}
        ],
        plan="Ik zet de kras erbij.",
    )

    def test_shown_above_the_change(self):
        response = self.ask("Zet erbij", [self.change, self.explanation])
        self.assertEqual(response.context["waiting_count"], 1)
        html = response.content.decode()
        self.assertIn("<strong>terug</strong>", html)
        self.assertLess(html.index("teruggestort"), html.index("Kras</dd>"))
        self.answers.append([say("Klaar")])
        self.decide("approve", call=ToolCall.objects.get(name="add_remark").pk)
        self.assertEqual(self.get_remarks(), ["Kras"])

    def test_change_without_explanation_is_refused(self):
        response = self.ask("Zet erbij", [self.change], [self.explanation, self.change])
        self.assertEqual(response.context["waiting_count"], 1)
        self.assertTrue(self.requests[1][-1]["content"][0]["is_error"])
        self.assertNotContains(response, 'fa-triangle-exclamation fa-fw" aria-hidden')

    def test_incomplete_explanation_does_not_count(self):
        empty = use("explain_situation", "call_2", situation="", checks=[], plan="x")
        response = self.ask("Zet erbij", [empty, self.change], [say("Goed")])
        self.assertEqual(response.context["state"], "idle")

    def test_every_question_needs_an_explanation(self):
        self.ask("Zet erbij", [self.explanation, self.change])
        response = self.ask("Nog een", [self.change], [say("Goed")])
        self.assertEqual(response.context["state"], "idle")

    def test_other_question_while_waiting(self):
        self.ask("Zet erbij", [self.explanation, self.change])
        response = self.ask("Waarom?", [say("Daarom")])
        self.assertContains(response, "Daarom")

    def explain(self, *states):
        checks = [{"subject": "Borg", "state": s, "finding": "Ja"} for s in states]
        arguments = {"situation": "Terug.", "plan": "Sluiten."}
        return use("explain_situation", "call_2", checks=checks, **arguments)

    def test_ticket_closes_only_when_all_is_right(self):
        ticket = Ticket.objects.create(description="Borg terug")
        close = use("update_ticket", id=ticket.pk, closed=True)
        for states in ([], ["right", "open"], ["unknown"], ["proposed"]):
            with self.subTest(states=states):
                response = self.ask(
                    "Sluit", [self.explain(*states), close], [say("Nog niet")]
                )
                self.assertEqual(response.context["state"], "idle")
                self.assertNotContains(response, "The ticket stays open")
        response = self.ask("Sluit", [self.explain("right"), close])
        self.assertEqual(response.context["waiting_count"], 1)
        self.answers.append([say("Klaar")])
        waiting = ToolCall.objects.get(state=ToolCall.State.WAITING)
        self.decide("approve", call=waiting.pk)
        ticket.refresh_from_db()
        self.assertTrue(ticket.closed)

    def test_ticket_closes_after_the_changes_were_checked(self):
        ticket = Ticket.objects.create(description="Kras")
        close = use("update_ticket", "call_3", id=ticket.pk, closed=True)
        proposed = self.explain("proposed")
        self.ask("Zet erbij", [proposed, self.change])
        self.answers += [[close], [self.explain("right"), close]]
        response = self.decide(
            "approve", call=ToolCall.objects.get(name="add_remark").pk
        )
        self.assertEqual(response.context["waiting_count"], 1)
        self.assertTrue(self.requests[-1][-1]["content"][0]["is_error"])

    def test_open_ticket_can_be_updated(self):
        ticket = Ticket.objects.create(description="Borg terug")
        update = use("update_ticket", id=ticket.pk, description="Borg terug. Gebeld.")
        response = self.ask("Werk bij", [self.explain("open"), update])
        self.assertEqual(response.context["waiting_count"], 1)

    def test_learning_needs_no_explanation(self):
        response = self.ask("Leer", [use("remember", text="CS is een cellostok")])
        self.assertEqual(response.context["state"], "waiting")


class NewConversationTest(AssistantTestCase):
    def ask_something_else(self, *calls):
        self.ask("Een", [say("Ja")])
        self.first = self.conversation
        self.answers.append([use("start_new_conversation"), *calls])
        self.answers.append([say("Nieuw antwoord")])
        response = self.post("ask", text="Twee", page="/new/tickets/")
        while response.context["state"] == "busy":
            pk = response.context["conversation"].pk
            response = self.post("step", pk, page="/new/tickets/")
        self.conversation = response.context["conversation"]
        return response

    def test_other_subject(self):
        response = self.ask_something_else()
        self.assertEqual(self.conversation.previous, self.first)
        self.assertContains(response, "Nieuw antwoord")
        self.assertNotContains(response, "Een")
        self.assertEqual(len(self.requests[-1]), 1)
        context, question = self.requests[-1][0]["content"]
        self.assertIn("Page: /new/tickets/", context["text"])
        self.assertEqual(question["text"], "Twee")
        response = self.client.get(reverse("assistant:conversation"))
        self.assertEqual(response.context["conversation"], self.conversation)

    def test_nothing_else_is_done(self):
        self.ask_something_else(
            use("add_remark", "call_2", number="V1", remark="Kras"),
        )
        self.assertFalse(ToolCall.objects.filter(state="waiting").exists())
        self.assertEqual(self.get_remarks(), [])

    def test_go_back(self):
        self.ask_something_else()
        self.answers += [[use("start_new_conversation", "call_3")], [say("Hier dan")]]
        response = self.post("previous", self.conversation.pk)
        self.conversation = self.first
        response = self.finish(response)
        self.assertEqual(response.context["conversation"], self.first)
        self.assertContains(response, "Hier dan")
        self.assertEqual(Conversation.objects.count(), 2)

    def test_go_back_only_before_the_next_question(self):
        response = self.ask_something_else()
        url = reverse("assistant:previous", args=[self.conversation.pk])
        self.assertContains(response, url)
        self.assertNotContains(self.ask("Drie", [say("Ja")]), url)

    def test_not_for_the_first_question(self):
        self.ask("Een", [use("start_new_conversation")], [say("Ja")])
        self.assertEqual(Conversation.objects.count(), 1)

    def test_not_of_somebody_else(self):
        other = Conversation.objects.create(
            user=get_user_model().objects.create_user("other")
        )
        self.assertEqual(self.post("previous", other.pk).status_code, 404)


class RefreshTest(AssistantTestCase):
    def test_page_is_outdated_after_a_change(self):
        ticket = Ticket.objects.create(description="Snaar")
        response = self.ask("Sluit", [use("update_ticket", id=ticket.pk, closed=True)])
        self.assertNotContains(response, "data-page-changed")
        response = self.post(
            "decide",
            self.conversation.pk,
            decision="approve",
            shown=ToolCall.objects.get().pk,
        )
        self.assertNotContains(response, "data-page-changed")
        response = self.post("step", self.conversation.pk)
        ticket.refresh_from_db()
        self.assertTrue(ticket.closed)
        self.assertContains(response, "data-page-changed")
        self.answers.append([say("Klaar")])
        response = self.finish(response)
        self.assertNotContains(response, "data-page-changed")

    def test_not_after_looking_something_up(self):
        self.answers.append([use("get_asset", number="V1")])
        self.post("ask", text="Waar?", page="/new/dashboard/")
        pk = Conversation.objects.get().pk
        self.post("step", pk)
        self.assertNotContains(self.post("step", pk), "data-page-changed")


class MemoryTest(AssistantTestCase):
    def change(self, **data):
        return self.client.post(reverse("assistant:memory"), data, follow=True)

    def test_learn_after_approval(self):
        response = self.ask(
            "Met CS bedoelen we een cellostok",
            [say("Duidelijk."), use("remember", text="CS is een cellostok")],
        )
        self.assertContains(response, "Duidelijk.")
        self.assertFalse(Note.objects.exists())
        self.answers.append([say("Onthouden")])
        self.decide("approve", call=ToolCall.objects.get().pk)
        self.assertEqual(Note.objects.get().created_by, self.user)
        self.post("new")
        self.ask("Wat is CS?", [say("Een cellostok")])
        note = Note.objects.get()
        question = self.requests[-1][0]["content"][0]["text"]
        self.assertIn(f"<memory>\n{note.pk}: CS is een cellostok\n</memory>", question)

    def test_correct_a_note(self):
        note = Note.objects.create(text="CS is een celloset")
        self.ask("Nee", [use("remember", text="CS is een cellostok", note=note.pk)])
        rows = {row["new"] for row in ToolCall.objects.get().preview["rows"]}
        self.assertEqual(rows, {"CS is een cellostok", "CS is een celloset"})
        self.answers.append([say("Verbeterd")])
        self.decide("approve", call=ToolCall.objects.get().pk)
        self.assertEqual(Note.objects.get().text, "CS is een cellostok")

    def test_only_new_notes_later_in_a_conversation(self):
        Note.objects.create(text="Een")
        self.ask("Hoi", [say("Hallo")])
        self.change(action="save", text="Twee")
        self.ask("En nu", [say("Ja")])
        question = self.requests[-1][-1]["content"][0]["text"]
        self.assertIn("Twee", question)
        self.assertNotIn("Een", question)

    def test_page(self):
        self.assertContains(self.change(action="save", text="CS is een stok"), "CS is")
        note = Note.objects.get()
        self.change(action="save", note=note.pk, text="CS is een cellostok")
        note.refresh_from_db()
        self.assertEqual(note.text, "CS is een cellostok")
        self.change(action="save", text="x" * 501)
        self.assertEqual(Note.objects.count(), 1)
        self.change(action="delete", note=note.pk)
        self.assertFalse(Note.objects.exists())

    def test_page_only_with_permission(self):
        self.client.force_login(get_user_model().objects.create_user("clerk"))
        self.assertEqual(self.change(action="save", text="x").status_code, 403)
        self.assertFalse(Note.objects.exists())


class AccessTest(AssistantTestCase):
    def test_permission(self):
        user = get_user_model().objects.create_user("clerk", password="x")
        self.client.force_login(user)
        self.assertEqual(self.post("ask", text="Hoi").status_code, 403)
        self.assertNotContains(self.client.get(self.url("dashboard")), "assistant.js")
        user.user_permissions.add(Permission.objects.get(codename="use_assistant"))
        self.assertEqual(self.post("ask", text="Hoi").status_code, 200)
        self.assertContains(self.client.get(self.url("dashboard")), "assistant.js")

    def test_conversation_of_somebody_else(self):
        other = get_user_model().objects.create_user("other")
        conversation = Conversation.objects.create(user=other)
        for name in ("step", "retry", "decide"):
            self.assertEqual(self.post(name, conversation.pk).status_code, 404)

    def test_customer_mode(self):
        self.client.cookies[CUSTOMER_MODE_COOKIE] = "true"
        self.assertEqual(self.post("ask", text="Hoi").status_code, 403)
        self.assertNotContains(self.client.get(self.url("list")), "assistant.js")

    @override_settings(ASSISTANT_ENABLED=False)
    def test_disabled(self):
        self.assertEqual(self.post("ask", text="Hoi").status_code, 403)
        self.assertNotContains(self.client.get(self.url("dashboard")), "assistant.js")


class NavigationTest(AssistantTestCase):
    def test_open_page_once(self):
        url = self.url("list") + "?q=V1"
        response = self.ask(
            "Ga naar V1",
            [use("open_page", url=f"http://localhost:8000{url}")],
            [say("Kijk maar")],
        )
        self.assertContains(response, 'data-page-to-open="/new/list/?q=V1"')
        response = self.client.get(reverse("assistant:conversation"))
        self.assertNotContains(response, "data-page-to-open")

    def test_only_own_pages(self):
        for url in (
            "https://evil.example/new/list/",
            "//evil.example/new/list/",
            "javascript:alert(1)",
            "/admin/",
            "/accounts/logout/",
            self.url("customer_mode"),
            "/nothing/",
        ):
            with self.subTest(url=url), self.assertRaises(ToolError):
                open_page(url)
        self.assertEqual(open_page(self.url("tickets")), self.url("tickets"))

    def test_describe_page(self):
        ticket = Ticket.objects.create(description="Snaar")
        url = ticket.get_absolute_url()
        self.assertIn(f"(ticket {ticket.pk}, open)", describe_page(url))
        ticket.closed = True
        ticket.save()
        self.assertIn(f"(ticket {ticket.pk}, closed)", describe_page(url))
        self.assertEqual(describe_page("https://evil.example/"), "unknown")


class ClaudeTest(FrontendTestCase):
    def test_answer_is_safe(self):
        html = as_answer(
            "[a](https://evil.example/?q=1) [b](/new/list/) [c](//evil.example) "
            "![x](https://evil.example/x.png) <script>alert(1)</script> "
            "[d](javascript:alert(1)) [e](https://moneybird.com/1)"
        )
        self.assertNotIn("evil.example", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("javascript", html)
        self.assertIn('href="/new/list/"', html)
        self.assertIn('href="https://moneybird.com/1"', html)

    def test_read_only_tools(self):
        names = {tool["name"] for tool in get_tools(read_only=True)}
        self.assertIn("get_asset", names)
        self.assertFalse(names & {"change_status", "remember", "open_page"})
        self.assertFalse(names & {"get_report", "search_transactions"})

    @override_settings(ANTHROPIC_API_KEY="wrong", ASSISTANT_ENABLED=True)
    def test_errors_of_claude(self):
        for error, text in (
            (anthropic.APITimeoutError(request=mock.Mock()), "op tijd"),
            (TypeError(), "ANTHROPIC_API_KEY"),
            (make_rate_limit("Rate limit reached"), "te druk"),
            (
                make_rate_limit("AI usage budget exceeded for this request"),
                "Het budget voor de assistent is op",
            ),
        ):
            with (
                self.subTest(text=text),
                mock.patch("anthropic.Anthropic") as client,
            ):
                client.return_value.beta.messages.create.side_effect = error
                self.client.post(reverse("assistant:ask"), {"text": "Hoi"})
                pk = Conversation.objects.latest("pk").pk
                response = self.client.post(reverse("assistant:step", args=[pk]))
                self.assertContains(response, text)
