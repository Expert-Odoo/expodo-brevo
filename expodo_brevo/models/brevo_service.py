import logging
import re
from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import email_normalize

from .brevo_api import BrevoError

_logger = logging.getLogger(__name__)

BULK_THRESHOLD = 20
BULK_CHUNK = 2000
# Brevo default attributes that get an automatic mapping when they exist
DEFAULT_MAPPINGS = {
    "SMS": "phone",
    "JOB_TITLE": "function",
    "EXT_ID": "ref",
}
NAME_ATTRIBUTES = ("FIRSTNAME", "LASTNAME")


class BrevoService(models.AbstractModel):
    _name = "brevo.service"
    _inherit = ["brevo.api.mixin"]
    _description = "Brevo synchronization engine"

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _param(self, key, default=False):
        return self.env["ir.config_parameter"].sudo().get_param("expodo_brevo." + key, default)

    def _set_param(self, key, value):
        self.env["ir.config_parameter"].sudo().set_param("expodo_brevo." + key, value)

    def _log(self, *args, **kwargs):
        return self.env["brevo.sync.log"]._log(*args, **kwargs)

    @api.model
    def _notify_result(self, result, import_mode=False):
        if import_mode:
            message = self.env._(
                "%(done)s contact(s) imported from Brevo, %(created)s created in Odoo.",
                done=result.get("done", 0), created=result.get("created", 0))
        else:
            message = self.env._("%(done)s contact(s) sent to Brevo.", done=result.get("done", 0))
        if result.get("errors"):
            message += " " + self.env._("%(errors)s error(s), see Brevo > Synchronization log.",
                                        errors=result["errors"])
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Brevo"),
                "message": message,
                "type": "warning" if result.get("errors") else "success",
                "sticky": False,
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    @api.model
    def _normalize_phone(self, phone):
        """Brevo only accepts phone numbers with their country code."""
        if not phone:
            return False
        number = re.sub(r"[^\d+]", "", phone)
        if number.startswith("00"):
            number = "+" + number[2:]
        if not number.startswith("+") or len(number) < 8:
            return False
        return number

    @api.model
    def _field_value(self, partner, field):
        value = partner[field.name]
        if field.ttype == "many2one":
            return value.display_name or False
        if field.ttype == "selection":
            return dict(partner._fields[field.name]._description_selection(self.env)).get(value) or False
        if field.ttype == "boolean":
            return bool(value)
        if field.ttype == "date":
            return fields.Date.to_string(value) if value else False
        if field.ttype == "datetime":
            return fields.Date.to_string(value.date()) if value else False
        return value if value not in (None, False, "") else False

    @api.model
    def _partner_attributes(self, partner, mappings=None):
        if mappings is None:
            mappings = self.env["brevo.attribute.mapping"].search([])
        attributes = {}
        if self._param("split_name") == "True" and not partner.is_company and partner.name:
            parts = partner.name.strip().split(" ", 1)
            attributes["FIRSTNAME"] = parts[0]
            attributes["LASTNAME"] = parts[1] if len(parts) > 1 else ""
        for mapping in mappings:
            value = self._field_value(partner, mapping.field_id)
            name = mapping.attribute_id.name
            if name in ("SMS", "WHATSAPP", "LANDLINE_NUMBER"):
                value = self._normalize_phone(value)
            if value is False:
                continue
            attributes[name] = value
        return attributes

    @api.model
    def _get_odoo_folder_id(self, client):
        folders = client.get_folders()
        for folder in folders:
            if folder.get("name") == "Odoo":
                return folder["id"]
        return client.create_folder("Odoo").get("id")

    # ------------------------------------------------------------------
    # Lists and attributes
    # ------------------------------------------------------------------
    @api.model
    def _import_lists(self):
        client = self._brevo_client()
        try:
            folders = {f["id"]: f.get("name") for f in client.get_folders()}
            lists = client.get_lists()
        except BrevoError as e:
            self._log(self.env._("Import lists"), "error", 0, e.message)
            raise UserError(self.env._("Brevo error: %s", e.message)) from e
        List = self.env["brevo.list"].with_context(active_test=False, brevo_no_sync=True)
        created = 0
        for item in lists:
            vals = {
                "name": item.get("name"),
                "folder_name": folders.get(item.get("folderId")) or False,
                "brevo_subscriber_count": item.get("uniqueSubscribers") or item.get("totalSubscribers") or 0,
            }
            rec = List.search([("brevo_id", "=", item["id"])], limit=1)
            if rec:
                rec.write(vals)
            else:
                List.create(dict(vals, brevo_id=item["id"]))
                created += 1
        self._log(self.env._("Import lists"), "success", len(lists),
                  self.env._("%(created)s new list(s).", created=created))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Brevo"),
                "message": self.env._("%(count)s list(s) found in Brevo, %(created)s new.",
                                      count=len(lists), created=created),
                "type": "success",
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    @api.model
    def _import_attributes(self):
        client = self._brevo_client()
        try:
            attributes = client.get_attributes()
        except BrevoError as e:
            raise UserError(self.env._("Brevo error: %s", e.message)) from e
        Attribute = self.env["brevo.attribute"]
        Mapping = self.env["brevo.attribute.mapping"].with_context(active_test=False)
        partner_fields = self.env["ir.model.fields"].search([("model", "=", "res.partner")])
        by_name = {f.name: f for f in partner_fields}
        for item in attributes:
            if item.get("category") not in ("normal", "global", None):
                continue
            name = item.get("name")
            attribute = Attribute.search([("name", "=", name)], limit=1)
            vals = {"category": item.get("category"), "attr_type": item.get("type")}
            if attribute:
                attribute.write(vals)
            else:
                attribute = Attribute.create(dict(vals, name=name))
            field_name = DEFAULT_MAPPINGS.get(name)
            if field_name and field_name in by_name and not Mapping.search([("attribute_id", "=", attribute.id)]):
                Mapping.create({"attribute_id": attribute.id, "field_id": by_name[field_name].id})
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Brevo"),
                "message": self.env._("%s attribute(s) loaded from Brevo.", len(attributes)),
                "type": "success",
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    # ------------------------------------------------------------------
    # Odoo -> Brevo
    # ------------------------------------------------------------------
    @api.model
    def _push_partners(self, partners):
        """Create or update the partners in Brevo, with their lists."""
        client = self._brevo_client()
        partners = partners.with_context(brevo_no_sync=True)
        result = {"done": 0, "errors": 0}
        mappings = self.env["brevo.attribute.mapping"].search([])
        blacklisted = set(self.env["mail.blacklist"].sudo().search([]).mapped("email"))
        valid = self.env["res.partner"]
        for partner in partners:
            if not email_normalize(partner.email or ""):
                partner.write({"brevo_sync_state": "error",
                               "brevo_error": self.env._("No valid email address.")})
                result["errors"] += 1
            else:
                valid |= partner
        if not valid:
            return result
        if len(valid) <= BULK_THRESHOLD:
            for partner in valid:
                ok = self._push_one(client, partner, mappings, blacklisted)
                result["done" if ok else "errors"] += 1
        else:
            groups = defaultdict(lambda: self.env["res.partner"])
            for partner in valid:
                list_ids = tuple(sorted(l.brevo_id for l in partner.brevo_list_ids if l.brevo_id))
                if list_ids and email_normalize(partner.email) not in blacklisted:
                    groups[list_ids] |= partner
                else:
                    ok = self._push_one(client, partner, mappings, blacklisted)
                    result["done" if ok else "errors"] += 1
            for list_ids, group in groups.items():
                for start in range(0, len(group), BULK_CHUNK):
                    chunk = group[start:start + BULK_CHUNK]
                    body = [{"email": email_normalize(p.email),
                             "attributes": self._partner_attributes(p, mappings)} for p in chunk]
                    try:
                        client.import_contacts(body, list_ids)
                    except BrevoError as e:
                        chunk.write({"brevo_sync_state": "error", "brevo_error": e.message})
                        result["errors"] += len(chunk)
                        self._log(self.env._("Bulk export"), "error", len(chunk), e.message)
                        continue
                    chunk.write({"brevo_sync_state": "done", "brevo_error": False,
                                 "brevo_last_sync": fields.Datetime.now()})
                    result["done"] += len(chunk)
        self._log(self.env._("Send contacts to Brevo"),
                  "warning" if result["errors"] else "success", result["done"],
                  self.env._("%(errors)s error(s).", errors=result["errors"]) if result["errors"] else False)
        return result

    @api.model
    def _push_one(self, client, partner, mappings, blacklisted):
        email = email_normalize(partner.email)
        attributes = self._partner_attributes(partner, mappings)
        list_ids = [l.brevo_id for l in partner.brevo_list_ids if l.brevo_id]
        is_blacklisted = True if email in blacklisted else None
        try:
            try:
                res = client.upsert_contact(email, attributes, list_ids, is_blacklisted)
            except BrevoError as e:
                # A badly formatted phone number makes Brevo refuse the whole
                # contact: retry without phone attributes.
                if e.status == 400 and any(k in attributes for k in ("SMS", "WHATSAPP", "LANDLINE_NUMBER")):
                    for key in ("SMS", "WHATSAPP", "LANDLINE_NUMBER"):
                        attributes.pop(key, None)
                    res = client.upsert_contact(email, attributes, list_ids, is_blacklisted)
                else:
                    raise
        except BrevoError as e:
            partner.write({"brevo_sync_state": "error", "brevo_error": e.message})
            return False
        vals = {"brevo_sync_state": "done", "brevo_error": False, "brevo_last_sync": fields.Datetime.now()}
        if res.get("id"):
            vals["brevo_id"] = res["id"]
        partner.write(vals)
        return True

    @api.model
    def _remove_memberships(self, pairs):
        """pairs: list of (brevo.list, res.partner) removed in Odoo."""
        pairs = [(lst, partner) for lst, partner in pairs
                 if lst.brevo_id and email_normalize(partner.email or "")]
        if not pairs:
            return
        client = self._brevo_client(raise_if_missing=False)
        if not client:
            return
        by_list = defaultdict(set)
        for lst, partner in pairs:
            by_list[lst].add(email_normalize(partner.email))
        for lst, emails in by_list.items():
            try:
                client.remove_from_list(lst.brevo_id, sorted(emails))
            except BrevoError as e:
                # "Contact already removed" is not an error for us
                if e.status != 400:
                    self._log(self.env._("Remove from list %s", lst.name), "error", len(emails), e.message)
                continue
            self._log(self.env._("Remove from list %s", lst.name), "success", len(emails))

    # ------------------------------------------------------------------
    # Brevo -> Odoo
    # ------------------------------------------------------------------
    @api.model
    def _import_brevo_contacts(self, contacts, force_lists=None, create=False):
        """Update Odoo partners from Brevo contact dicts.

        force_lists: lists the contacts must be added to (list import).
        create: create missing partners (in lists allowing it).
        """
        Partner = self.env["res.partner"].with_context(brevo_no_sync=True)
        lists = self.env["brevo.list"].with_context(active_test=False).search([("brevo_id", "!=", 0)])
        list_by_brevo = {l.brevo_id: l for l in lists}
        reverse = self.env["brevo.attribute.mapping"].search([
            ("import_back", "=", True), ("field_id.ttype", "in", ("char", "text"))])
        import_unsub = self._param("import_unsubscribes") == "True"
        Blacklist = self.env["mail.blacklist"].sudo()
        result = {"done": 0, "created": 0, "errors": 0}
        for contact in contacts:
            email = email_normalize(contact.get("email") or "")
            if not email:
                continue
            partners = Partner.search([("email_normalized", "=", email)])
            brevo_lists = self.env["brevo.list"]
            for list_id in contact.get("listIds") or []:
                if list_id in list_by_brevo:
                    brevo_lists |= list_by_brevo[list_id]
            if force_lists:
                brevo_lists |= force_lists
            if not partners:
                if not (create or brevo_lists.filtered("import_new_contacts")):
                    continue
                attrs = contact.get("attributes") or {}
                name = " ".join(filter(None, [attrs.get("FIRSTNAME"), attrs.get("LASTNAME")])) or email
                vals = {"name": name, "email": email}
                for mapping in reverse:
                    if attrs.get(mapping.attribute_id.name):
                        vals[mapping.field_id.name] = str(attrs[mapping.attribute_id.name])
                partners = Partner.create(vals)
                result["created"] += 1
            for partner in partners:
                vals = {
                    "brevo_unsubscribed": bool(contact.get("emailBlacklisted")),
                    "brevo_last_sync": fields.Datetime.now(),
                }
                if contact.get("id"):
                    vals["brevo_id"] = contact["id"]
                if force_lists:
                    # List import: add, never remove
                    vals["brevo_list_ids"] = [(4, l.id) for l in brevo_lists]
                elif partner.brevo_sync_state != "pending":
                    # Change import: lists known in Odoo follow Brevo, unless
                    # the partner has local changes not sent yet.
                    keep = partner.brevo_list_ids.filtered(lambda l: not l.brevo_id)
                    vals["brevo_list_ids"] = [(6, 0, (keep | brevo_lists).ids)]
                if partner.brevo_sync_state != "pending":
                    vals.update(brevo_sync_state="done", brevo_error=False)
                partner.write(vals)
            if contact.get("emailBlacklisted") and import_unsub:
                if not Blacklist.with_context(active_test=False).search([("email", "=", email)], limit=1).active:
                    Blacklist._add(email, message=self.env._("Unsubscribed in Brevo"))
            result["done"] += 1
        return result

    @api.model
    def _pull_changes(self):
        client = self._brevo_client(raise_if_missing=False)
        if not client:
            return False
        since = self._param("last_pull")
        start = fields.Datetime.now()
        try:
            contacts = list(client.get_contacts(modified_since=since))
        except BrevoError as e:
            self._log(self.env._("Import changes from Brevo"), "error", 0, e.message)
            return False
        result = self._import_brevo_contacts(contacts)
        self._set_param("last_pull", start.strftime("%Y-%m-%dT%H:%M:%S.000Z"))
        self._log(self.env._("Import changes from Brevo"), "success", result["done"],
                  self.env._("%(created)s contact(s) created in Odoo.", created=result["created"]))
        return result

    # ------------------------------------------------------------------
    # Crons
    # ------------------------------------------------------------------
    @api.model
    def _cron_push_pending(self):
        if not self._brevo_api_key():
            return
        partners = self.env["res.partner"].search([("brevo_sync_state", "=", "pending")], limit=5000)
        if partners:
            self._push_partners(partners)

    @api.model
    def _cron_pull_changes(self):
        if not self._brevo_api_key():
            return
        self._pull_changes()
