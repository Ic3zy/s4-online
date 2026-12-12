"""Host'ta dialog'larin dogru oyuncuya gitmesi.

UiDialogService.dialog_show orijinal cagrisi DistributorNew.add_event
uzerinden OWNER_SCOPED_EVENTS'i UserPickContext ile yonlendirir; context
yokken (otonomi/telefon dialoglari) herkese broadcast oluyordu. Referanstaki
dialog_overrides gibi hedef oyuncuyu dialog.owner sim'inden cozup context
ile sararak sadece sahibine gonderiyoruz.
"""

import functools

import distributor.system
from singletons import DEFAULT
from s4online.base import UserPickContext
from s4online.utils import Logger
from ui.ui_dialog_service import UiDialogService

log = Logger(__name__)

_installed = False
_original_dialog_show = None


def _target_client_id(dialog):
    context_id = UserPickContext.client_id
    if context_id is not None and context_id != "MainClient":
        return context_id

    owner = getattr(dialog, "owner", None)
    sim_id = getattr(owner, "id", None)
    if sim_id is None:
        parent = getattr(owner, "parent", None)
        sim_id = getattr(parent, "id", None)
    if sim_id is None:
        return None

    distributor = distributor.system.Distributor.instance()
    if distributor is None:
        return None
    getter = getattr(distributor, "get_clients_from_sim_id", None)
    if getter is not None:
        try:
            clients = getter(sim_id)
            if clients:
                return clients[0].id
        except Exception:
            pass
    try:
        for client in distributor.clients.values():
            active_sim = getattr(client, "active_sim", None)
            if active_sim is not None and getattr(active_sim, "id", None) == sim_id:
                return client.id
    except Exception:
        pass
    return None


def inject_dialog_routing(is_client):
    global _installed, _original_dialog_show
    if _installed or is_client:
        return
    _original_dialog_show = UiDialogService.dialog_show
    original = _original_dialog_show

    @functools.wraps(original)
    def dialog_show(self, dialog, phone_ring_type, auto_response=DEFAULT,
                    caller_id=None, immediate=False, **kwargs):
        target_id = _target_client_id(dialog)
        if target_id is not None:
            with UserPickContext.activate(target_id, "dialog_show"):
                return original(
                    self, dialog, phone_ring_type,
                    auto_response=auto_response, caller_id=caller_id,
                    immediate=immediate, **kwargs)
        return original(
            self, dialog, phone_ring_type,
            auto_response=auto_response, caller_id=caller_id,
            immediate=immediate, **kwargs)

    UiDialogService.dialog_show = dialog_show
    _installed = True
    log.info("[DIALOG] dialog_show routing kuruldu")


def uninject_dialog_routing():
    global _installed, _original_dialog_show
    if not _installed:
        return
    UiDialogService.dialog_show = _original_dialog_show
    _original_dialog_show = None
    _installed = False
    log.info("[DIALOG] dialog_show routing kaldirildi")
