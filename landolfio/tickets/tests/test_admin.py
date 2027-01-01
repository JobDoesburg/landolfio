from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounting.models import Contact
from inventory.models.asset import Asset
from inventory.models.collection import Collection
from tickets.models import Ticket, TicketType


class TicketAdminChangelistQueryTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="admin", password="password", email="admin@example.com"
        )
        self.client.force_login(self.user)
        self.url = reverse("admin:tickets_ticket_changelist")
        self.collection = Collection.objects.create(name="Collection")

    def _create_tickets(self, prefix, count):
        for i in range(count):
            ticket_type = TicketType.objects.create(name=f"Type {prefix}{i}")
            contact = Contact.objects.create(
                first_name="First", last_name=f"{prefix}{i}"
            )
            ticket = Ticket.objects.create(
                ticket_type=ticket_type,
                contact=contact,
                assigned_to=self.user,
                description="",
            )
            ticket.assets.add(
                Asset.objects.create(name=f"{prefix}{i}", collection=self.collection)
            )

    def _count_queries(self):
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return len(ctx.captured_queries)

    def test_changelist_query_count_does_not_scale_with_tickets(self):
        self._create_tickets("a", 2)
        baseline = self._count_queries()
        self._create_tickets("b", 5)
        self.assertEqual(self._count_queries(), baseline)


class TicketAdminAssigneeTest(TestCase):
    def test_staff_can_choose_assignee_without_permission_to_view_users(self):
        user = get_user_model().objects.create_user(username="staff", is_staff=True)
        user.user_permissions.add(Permission.objects.get(codename="add_ticket"))
        self.client.force_login(user)
        response = self.client.get(reverse("admin:tickets_ticket_add"))
        self.assertContains(
            response, f'<option value="{user.pk}">staff</option>', html=True
        )
