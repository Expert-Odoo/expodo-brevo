from datetime import timedelta

from odoo import api, fields, models


class BrevoSyncLog(models.Model):
    _name = "brevo.sync.log"
    _description = "Brevo synchronization log"
    _order = "id desc"

    name = fields.Char("Operation", required=True)
    state = fields.Selection(
        [("success", "Success"), ("warning", "Warning"), ("error", "Error")],
        required=True, default="success",
    )
    record_count = fields.Integer("Records")
    message = fields.Text()
    create_date = fields.Datetime("Date", readonly=True)

    @api.model
    def _log(self, name, state="success", record_count=0, message=False):
        return self.sudo().create({
            "name": name, "state": state,
            "record_count": record_count, "message": message,
        })

    @api.autovacuum
    def _gc_old_logs(self):
        limit = fields.Datetime.now() - timedelta(days=60)
        self.sudo().search([("create_date", "<", limit)]).unlink()
