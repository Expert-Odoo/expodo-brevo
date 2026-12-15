from odoo import api, fields, models

# Fields whose change makes a synchronized contact "to send again"
SYNC_TRIGGER_FIELDS = {"name", "email", "phone", "function", "ref", "is_company", "brevo_list_ids"}


class ResPartner(models.Model):
    _inherit = "res.partner"

    brevo_id = fields.Integer("Brevo ID", copy=False, readonly=True)
    brevo_list_ids = fields.Many2many(
        "brevo.list", "brevo_list_partner_rel", "partner_id", "list_id",
        string="Brevo lists", copy=False,
    )
    brevo_sync_state = fields.Selection(
        [("none", "Not sent"), ("pending", "To send"), ("done", "Synchronized"), ("error", "Error")],
        string="Brevo status", default="none", copy=False, readonly=True, index=True,
    )
    brevo_last_sync = fields.Datetime("Last Brevo synchronization", copy=False, readonly=True)
    brevo_error = fields.Char("Brevo error", copy=False, readonly=True)
    brevo_unsubscribed = fields.Boolean(
        "Unsubscribed in Brevo", copy=False, readonly=True,
        help="This contact is blacklisted for emails in Brevo (unsubscribe, complaint...).",
    )

    def _brevo_trigger_fields(self):
        mapped = self.env["brevo.attribute.mapping"].sudo().search([]).mapped("field_id.name")
        return SYNC_TRIGGER_FIELDS | set(mapped)

    def _brevo_mark_pending(self):
        to_mark = self.filtered(lambda p: p.brevo_sync_state != "pending" and (p.brevo_list_ids or p.brevo_id))
        if to_mark and self.env["ir.config_parameter"].sudo().get_param("expodo_brevo.auto_sync") == "True":
            to_mark.with_context(brevo_no_sync=True).write({"brevo_sync_state": "pending"})

    @api.model_create_multi
    def create(self, vals_list):
        partners = super().create(vals_list)
        if not self.env.context.get("brevo_no_sync"):
            partners.filtered("brevo_list_ids")._brevo_mark_pending()
        return partners

    def write(self, vals):
        if self.env.context.get("brevo_no_sync"):
            return super().write(vals)
        old_lists = {}
        if "brevo_list_ids" in vals:
            old_lists = {p.id: p.brevo_list_ids for p in self}
        res = super().write(vals)
        if old_lists:
            removed = [(lst, p) for p in self for lst in old_lists[p.id] - p.brevo_list_ids]
            self.env["brevo.service"]._remove_memberships(removed)
        if set(vals) & self._brevo_trigger_fields():
            self._brevo_mark_pending()
        return res

    def action_brevo_sync(self):
        result = self.env["brevo.service"]._push_partners(self)
        return self.env["brevo.service"]._notify_result(result)
