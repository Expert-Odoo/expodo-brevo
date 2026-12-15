from odoo import fields, models
from odoo.exceptions import UserError

from .brevo_api import BrevoClient, BrevoError


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    brevo_api_key = fields.Char("Brevo API key", config_parameter="expodo_brevo.api_key")
    brevo_auto_sync = fields.Boolean(
        "Automatic synchronization", config_parameter="expodo_brevo.auto_sync",
        help="Modified contacts that belong to a Brevo list are sent to Brevo every 15 minutes.",
    )
    brevo_split_name = fields.Boolean(
        "Split the name into first name and last name", config_parameter="expodo_brevo.split_name",
    )
    brevo_import_unsubscribes = fields.Boolean(
        "Import Brevo unsubscribes", config_parameter="expodo_brevo.import_unsubscribes",
        help="Contacts unsubscribed in Brevo are added to the Odoo email blacklist.",
    )

    def action_brevo_test_connection(self):
        self.ensure_one()
        if not self.brevo_api_key:
            raise UserError(self.env._("Enter your Brevo API key first."))
        try:
            account = BrevoClient(self.brevo_api_key).get_account()
        except BrevoError as e:
            raise UserError(self.env._("Connection to Brevo failed: %s", e.message)) from e
        plans = ", ".join(p.get("type", "") for p in account.get("plan") or [])
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Connected to Brevo"),
                "message": self.env._("Account %(email)s (%(company)s), plan: %(plan)s",
                                      email=account.get("email") or "",
                                      company=account.get("companyName") or "",
                                      plan=plans or "-"),
                "type": "success",
            },
        }
