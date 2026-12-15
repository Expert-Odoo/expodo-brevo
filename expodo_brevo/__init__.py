from . import models
from . import wizards


def post_init_hook(env):
    icp = env["ir.config_parameter"].sudo()
    icp.set_param("expodo_brevo.split_name", "True")
    icp.set_param("expodo_brevo.import_unsubscribes", "True")
    icp.set_param("expodo_brevo.auto_sync", "True")
