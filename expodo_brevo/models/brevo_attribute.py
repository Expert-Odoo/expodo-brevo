from odoo import fields, models


class BrevoAttribute(models.Model):
    _name = "brevo.attribute"
    _description = "Brevo contact attribute"
    _order = "name"

    name = fields.Char(required=True, readonly=True)
    category = fields.Char(readonly=True)
    attr_type = fields.Char("Type", readonly=True)

    _name_uniq = models.Constraint("unique(name)", "This Brevo attribute already exists.")


class BrevoAttributeMapping(models.Model):
    _name = "brevo.attribute.mapping"
    _description = "Odoo field to Brevo attribute"
    _order = "sequence, id"

    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    attribute_id = fields.Many2one("brevo.attribute", "Brevo attribute", required=True, ondelete="cascade")
    field_id = fields.Many2one(
        "ir.model.fields", "Odoo field", required=True, ondelete="cascade",
        domain="[('model', '=', 'res.partner'), ('store', '=', True), "
               "('ttype', 'in', ('char', 'text', 'selection', 'integer', 'float', "
               "'monetary', 'boolean', 'date', 'datetime', 'many2one'))]",
    )
    import_back = fields.Boolean(
        "Also update Odoo", help="Copy the Brevo value back into this Odoo field "
                                 "when contacts are imported from Brevo (text fields only).",
    )

    _attribute_uniq = models.Constraint(
        "unique(attribute_id)", "Each Brevo attribute can only be mapped once.",
    )

    def action_load_attributes(self):
        return self.env["brevo.service"]._import_attributes()
