"""ApiClientsStore (QML singleton `ApiClients`): outside applications of the external stream API.

Port of nvr_client/src/features/apiclients/ApiClientsPage.tsx: the client list, one client's form (a draft dict edited
field by field from QML: `setValue("field.gis", true)`), create / save / new key / revoke links / delete, recent
requests and the duplicate-camera-name warning. Needs perm ACCESS_MANAGE (the same as the web route).

A new key (create / rotate) is held only until the key dialog is closed (`clearKey`) and never logged.
"""

from __future__ import annotations

import copy
import json

from PySide6.QtCore import Property, Signal, Slot

from app.core.auth.permissions import Perm
from app.core.context import AppContext
from app.core.store import BaseStore
from app.features.apiclients import format as fmt

NEW = -1  # selected = the "new client" form


class ApiClientsStore(BaseStore):
    listChanged = Signal()
    formChanged = Signal()
    keyChanged = Signal()
    usageChanged = Signal()

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, parent)
        self._clients: list[dict] = []
        self._known = False
        self._selected = 0                # 0 = none, NEW, or a client id
        self._draft: dict = fmt.empty_draft()
        self._initial: dict = fmt.empty_draft()
        self._usage: list[dict] = []
        self._dups: list[dict] = []
        self._key = {"name": "", "key": ""}
        ctx.centralChanged.connect(self._forget)

    def _forget(self) -> None:
        self._clients, self._known, self._selected, self._usage, self._dups = [], False, 0, [], []
        self._draft, self._initial = fmt.empty_draft(), fmt.empty_draft()
        self.clearKey()
        self.listChanged.emit()
        self.formChanged.emit()
        self.usageChanged.emit()

    def _client(self) -> dict:
        return next((c for c in self._clients if c["id"] == self._selected), {})

    # ------------------------------------------------------------------ load
    @Slot()
    def refresh(self) -> None:
        if not self.allowed(Perm.ACCESS_MANAGE):
            return

        def ok(clients: list) -> None:
            self._clients, self._known = list(clients or []), True
            self.listChanged.emit()
            client = self._client()
            if self._selected > 0 and not client:
                self.select(0)  # deleted elsewhere
            elif client and fmt.to_draft(client) != self._initial and not self.dirty:
                self._load_form(client)  # changed elsewhere and nothing typed here

        self.fetch("api-clients", self.api.api_clients, ok)
        self.fetch("camera-dups", self.api.camera_name_duplicates, self._set_dups, track_error=False)

    def _set_dups(self, rows: list) -> None:
        self._dups = [{"name": d.get("name") or "", "ids": ", ".join(f"#{i}" for i in d.get("camera_ids") or [])}
                      for d in rows or []]
        self.listChanged.emit()

    def _load_form(self, client: dict | None) -> None:
        self._initial = fmt.to_draft(client) if client else fmt.empty_draft()
        self._draft = copy.deepcopy(self._initial)
        self.formChanged.emit()

    @Slot(int)
    def select(self, client_id: int) -> None:
        self._selected = client_id
        self._load_form(self._client() if client_id > 0 else None)
        self._usage = []
        self.usageChanged.emit()
        if client_id > 0:
            self.fetch(f"usage-{client_id}", lambda: self.api.api_client_usage(client_id), self._set_usage,
                       track_error=False)

    def _set_usage(self, rows: list) -> None:
        self._usage = [fmt.usage_row(u) for u in rows or []]
        self.usageChanged.emit()

    # ------------------------------------------------------------------ the form
    @Slot(str, "QVariant")
    def setValue(self, path: str, value) -> None:
        """One field of the draft; `path` = "name" or "field.gis" / "events.types"."""
        target = self._draft
        *parents, last = path.split(".")
        for p in parents:
            target = target[p]
        if last not in target or target[last] == value:
            return
        target[last] = value
        self.formChanged.emit()

    def _toggle(self, name: str, key: str, on: bool) -> None:
        items = [x for x in self._draft[name] if x != key]
        if on:
            items.append(key)
        if items != self._draft[name]:
            self._draft[name] = items
            self.formChanged.emit()

    @Slot(str, bool)
    def setProtocol(self, key: str, on: bool) -> None:
        self._toggle("protocols", key, on)

    @Slot(str, bool)
    def setCapability(self, key: str, on: bool) -> None:
        self._toggle("capabilities", key, on)

    @Slot(str, int, str)
    def addScope(self, kind: str, ref_id: int, label: str) -> None:
        if ref_id <= 0 or any(s["kind"] == kind and s["ref_id"] == ref_id for s in self._draft["scopes"]):
            return
        self._draft["scopes"].append({"kind": kind, "ref_id": ref_id, "label": label})
        self.formChanged.emit()

    @Slot(str, int)
    def removeScope(self, kind: str, ref_id: int) -> None:
        self._draft["scopes"] = [s for s in self._draft["scopes"] if not (s["kind"] == kind and s["ref_id"] == ref_id)]
        self.formChanged.emit()

    @Slot()
    def reset(self) -> None:
        self._draft = copy.deepcopy(self._initial)
        self.formChanged.emit()

    # ------------------------------------------------------------------ actions
    @Slot()
    def save(self) -> None:
        if not fmt.valid(self._draft):
            self.ctx.toasts.error("Give it a name and at least one protocol")
            return
        try:
            body = fmt.to_body(self._draft)
        except ValueError:
            self.ctx.toasts.error("Key expires: write the date as yyyy-MM-dd, or leave it empty")
            return
        if self._selected > 0:
            cid = self._selected

            def updated(client: dict) -> None:
                self._replace(client)
                self._load_form(client)

            self.act(lambda: self.api.api_client_update(cid, body), success="API client saved", after=updated)
        else:
            def created(r: dict) -> None:
                client = (r or {}).get("client") or {}
                self._clients.append(client)
                self.listChanged.emit()
                self.select(client.get("id") or 0)
                self._show_key(client.get("name") or "", (r or {}).get("api_key") or "")

            self.act(lambda: self.api.api_client_create(body), success="API client created", after=created)

    def _replace(self, client: dict) -> None:
        self._clients = [client if c["id"] == client.get("id") else c for c in self._clients]
        self.listChanged.emit()

    @Slot()
    def rotateKey(self) -> None:
        if self._selected > 0:
            cid, name = self._selected, self._client().get("name") or ""
            self.act(lambda: self.api.api_client_rotate(cid), success="New key made: the old one stopped",
                     after=lambda r: (self._show_key(name, (r or {}).get("api_key") or ""), self.refresh()))

    @Slot()
    def revokeLinks(self) -> None:
        if self._selected > 0:
            cid = self._selected
            self.act(lambda: self.api.api_client_revoke_links(cid), success="Issued links revoked",
                     after=lambda _r: self.refresh())

    @Slot()
    def remove(self) -> None:
        if self._selected > 0:
            cid = self._selected

            def gone(_r=None) -> None:
                self._clients = [c for c in self._clients if c["id"] != cid]
                self.listChanged.emit()
                self.select(0)

            self.act(lambda: self.api.api_client_delete(cid), success="API client deleted", after=gone)

    def _show_key(self, name: str, key: str) -> None:
        self._key = {"name": name, "key": key}
        self.keyChanged.emit()

    @Slot()
    def clearKey(self) -> None:
        """The key dialog was closed: forget the key."""
        if self._key["key"]:
            self._key = {"name": "", "key": ""}
            self.keyChanged.emit()

    # ------------------------------------------------------------------ QML
    def _dirty(self) -> bool:
        return json.dumps(self._draft, sort_keys=True) != json.dumps(self._initial, sort_keys=True)

    dirty = property(_dirty)
    known = Property(bool, lambda self: self._known, notify=listChanged)
    clients = Property("QVariantList", lambda self: [fmt.client_row(c) for c in self._clients], notify=listChanged)
    duplicates = Property("QVariantList", lambda self: self._dups, notify=listChanged)
    selectedId = Property(int, lambda self: self._selected, notify=formChanged)
    isNew = Property(bool, lambda self: self._selected == NEW, notify=formChanged)
    draft = Property("QVariantMap", lambda self: copy.deepcopy(self._draft), notify=formChanged)
    scopeRows = Property("QVariantList", lambda self: [fmt.scope_row(s) for s in self._draft["scopes"]],
                         notify=formChanged)
    isDirty = Property(bool, _dirty, notify=formChanged)
    canSave = Property(bool, lambda self: fmt.valid(self._draft) and (self._selected == NEW or self._dirty()),
                       notify=formChanged)
    title = Property(str, lambda self: self._client().get("name") or "Outside application", notify=formChanged)
    kicker = Property(str, lambda self: f"API client · key snx_{self._client().get('key_prefix')}_…"
                      if self._selected > 0 else "New API client", notify=formChanged)
    headerText = Property(str, lambda self: fmt.header_text(self._client()) if self._selected > 0 else "",
                          notify=formChanged)
    usage = Property("QVariantList", lambda self: self._usage, notify=usageChanged)
    newKeyName = Property(str, lambda self: self._key["name"], notify=keyChanged)
    newKey = Property(str, lambda self: self._key["key"], notify=keyChanged)
    protocols = Property("QVariantList", lambda self: fmt.PROTOCOLS, constant=True)
    eventGroups = Property("QVariantList", lambda self: fmt.EVENT_GROUPS, constant=True)
