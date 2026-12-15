from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.expodo_brevo.models.brevo_api import BrevoClient, BrevoError


@tagged("post_install", "-at_install")
class TestBrevo(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("expodo_brevo.api_key", "xkeysib-test")
        icp.set_param("expodo_brevo.split_name", "True")
        icp.set_param("expodo_brevo.import_unsubscribes", "True")
        icp.set_param("expodo_brevo.auto_sync", "True")
        cls.list_news = cls.env["brevo.list"].create({"name": "Newsletter", "brevo_id": 7})
        cls.partner = cls.env["res.partner"].create({
            "name": "Marie Curie", "email": "Marie.Curie@example.com", "phone": "06 12 34 56 78",
        })
        cls.calls = []

    def _fake_call(self, responses=None):
        responses = responses or {}
        calls = self.calls = []

        def fake(client, method, path, params=None, payload=None):
            calls.append((method, path, params, payload))
            for (m, p), value in responses.items():
                if m == method and path.startswith(p):
                    if isinstance(value, Exception):
                        raise value
                    return value(params, payload) if callable(value) else value
            return {}
        return patch.object(BrevoClient, "call", fake)

    def test_push_single_contact(self):
        sms = self.env["brevo.attribute"].search([("name", "=", "SMS")], limit=1) \
            or self.env["brevo.attribute"].create({"name": "SMS"})
        phone = self.env["ir.model.fields"]._get("res.partner", "phone")
        self.env["brevo.attribute.mapping"].search([("attribute_id", "=", sms.id)]).unlink()
        self.env["brevo.attribute.mapping"].create({"attribute_id": sms.id, "field_id": phone.id})
        self.partner.brevo_list_ids = self.list_news
        with self._fake_call({("POST", "/contacts"): {"id": 321}}):
            self.partner.action_brevo_sync()
        posts = [c for c in self.calls if c[0] == "POST" and c[1] == "/contacts"]
        self.assertEqual(len(posts), 1)
        payload = posts[0][3]
        self.assertEqual(payload["email"], "marie.curie@example.com")
        self.assertEqual(payload["listIds"], [7])
        self.assertEqual(payload["attributes"]["FIRSTNAME"], "Marie")
        self.assertEqual(payload["attributes"]["LASTNAME"], "Curie")
        # A local number without country code is not sent (Brevo would refuse it)
        self.assertNotIn("SMS", payload["attributes"])
        self.assertEqual(self.partner.brevo_sync_state, "done")
        self.assertEqual(self.partner.brevo_id, 321)

    def test_phone_normalization(self):
        service = self.env["brevo.service"]
        self.assertEqual(service._normalize_phone("+33 6 12 34 56 78"), "+33612345678")
        self.assertEqual(service._normalize_phone("0033 6.12.34.56.78"), "+33612345678")
        self.assertFalse(service._normalize_phone("06 12 34 56 78"))

    def test_push_error_kept_on_partner(self):
        with self._fake_call({("POST", "/contacts"): BrevoError("Invalid email", 400)}):
            self.partner.action_brevo_sync()
        self.assertEqual(self.partner.brevo_sync_state, "error")
        self.assertEqual(self.partner.brevo_error, "Invalid email")

    def test_bulk_import(self):
        partners = self.env["res.partner"].create([
            {"name": f"Contact {i}", "email": f"c{i}@example.com", "brevo_list_ids": [(6, 0, self.list_news.ids)]}
            for i in range(30)
        ])
        with self._fake_call({("POST", "/contacts/import"): {"processId": 1}}):
            self.env["brevo.service"]._push_partners(partners)
        imports = [c for c in self.calls if c[1] == "/contacts/import"]
        self.assertEqual(len(imports), 1)
        self.assertEqual(imports[0][3]["listIds"], [7])
        self.assertEqual(len(imports[0][3]["jsonBody"]), 30)
        self.assertTrue(all(p.brevo_sync_state == "done" for p in partners))

    def test_auto_sync_marks_pending(self):
        self.partner.with_context(brevo_no_sync=True).write({
            "brevo_list_ids": [(6, 0, self.list_news.ids)], "brevo_sync_state": "done"})
        self.partner.name = "Marie Skłodowska-Curie"
        self.assertEqual(self.partner.brevo_sync_state, "pending")
        with self._fake_call({("POST", "/contacts"): {}}):
            self.env["brevo.service"]._cron_push_pending()
        self.assertEqual(self.partner.brevo_sync_state, "done")

    def test_remove_from_list(self):
        self.partner.with_context(brevo_no_sync=True).brevo_list_ids = self.list_news
        with self._fake_call():
            self.partner.brevo_list_ids = [(3, self.list_news.id)]
        removes = [c for c in self.calls if c[1] == "/contacts/lists/7/contacts/remove"]
        self.assertEqual(len(removes), 1)
        self.assertEqual(removes[0][3]["emails"], ["marie.curie@example.com"])

    def test_import_lists(self):
        responses = {
            ("GET", "/contacts/folders"): {"folders": [{"id": 1, "name": "Your first folder"}], "count": 1},
            ("GET", "/contacts/lists"): {"lists": [
                {"id": 7, "name": "Newsletter renamed", "folderId": 1, "uniqueSubscribers": 12},
                {"id": 8, "name": "Customers", "folderId": 1, "uniqueSubscribers": 3},
            ], "count": 2},
        }
        with self._fake_call(responses):
            self.env["brevo.list"].action_import_lists()
        self.assertEqual(self.list_news.name, "Newsletter renamed")
        customers = self.env["brevo.list"].search([("brevo_id", "=", 8)])
        self.assertEqual(customers.folder_name, "Your first folder")
        self.assertEqual(customers.brevo_subscriber_count, 3)

    def test_pull_unsubscribe_and_new_contact(self):
        contacts = [
            {"id": 1, "email": "marie.curie@example.com", "emailBlacklisted": True, "listIds": [7],
             "attributes": {}},
            {"id": 2, "email": "new.subscriber@example.com", "emailBlacklisted": False, "listIds": [7],
             "attributes": {"FIRSTNAME": "Ada", "LASTNAME": "Lovelace"}},
            {"id": 3, "email": "nolist@example.com", "emailBlacklisted": False, "listIds": [],
             "attributes": {}},
        ]
        with self._fake_call({("GET", "/contacts"): {"contacts": contacts, "count": 3}}):
            self.env["brevo.service"]._pull_changes()
        self.assertTrue(self.partner.brevo_unsubscribed)
        self.assertIn(self.list_news, self.partner.brevo_list_ids)
        self.assertTrue(self.env["mail.blacklist"].search([("email", "=", "marie.curie@example.com")]))
        ada = self.env["res.partner"].search([("email", "=", "new.subscriber@example.com")])
        self.assertEqual(ada.name, "Ada Lovelace")
        self.assertEqual(ada.brevo_list_ids, self.list_news)
        self.assertFalse(self.env["res.partner"].search([("email", "=", "nolist@example.com")]))

    def test_create_list_in_brevo(self):
        new_list = self.env["brevo.list"].create({"name": "Salon 2027"})
        responses = {
            ("GET", "/contacts/folders"): {"folders": [], "count": 0},
            ("POST", "/contacts/folders"): {"id": 55},
            ("POST", "/contacts/lists"): {"id": 99},
        }
        with self._fake_call(responses):
            new_list.action_create_in_brevo()
        self.assertEqual(new_list.brevo_id, 99)
        create = [c for c in self.calls if c[0] == "POST" and c[1] == "/contacts/lists"]
        self.assertEqual(create[0][3], {"name": "Salon 2027", "folderId": 55})
