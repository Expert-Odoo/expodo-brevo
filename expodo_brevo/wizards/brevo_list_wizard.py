from odoo import api, fields, models


class BrevoListWizard(models.TransientModel):
    _name = "brevo.list.wizard"
    _description = "Add contacts to Brevo lists"

    partner_ids = fields.Many2many("res.partner", string="Contacts")
    list_ids = fields.Many2many("brevo.list", string="Brevo lists")
    action = fields.Selection(
        [("add", "Add to these lists"), ("remove", "Remove from these lists")],
        default="add", required=True,
    )
    send_now = fields.Boolean("Send to Brevo now", default=True)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if self.env.context.get("active_model") == "res.partner" and "partner_ids" in fields_list:
            res["partner_ids"] = [(6, 0, self.env.context.get("active_ids") or [])]
        return res

    def action_apply(self):
        self.ensure_one()
        command = 4 if self.action == "add" else 3
        self.partner_ids.write({"brevo_list_ids": [(command, l.id) for l in self.list_ids]})
        if self.send_now and self.action == "add":
            missing = self.list_ids.filtered(lambda l: not l.brevo_id)
            if missing:
                missing.action_create_in_brevo()
            result = self.env["brevo.service"]._push_partners(self.partner_ids)
            return self.env["brevo.service"]._notify_result(result)
        return {"type": "ir.actions.act_window_close"}
