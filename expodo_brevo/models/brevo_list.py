import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

from .brevo_api import BrevoError

_logger = logging.getLogger(__name__)


class BrevoList(models.Model):
    _name = "brevo.list"
    _inherit = ["brevo.api.mixin"]
    _description = "Brevo list"
    _order = "name"

    name = fields.Char(required=True)
    brevo_id = fields.Integer("Brevo ID", copy=False, readonly=True, index=True)
    folder_name = fields.Char("Brevo folder", readonly=True)
    active = fields.Boolean(default=True)
    import_new_contacts = fields.Boolean(
        "Create new Brevo subscribers in Odoo", default=True,
        help="When a contact subscribes to this list in Brevo (form, import...), "
             "it is created in Odoo at the next synchronization.",
    )
    brevo_subscriber_count = fields.Integer("Subscribers in Brevo", readonly=True)
    partner_ids = fields.Many2many(
        "res.partner", "brevo_list_partner_rel", "list_id", "partner_id", string="Contacts",
    )
    partner_count = fields.Integer("Contacts in Odoo", compute="_compute_partner_count")
    last_sync = fields.Datetime("Last synchronization", readonly=True, copy=False)

    _brevo_id_uniq = models.Constraint(
        "unique(brevo_id)", "This Brevo list is already linked to another Odoo list.",
    )

    @api.depends("partner_ids")
    def _compute_partner_count(self):
        for rec in self:
            rec.partner_count = len(rec.partner_ids)

    # ------------------------------------------------------------------
    # ORM
    # ------------------------------------------------------------------
    def write(self, vals):
        old_members = {}
        if "partner_ids" in vals and not self.env.context.get("brevo_no_sync"):
            old_members = {rec.id: rec.partner_ids for rec in self}
        res = super().write(vals)
        if "name" in vals and not self.env.context.get("brevo_no_sync"):
            client = self._brevo_client(raise_if_missing=False)
            if client:
                for rec in self.filtered("brevo_id"):
                    try:
                        client.update_list(rec.brevo_id, rec.name)
                    except BrevoError as e:
                        self.env["brevo.sync.log"]._log(
                            self.env._("Rename list %s", rec.name), "error", 1, e.message)
        if old_members:
            removed = []
            added = self.env["res.partner"]
            for rec in self:
                gone = old_members[rec.id] - rec.partner_ids
                removed += [(rec, partner) for partner in gone]
                added |= rec.partner_ids - old_members[rec.id]
            self.env["brevo.service"]._remove_memberships(removed)
            added._brevo_mark_pending()
        return res

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_create_in_brevo(self):
        client = self._brevo_client()
        try:
            folder_id = self.env["brevo.service"]._get_odoo_folder_id(client)
        except BrevoError as e:
            raise UserError(self.env._("Brevo error: %s", e.message)) from e
        for rec in self.filtered(lambda r: not r.brevo_id):
            try:
                res = client.create_list(rec.name, folder_id)
            except BrevoError as e:
                raise UserError(self.env._("Brevo refused to create the list %(name)s: %(error)s",
                                           name=rec.name, error=e.message)) from e
            rec.with_context(brevo_no_sync=True).write({"brevo_id": res.get("id"), "folder_name": "Odoo"})
            self.env["brevo.sync.log"]._log(self.env._("Create list %s in Brevo", rec.name), "success", 1)
        return True

    def action_push_members(self):
        partners = self.mapped("partner_ids")
        if any(not rec.brevo_id for rec in self):
            self.action_create_in_brevo()
        result = self.env["brevo.service"]._push_partners(partners)
        self.with_context(brevo_no_sync=True).write({"last_sync": fields.Datetime.now()})
        self._refresh_subscriber_count()
        return self.env["brevo.service"]._notify_result(result)

    def _refresh_subscriber_count(self):
        client = self._brevo_client(raise_if_missing=False)
        if not client:
            return
        for rec in self.filtered("brevo_id"):
            try:
                info = client.get_list(rec.brevo_id) or {}
            except BrevoError:
                continue
            count = info.get("uniqueSubscribers") or info.get("totalSubscribers") or 0
            rec.with_context(brevo_no_sync=True).write({"brevo_subscriber_count": count})

    def action_import_members(self):
        client = self._brevo_client()
        result = {"done": 0, "created": 0, "errors": 0}
        for rec in self.filtered("brevo_id"):
            try:
                contacts = list(client.get_list_contacts(rec.brevo_id))
            except BrevoError as e:
                raise UserError(self.env._("Brevo error: %s", e.message)) from e
            res = self.env["brevo.service"]._import_brevo_contacts(contacts, force_lists=rec, create=True)
            for key in result:
                result[key] += res.get(key, 0)
            rec.with_context(brevo_no_sync=True).write({
                "last_sync": fields.Datetime.now(),
                "brevo_subscriber_count": len(contacts),
            })
        self.env["brevo.sync.log"]._log(
            self.env._("Import list members"), "success", result["done"],
            self.env._("%(created)s contact(s) created in Odoo.", created=result["created"]))
        return self.env["brevo.service"]._notify_result(result, import_mode=True)

    def action_view_partners(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.name,
            "res_model": "res.partner",
            "view_mode": "list,form",
            "domain": [("brevo_list_ids", "in", self.ids)],
            "context": {"default_brevo_list_ids": [(6, 0, self.ids)]},
        }

    def action_import_lists(self):
        return self.env["brevo.service"]._import_lists()
