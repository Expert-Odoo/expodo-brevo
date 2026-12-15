"""Small client for the Brevo REST API (v3)."""
import logging
import time

import requests

from odoo import models

_logger = logging.getLogger(__name__)

BREVO_API_URL = "https://api.brevo.com/v3"


class BrevoError(Exception):
    def __init__(self, message, status=None, code=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


class BrevoClient:
    """Thin wrapper around requests, one instance per API key."""

    def __init__(self, api_key, timeout=30):
        self.api_key = (api_key or "").strip()
        self.timeout = timeout

    # ------------------------------------------------------------------
    # Low level
    # ------------------------------------------------------------------
    def call(self, method, path, params=None, payload=None):
        headers = {
            "api-key": self.api_key,
            "accept": "application/json",
            "content-type": "application/json",
        }
        for attempt in range(4):
            try:
                resp = requests.request(
                    method, BREVO_API_URL + path, headers=headers,
                    params=params, json=payload, timeout=self.timeout,
                )
            except requests.RequestException as e:
                raise BrevoError(str(e)) from e
            if resp.status_code == 429 and attempt < 3:
                wait = resp.headers.get("x-sib-ratelimit-reset") or 2
                try:
                    wait = min(float(wait), 30)
                except ValueError:
                    wait = 2
                time.sleep(max(wait, 1))
                continue
            break
        if resp.status_code >= 400:
            try:
                data = resp.json()
            except ValueError:
                data = {}
            message = data.get("message") or resp.text or resp.reason
            raise BrevoError(message, resp.status_code, data.get("code"))
        if resp.status_code == 204 or not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError:
            return {}

    def paginate(self, path, key, limit=50, params=None, max_pages=1000):
        """Yield every item of a paginated Brevo collection."""
        offset = 0
        for _page in range(max_pages):
            query = dict(params or {}, limit=limit, offset=offset)
            data = self.call("GET", path, params=query)
            items = data.get(key) or []
            yield from items
            offset += len(items)
            count = data.get("count")
            if not items or len(items) < limit or (count is not None and offset >= count):
                break

    # ------------------------------------------------------------------
    # Account
    # ------------------------------------------------------------------
    def get_account(self):
        return self.call("GET", "/account")

    # ------------------------------------------------------------------
    # Lists and folders
    # ------------------------------------------------------------------
    def get_lists(self):
        return list(self.paginate("/contacts/lists", "lists", limit=50))

    def get_folders(self):
        return list(self.paginate("/contacts/folders", "folders", limit=50))

    def create_folder(self, name):
        return self.call("POST", "/contacts/folders", payload={"name": name})

    def create_list(self, name, folder_id):
        return self.call("POST", "/contacts/lists", payload={"name": name, "folderId": folder_id})

    def get_list(self, list_id):
        return self.call("GET", "/contacts/lists/%s" % int(list_id))

    def update_list(self, list_id, name):
        return self.call("PUT", f"/contacts/lists/{list_id}", payload={"name": name})

    def get_list_contacts(self, list_id, modified_since=None):
        params = {"modifiedSince": modified_since} if modified_since else None
        return self.paginate(f"/contacts/lists/{list_id}/contacts", "contacts", limit=500, params=params)

    def remove_from_list(self, list_id, emails):
        return self.call("POST", f"/contacts/lists/{list_id}/contacts/remove", payload={"emails": list(emails)})

    # ------------------------------------------------------------------
    # Attributes and contacts
    # ------------------------------------------------------------------
    def get_attributes(self):
        return self.call("GET", "/contacts/attributes").get("attributes") or []

    def upsert_contact(self, email, attributes=None, list_ids=None, blacklisted=None):
        payload = {"email": email, "updateEnabled": True, "attributes": attributes or {}}
        if list_ids:
            payload["listIds"] = list(list_ids)
        if blacklisted is not None:
            payload["emailBlacklisted"] = bool(blacklisted)
        return self.call("POST", "/contacts", payload=payload)

    def import_contacts(self, contacts, list_ids):
        return self.call("POST", "/contacts/import", payload={
            "jsonBody": contacts,
            "listIds": list(list_ids),
            "updateExistingContacts": True,
            "emptyContactsAttributes": False,
        })

    def get_contact(self, identifier):
        return self.call("GET", f"/contacts/{requests.utils.quote(str(identifier), safe='')}")

    def get_contacts(self, modified_since=None):
        params = {"modifiedSince": modified_since} if modified_since else None
        return self.paginate("/contacts", "contacts", limit=1000, params=params)


class BrevoApiMixin(models.AbstractModel):
    _name = "brevo.api.mixin"
    _description = "Brevo API access"

    def _brevo_api_key(self):
        return self.env["ir.config_parameter"].sudo().get_param("expodo_brevo.api_key") or ""

    def _brevo_client(self, raise_if_missing=True):
        key = self._brevo_api_key()
        if not key:
            if raise_if_missing:
                from odoo.exceptions import UserError
                raise UserError(self.env._("Enter your Brevo API key in Brevo > Configuration > Settings first."))
            return None
        return BrevoClient(key)
