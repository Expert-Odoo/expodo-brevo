{
    "name": "Brevo Connector",
    "summary": "Free Brevo (Sendinblue) connector: sync your Odoo contacts and lists with Brevo, and get unsubscribes back in Odoo",
    "description": """
Brevo Connector
===============
Connect Odoo to Brevo (formerly Sendinblue) with your API key.

* Import your Brevo lists, or create Brevo lists from Odoo
* Send Odoo contacts to Brevo, alone or in bulk, with their lists
* Map Odoo fields to Brevo attributes
* Automatic synchronization of modified contacts
* Brevo unsubscribes and Odoo blacklist kept in sync
* New Brevo subscribers created as Odoo contacts
* Synchronization log

Campaigns, statistics and real time events are available in the
Brevo Marketing add-on.
""",
    "version": "19.0.1.0.0",
    "category": "Marketing",
    "license": "LGPL-3",
    "author": "Expodo",
    "website": "https://expodo.fr",
    "support": "support@expodo.fr",
    "depends": ["contacts", "mail"],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
        "views/brevo_list_views.xml",
        "views/brevo_attribute_views.xml",
        "views/brevo_sync_log_views.xml",
        "views/res_partner_views.xml",
        "views/res_config_settings_views.xml",
        "wizards/brevo_list_wizard_views.xml",
        "views/menus.xml",
    ],
    "images": ["static/description/banner.png", "static/description/icon.png"],
    "post_init_hook": "post_init_hook",
    "application": True,
    "installable": True,
    "auto_install": False,
}
