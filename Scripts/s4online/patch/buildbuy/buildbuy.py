"""Build/Buy senkronizasyonu.

Referans (sims4multiplayer interaction/buy) mimarisinin bizim ag modeline
uyarlanmis hali: oyun fonksiyonlari (c_api_*) hook'lanir, her cagri JSON-guvneli
bir payload olarak {"type": "buildbuy"} event'i ile karsi tarafa gider,
karsilik gelen taraf ayni oyun API'leriyle uygular. Bizde protobuf yerine
object_sync ile ayni tasima katmani (ev + dispatcher) kullanilir.

Yonler (referanstaki Override tipleri):
- CLIENT hook'lari sadece client'ta; host'ta uygulanir.
- SERVER hook'lari sadece host'ta; client'larda uygulanir.
- ALL hook'lari iki tarafta da; gelen mesaj karsi tarafta uygulanir.
"""

import copy
import functools
import random
import time

import objects.system
import routing
import services
import sims4.math
from s4online.base import Ctx, UserPickContext
from s4online.patch import object_sync as _object_sync
from s4online.patch.object_sync import (
    _make_surface,
    _make_transform,
    _surface_data,
    _transform_data,
)
from s4online.utils import Logger, load_pyd

try:
    import build_buy
except ImportError:
    try:
        import _buildbuy as build_buy
    except ImportError:
        build_buy = None

try:
    import id_generator
except ImportError:
    id_generator = None

try:
    from objects.object_enums import ItemLocation
except Exception:
    ItemLocation = None

try:
    from server.live_drag_tuning import LiveDragLocation
except Exception:
    LiveDragLocation = None

log = Logger(__name__)
try:
    dispatcher = load_pyd("dispatcher", "dispatcher.pyd")
except Exception:
    dispatcher = None

_EVENT = "buildbuy"

_enabled = False
_is_client = False
_network = None
_applying = 0
_session_allowance = False
_pending = {}
_last_live_drag_end = {}
_hooks = []  # (hedef_obje, isim, ham_orijinal)
_exit_callback_registered = False
_pending_flush_registered = False
_recent_create_broadcasts = {}


def _already_broadcast_create(object_id):
    # Ayni obje icin c_api + system.create_object (veya helper + system)
    # hook'lari arka arkaya iki create gonderebiliyor. Client guard'i olsa
    # bile ikinci apply, EA create'i manager'a kaydetmediyse ikinci Python
    # objesi yaratmaya kalkar. Son 5 saniyede gonderilen ID'yi tekrar gonderme.
    now = time.time()
    for stale_id in [k for k, v in _recent_create_broadcasts.items() if now - v > 5.0]:
        del _recent_create_broadcasts[stale_id]
    if object_id in _recent_create_broadcasts:
        return True
    _recent_create_broadcasts[object_id] = now
    return False


def _result_owner_id(result):
    # Obje yaratildiktan sonra envantere girdiyse sahibi sim/obje ID'si.
    # Client tarafi storage insert'i bununla yapar.
    try:
        inventory = result.get_inventory()
        if inventory is not None:
            return _int_id(getattr(inventory, "owner", None))
    except Exception:
        pass
    return 0


def _result_loc_type(result, fallback):
    try:
        return int(result.item_location)
    except Exception:
        return _prim(fallback) if fallback is not None else -1


class BuyState(object):
    is_in_buy_build = False


# ---------------------------------------------------------------- yardimcilar


def _gen_object_id():
    if id_generator is not None:
        try:
            return int(id_generator.generate_object_id())
        except Exception:
            pass
    return (int(time.time() * 1000) << 20) | random.getrandbits(20)


def _prim(value):
    """JSON ile gonderilebilir ilkel degere cevir."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_prim(v) for v in value]
    if isinstance(value, dict):
        return dict((str(k), _prim(v)) for k, v in value.items())
    return None


def _int_id(value, default=0):
    if value is None:
        return default
    raw = getattr(value, "id", value)
    try:
        return int(raw)
    except Exception:
        return default


def _param(args, kwargs, index, name, default=None):
    if name in kwargs:
        return kwargs[name]
    if index is not None and len(args) > index:
        return args[index]
    return default


def _with_param(args, kwargs, index, name, value):
    args = list(args)
    kwargs = dict(kwargs)
    if index is not None and len(args) > index:
        args[index] = value
    else:
        kwargs[name] = value
    return tuple(args), kwargs


def _find_object(object_id, zone_id=None):
    object_id = int(object_id or 0)
    if not object_id:
        return None
    if zone_id:
        try:
            zone = services.get_zone(int(zone_id))
            obj = zone.find_object(object_id) if zone is not None else None
            if obj is not None:
                return obj
        except Exception:
            pass
    try:
        obj = services.object_manager().get(object_id)
        if obj is not None:
            return obj
    except Exception:
        pass
    # Envanterdeki objeler object_manager'da olmaz; alma (inventory -> dunya)
    # location_ex/set_parent mesajlari bu yedekle bulunur.
    try:
        inventory_manager = services.inventory_manager()
        if inventory_manager is not None:
            obj = inventory_manager.get(object_id)
            if obj is not None:
                return obj
    except Exception:
        pass
    try:
        zone = services.current_zone()
        zone_inventory = getattr(zone, "inventory_manager", None) if zone is not None else None
        if zone_inventory is not None:
            obj = zone_inventory.get(object_id)
            if obj is not None:
                return obj
    except Exception:
        pass
    try:
        zone = services.current_zone()
        if zone is not None:
            obj = zone.find_object(object_id)
            if obj is not None:
                return obj
    except Exception:
        pass
    try:
        return objects.system.find_object(object_id)
    except Exception:
        return None


_inventory_loc_types_cache = None


def _inventory_loc_types():
    global _inventory_loc_types_cache
    if _inventory_loc_types_cache is None:
        cache = set()
        if ItemLocation is not None:
            for loc_name in ("SIM_INVENTORY", "OBJECT_INVENTORY", "HOUSEHOLD_INVENTORY"):
                member = getattr(ItemLocation, loc_name, None)
                if member is not None:
                    try:
                        cache.add(int(member))
                    except Exception:
                        pass
        _inventory_loc_types_cache = cache
    return _inventory_loc_types_cache


def _is_loading():
    # Zone spin-up / travel sirasinda gelen/hosttan giden create'ler local
    # load_items ile cakisir (inventory ID collision). game_load flag'i
    # loading screen bitince True, travel baslayinca False olur.
    if not Ctx.get("game_load"):
        return True
    try:
        zone = services.current_zone()
        return zone is None or bool(getattr(zone, "is_zone_loading", False))
    except Exception:
        return True


def _flush_pending():
    for pending_id, pending_data in list(_pending.items()):
        try:
            if _apply_message(pending_data):
                _pending.pop(pending_id, None)
        except Exception:
            pass


def _allow_local():
    try:
        _object_sync.begin_local_mutation()
    except Exception:
        pass


def _disallow_local():
    try:
        _object_sync.end_local_mutation()
    except Exception:
        pass


# ------------------------------------------------------------------ gonderim


def _send(data):
    if not _enabled or _network is None:
        return
    try:
        if _is_client:
            _network.send_message_all_clients(
                {"pattern": {"type": _EVENT}, "data": [data]}
            )
        else:
            for target in tuple(_network.clients.values()):
                target.send_message(
                    {"pattern": {"type": _EVENT}, "data": [copy.deepcopy(data)]}
                )
    except Exception as exc:
        log.error("[BUILDBUY] send failed action={}: {}".format(data.get("action"), exc))


# --------------------------------------------------------------------- hooklar


def _hook(target, name, wrapper):
    raw = target.__dict__.get(name, None) if hasattr(target, "__dict__") else None
    if raw is None:
        raw = getattr(target, name, None)
    if raw is None:
        log.warning("[BUILDBUY] hook hedefi yok: {}.{}".format(target, name))
        return False
    for hooked_target, hooked_name, _raw in _hooks:
        if hooked_target is target and hooked_name == name:
            return True
    _hooks.append((target, name, raw))
    setattr(target, name, wrapper)
    return True


def _unhook_all():
    while _hooks:
        target, name, raw = _hooks.pop()
        try:
            setattr(target, name, raw)
        except Exception as exc:
            log.warning("[BUILDBUY] restore failed {}.{}: {}".format(target, name, exc))


def _install_hooks():
    system = objects.system

    # --- ALL: c_api_create_object -------------------------------------
    if hasattr(system, "c_api_create_object"):
        original_create = system.c_api_create_object

        @functools.wraps(original_create)
        def hook_c_api_create_object(*args, **kwargs):
            if _applying or not _enabled:
                return original_create(*args, **kwargs)
            zone_id = _param(args, kwargs, 0, "zone_id", 0)
            def_id = _param(args, kwargs, 1, "def_id", 0)
            obj_id = _param(args, kwargs, 2, "obj_id", 0) or 0
            obj_state = _param(args, kwargs, 3, "obj_state", 0)
            loc_type = _param(args, kwargs, 4, "loc_type", 0)
            content_source = _param(args, kwargs, 5, "content_source", 0)
            if not obj_id:
                obj_id = _gen_object_id()
                args, kwargs = _with_param(args, kwargs, 2, "obj_id", obj_id)
            if not _is_loading() and not _already_broadcast_create(int(obj_id)):
                _send({
                    "action": "create",
                    "zone_id": int(zone_id or 0),
                    "def_id": _int_id(def_id),
                    "obj_id": int(obj_id),
                    "obj_state": _prim(obj_state) if _prim(obj_state) is not None else 0,
                    "loc_type": _prim(loc_type) if _prim(loc_type) is not None else 0,
                    "content_source": _prim(content_source) if _prim(content_source) is not None else 0,
                })
            _allow_local()
            try:
                return original_create(*args, **kwargs)
            finally:
                _disallow_local()

        _hook(system, "c_api_create_object", hook_c_api_create_object)

    # --- ALL: c_api_destroy_object ------------------------------------
    if hasattr(system, "c_api_destroy_object"):
        original_destroy = system.c_api_destroy_object

        @functools.wraps(original_destroy)
        def hook_c_api_destroy_object(*args, **kwargs):
            if not _applying and _enabled:
                _send({
                    "action": "destroy",
                    "zone_id": int(_param(args, kwargs, 0, "zone_id", 0) or 0),
                    "obj_id": _int_id(_param(args, kwargs, 1, "obj_or_id", 0)),
                })
            _allow_local()
            try:
                return original_destroy(*args, **kwargs)
            finally:
                _disallow_local()

        _hook(system, "c_api_destroy_object", hook_c_api_destroy_object)

    # --- ALL: build_buy.c_api_set_object_location_ex ------------------
    if build_buy is not None and hasattr(build_buy, "c_api_set_object_location_ex"):
        original_location = build_buy.c_api_set_object_location_ex

        @functools.wraps(original_location)
        def hook_c_api_set_object_location_ex(*args, **kwargs):
            if not _applying and _enabled:
                try:
                    parent_type_info = _param(args, kwargs, 5, "parent_type_info", (0, 0)) or (0, 0)
                    _send({
                        "action": "location_ex",
                        "zone_id": int(_param(args, kwargs, 0, "zone_id", 0) or 0),
                        "obj_id": _int_id(_param(args, kwargs, 1, "obj_id", 0)),
                        "surface": _surface_data(_param(args, kwargs, 2, "routing_surface")),
                        "transform": _transform_data(_param(args, kwargs, 3, "transform")),
                        "parent_id": _int_id(_param(args, kwargs, 4, "parent_id", 0)),
                        "parent_type_info": [_prim(parent_type_info[0]), _prim(parent_type_info[1])],
                        "slot_hash": int(_param(args, kwargs, 6, "slot_hash", 0) or 0),
                    })
                except Exception as exc:
                    log.error("[BUILDBUY] location_ex serialize failed: {}".format(exc))
            return original_location(*args, **kwargs)

        _hook(build_buy, "c_api_set_object_location_ex", hook_c_api_set_object_location_ex)

    # --- ALL: build_buy.c_api_set_object_location (non-ex, ayni yol) --
    if build_buy is not None and hasattr(build_buy, "c_api_set_object_location"):
        original_location_plain = build_buy.c_api_set_object_location

        @functools.wraps(original_location_plain)
        def hook_c_api_set_object_location(*args, **kwargs):
            if not _applying and _enabled:
                try:
                    _send({
                        "action": "location_ex",
                        "zone_id": int(_param(args, kwargs, 0, "zone_id", 0) or 0),
                        "obj_id": _int_id(_param(args, kwargs, 1, "obj_id", 0)),
                        "surface": _surface_data(_param(args, kwargs, 2, "routing_surface")),
                        "transform": _transform_data(_param(args, kwargs, 3, "transform")),
                        "parent_id": 0,
                        "parent_type_info": [0, 0],
                        "slot_hash": 0,
                    })
                except Exception as exc:
                    log.error("[BUILDBUY] location serialize failed: {}".format(exc))
            return original_location_plain(*args, **kwargs)

        _hook(build_buy, "c_api_set_object_location", hook_c_api_set_object_location)

    # --- CLIENT: server_commands.live_drag_commands.c_api_live_drag_end
    # Envanterden dunyaya surukleme live_drag.end komutundan GECMEZ; native
    # taraf bu c_api ile bitirir (objects.system'da DEGIL). Referans gibi:
    # client orijinali CALISTIRMAZ, sadece host'a location'li end gonderir;
    # lokal bitis host'un LiveDragEnd op'uyla olur. Lokal orijinal calisirsa
    # obje client'ta bulunamaz/takilir ve drag bitmez.
    if _is_client:
        live_drag_module = None
        try:
            from server_commands import live_drag_commands as _ldc
            if hasattr(_ldc, "c_api_live_drag_end"):
                live_drag_module = _ldc
        except Exception as exc:
            log.warning("[BUILDBUY] live_drag_commands import edilemedi: {}".format(exc))
        if live_drag_module is None and hasattr(system, "c_api_live_drag_end"):
            live_drag_module = system
        if live_drag_module is not None:
            original_capi_live_drag_end = live_drag_module.c_api_live_drag_end

            @functools.wraps(original_capi_live_drag_end)
            def hook_c_api_live_drag_end(*args, **kwargs):
                if _applying or not _enabled or _network is None:
                    return original_capi_live_drag_end(*args, **kwargs)
                try:
                    joint = _param(args, kwargs, 5, "joint_name_or_hash", None)
                    if joint is not None and not isinstance(joint, (str, int, float, bool)):
                        joint = None
                    hook_obj_id = _int_id(_param(args, kwargs, 1, "obj_id", 0))
                    _send({
                        "action": "live_drag_end_capi",
                        "in_buildbuy": bool(BuyState.is_in_buy_build),
                        "zone_id": int(_param(args, kwargs, 0, "zone_id", 0) or 0),
                        "obj_id": _int_id(_param(args, kwargs, 1, "obj_id", 0)),
                        "surface": _surface_data(_param(args, kwargs, 2, "routing_surface")),
                        "transform": _transform_data(_param(args, kwargs, 3, "transform")),
                        "parent_id": _int_id(_param(args, kwargs, 4, "parent_id", 0)),
                        "joint_name_or_hash": joint,
                        "slot_hash": int(_param(args, kwargs, 6, "slot_hash", 0) or 0),
                    })
                except Exception:
                    log.exception("[BUILDBUY] c_api_live_drag_end serialize/gonderim patladi")
                    _allow_local()
                    try:
                        return original_capi_live_drag_end(*args, **kwargs)
                    finally:
                        _disallow_local()
                # Referans gibi: lokal orijinal CALISTIRILMAZ. Placement ve
                # drag bitisi host'un LiveDragEnd op'uyla olur.
                return None

            _hook(live_drag_module, "c_api_live_drag_end", hook_c_api_live_drag_end)

        # --- CLIENT: Client.start_live_drag / end_live_drag metodlari -
        # Bazi envanter drag'leri komut/c_api yolunu bypass edip dogrudan
        # bu metodlara gidiyor; host'a forward et + lokal orijinali calistir.
        try:
            from server.client import Client as _GameClient
        except Exception:
            _GameClient = None
        if _GameClient is not None and "start_live_drag" in _GameClient.__dict__:
            _orig_start_ld = _GameClient.__dict__["start_live_drag"]

            @functools.wraps(_orig_start_ld)
            def hook_start_live_drag(self, live_drag_object, start_system,
                                     is_stack=False, should_send_start_message=True,
                                     *args, **kwargs):
                _obj_id = _int_id(getattr(live_drag_object, "id", live_drag_object))
                result = _orig_start_ld(
                    self, live_drag_object, start_system, is_stack,
                    should_send_start_message, *args, **kwargs)
                if not _applying and _enabled:
                    try:
                        _send({
                            "action": "live_drag_start_capi",
                            "obj_id": _obj_id,
                            "start_system": int(start_system),
                            "is_stack": bool(is_stack),
                        })
                    except Exception:
                        log.exception("[BUILDBUY] start_live_drag forward patladi")
                return result

            _hook(_GameClient, "start_live_drag", hook_start_live_drag)

        if _GameClient is not None and "end_live_drag" in _GameClient.__dict__:
            _orig_end_ld = _GameClient.__dict__["end_live_drag"]

            @functools.wraps(_orig_end_ld)
            def hook_end_live_drag(self, source_object, target_object=None,
                                   end_system=None, location=None, *args, **kwargs):
                _obj_id = _int_id(getattr(source_object, "id", source_object))
                _target_id = _int_id(getattr(target_object, "id", 0)) if target_object else 0
                if not _applying and _enabled:
                    try:
                        _loc = None
                        if location is not None:
                            _loc_parent = getattr(location, "parent", None)
                            _loc = {
                                "transform": _transform_data(location.transform),
                                "surface": _surface_data(location.routing_surface),
                                "parent_id": _int_id(getattr(_loc_parent, "id", 0)) if _loc_parent else _target_id,
                                "joint_name_or_hash": getattr(location, "joint_name_or_hash", None),
                                "slot_hash": int(getattr(location, "slot_hash", 0) or 0),
                            }
                            if _loc["joint_name_or_hash"] is not None and not isinstance(
                                    _loc["joint_name_or_hash"], (str, int, float, bool)):
                                _loc["joint_name_or_hash"] = None
                        _send({
                            "action": "live_drag_end_method",
                            "obj_id": _obj_id,
                            "target_id": _target_id,
                            "end_system": int(end_system) if end_system is not None else 1,
                            "location": _loc,
                        })
                    except Exception:
                        log.exception("[BUILDBUY] end_live_drag forward patladi")
                result = _orig_end_ld(
                    self, source_object, target_object, end_system, location,
                    *args, **kwargs)
                return result

            _hook(_GameClient, "end_live_drag", hook_end_live_drag)

    # --- CLIENT: areaserver.c_api_notify_business_rules_state_change --
    if _is_client:
        try:
            import areaserver as _areaserver

            if hasattr(_areaserver, "c_api_notify_business_rules_state_change"):
                _orig_rules = _areaserver.c_api_notify_business_rules_state_change

                @functools.wraps(_orig_rules)
                def hook_rules_change(zone_id, rule_list, *args, **kwargs):
                    if not _applying and _enabled:
                        _send({
                            "action": "business_rules_change",
                            "zone_id": int(zone_id or 0),
                            "rule_list": _prim(rule_list),
                        })
                    return _orig_rules(zone_id, rule_list, *args, **kwargs)

                _hook(_areaserver, "c_api_notify_business_rules_state_change",
                      hook_rules_change)
        except Exception as exc:
            log.warning("[BUILDBUY] business rules hook atlandi: {}".format(exc))

    if not _is_client:
        _install_server_hooks(system)
    else:
        _install_client_hooks(system)


def _install_server_hooks(system):
    # --- SERVER: system.create_object ---------------------------------
    original_create_object = system.create_object

    @functools.wraps(original_create_object)
    def hook_create_object(definition_or_id, obj_id=0, init=None, post_add=None,
                           loc_type=None, disable_object_commodity_callbacks=False,
                           content_source=0, **kwargs):
        if _applying or not _enabled:
            return original_create_object(
                definition_or_id, obj_id=obj_id, init=init, post_add=post_add,
                loc_type=loc_type,
                disable_object_commodity_callbacks=disable_object_commodity_callbacks,
                content_source=content_source, **kwargs)
        # Spin-up/load sirasindaki create'ler broadcast EDILMEZ: client bunlari
        # kendi save'inden zaten yukler; broadcast edilen obje client'ta
        # load_items ile ID collision'a girer. Sim/prop create'leri de oyle.
        broadcast = not _is_loading()
        if not obj_id:
            obj_id = _gen_object_id()
        result = original_create_object(
            definition_or_id, obj_id=obj_id, init=init, post_add=post_add,
            loc_type=loc_type,
            disable_object_commodity_callbacks=disable_object_commodity_callbacks,
            content_source=content_source, **kwargs)
        if (broadcast and result is not None
                and not getattr(result, "is_sim", False)
                and not getattr(result, "is_prop", False)
                and not _already_broadcast_create(int(obj_id))):
            _send({
                "action": "create",
                "zone_id": int(services.current_zone_id() or 0),
                "def_id": _int_id(definition_or_id),
                "obj_id": int(obj_id),
                "obj_state": _prim(kwargs) or {},
                # post_add (loot _place_object vb.) calistiktan sonraki final yer:
                # envantere girdiyse loc_type inventory olur, client dogru manager'a yaratir.
                "loc_type": _result_loc_type(result, loc_type),
                "owner_id": _result_owner_id(result),
                "content_source": _prim(content_source) if _prim(content_source) is not None else 0,
                "create_kwargs": _prim(kwargs) or {},
                "disable_object_commodity_callbacks": bool(disable_object_commodity_callbacks),
            })
        if result is not None and hasattr(result, "try_post_bb_fixup"):
            try:
                result.try_post_bb_fixup(active_household_id=services.active_household_id())
            except Exception:
                pass
        return result

    _hook(system, "create_object", hook_create_object)

    # --- SERVER: CreateObjectHelper.create_object ---------------------
    try:
        from objects.helpers.create_object_helper import CreateObjectHelper

        original_helper_create = CreateObjectHelper.create_object

        @functools.wraps(original_helper_create)
        def hook_helper_create(self, *args, **kwargs):
            result = original_helper_create(self, *args, **kwargs)
            if (not _applying and _enabled and result is not None
                    and not _is_loading()
                    and not getattr(result, "is_sim", False)
                    and not getattr(result, "is_prop", False)
                    and not _already_broadcast_create(_int_id(getattr(result, "id", 0)))):
                try:
                    _send({
                        "action": "create_helper",
                        "zone_id": int(services.current_zone_id() or 0),
                        "def_id": _int_id(getattr(self, "def_id", 0)),
                        "obj_id": _int_id(getattr(result, "id", 0)),
                        "create_kwargs": _prim(getattr(self, "create_kwargs", {})) or {},
                        "loc_type": _int_id(getattr(result, "item_location", 0)),
                        "owner_id": _result_owner_id(result),
                        "content_source": _int_id(getattr(result, "content_source", 0)),
                    })
                except Exception as exc:
                    log.error("[BUILDBUY] helper create send failed: {}".format(exc))
            return result

        _hook(CreateObjectHelper, "create_object", hook_helper_create)
    except Exception as exc:
        log.warning("[BUILDBUY] CreateObjectHelper hook atlandi: {}".format(exc))

    _install_floor_feature_hooks()


def _install_floor_feature_hooks():
    # --- SERVER: toz / yanik zemin goruntusu --------------------------
    try:
        from world.lot_level_loot import SetDustOverlayOp

        original_dust = SetDustOverlayOp._apply_to_subject_and_target

        @functools.wraps(original_dust)
        def hook_dust(self, subject=None, target=None, resolver=None, *args, **kwargs):
            result = original_dust(self, subject, target, resolver, *args, **kwargs)
            if not _applying and _enabled:
                try:
                    lot = services.active_lot()
                    center = lot.center
                    _send({
                        "action": "floor_feature",
                        "feature_type": "DUST",
                        "point": [float(center.x), float(center.y), float(center.z)],
                        "level_index": int(getattr(subject, "level_index", 0) or 0),
                        "value": float(getattr(self, "dirtiness", 0.0) or 0.0),
                    })
                except Exception as exc:
                    log.error("[BUILDBUY] dust send failed: {}".format(exc))
            return result

        _hook(SetDustOverlayOp, "_apply_to_subject_and_target", hook_dust)
    except Exception as exc:
        log.warning("[BUILDBUY] dust hook atlandi: {}".format(exc))

    try:
        from services.fire_service import FireService

        original_scorch = FireService._set_scorch_amount
        is_classmethod = isinstance(FireService.__dict__.get("_set_scorch_amount"), classmethod)

        def hook_scorch(cls, position=None, surface_id=None, amount=None, *args, **kwargs):
            if position is None and args:
                position = args[0]
            if surface_id is None and len(args) > 1:
                surface_id = args[1]
            if amount is None:
                amount = kwargs.get("amount", args[-1] if args else 0)
            result = original_scorch(cls, position, surface_id, amount, *args, **kwargs) \
                if not is_classmethod else original_scorch(position, surface_id, amount, *args, **kwargs)
            if not _applying and _enabled:
                try:
                    level = getattr(surface_id, "secondary_id", None)
                    if level is None:
                        level = int(surface_id)
                    _send({
                        "action": "floor_feature",
                        "feature_type": "BURNT",
                        "point": [float(position.x), float(position.y), float(position.z)],
                        "level_index": int(level or 0),
                        "value": float(amount or 0.0),
                    })
                except Exception as exc:
                    log.error("[BUILDBUY] scorch send failed: {}".format(exc))
            return result

        wrapper = classmethod(hook_scorch) if is_classmethod else hook_scorch
        _hook(FireService, "_set_scorch_amount", wrapper)
    except Exception as exc:
        log.warning("[BUILDBUY] scorch hook atlandi: {}".format(exc))


def _install_client_hooks(system):
    # Client lokal create'leri burada bloklanmaz: game_load sonrasi BB ve
    # diger sistemler lokal create'e muhtac. Bloklama apply noktalarinda:
    # _apply_create/_apply_message, game_load degilse pending'e alir
    # (direkt yok saymaz, load bitince guard ile uygular/eler), game_load
    # ise gecirir. Boylece spin-up sirasindaki cift yaratma olusmaz.

    # --- CLIENT: build_buy.c_api_modify_household_funds ---------------
    # Referans: lokalde uygulanmaz, sadece host uygulanir (call_original_manually).
    if build_buy is not None and hasattr(build_buy, "c_api_modify_household_funds"):
        original_funds = build_buy.c_api_modify_household_funds

        @functools.wraps(original_funds)
        def hook_modify_funds(*args, **kwargs):
            if _applying or not _enabled or _network is None:
                return original_funds(*args, **kwargs)
            _send({
                "action": "modify_funds",
                "amount": _prim(_param(args, kwargs, 0, "amount", 0)),
                "household_id": _int_id(_param(args, kwargs, 1, "household_id", 0)),
                "reason": _prim(_param(args, kwargs, 2, "reason", "")),
                "zone_id": int(_param(args, kwargs, 3, "zone_id", 0) or 0),
            })
            return True

        _hook(build_buy, "c_api_modify_household_funds", hook_modify_funds)

    # --- CLIENT: objects.system.c_api_clear_parent_object -------------
    if hasattr(system, "c_api_clear_parent_object"):
        original_clear_parent = system.c_api_clear_parent_object

        @functools.wraps(original_clear_parent)
        def hook_clear_parent(*args, **kwargs):
            if not _applying and _enabled:
                try:
                    _send({
                        "action": "clear_parent",
                        "obj_id": _int_id(_param(args, kwargs, 0, "obj_id", 0)),
                        "transform": _transform_data(_param(args, kwargs, 1, "transform")),
                        "zone_id": int(_param(args, kwargs, 2, "zone_id", 0) or 0),
                        "surface": _surface_data(_param(args, kwargs, 3, "surface")),
                    })
                except Exception as exc:
                    log.error("[BUILDBUY] clear_parent serialize failed: {}".format(exc))
            return original_clear_parent(*args, **kwargs)

        _hook(system, "c_api_clear_parent_object", hook_clear_parent)

    # --- CLIENT: objects.system.c_api_set_buildbuy_use_flags ----------
    if hasattr(system, "c_api_set_buildbuy_use_flags"):
        original_flags = system.c_api_set_buildbuy_use_flags

        @functools.wraps(original_flags)
        def hook_set_flags(*args, **kwargs):
            if not _applying and _enabled:
                _send({
                    "action": "set_flags",
                    "zone_id": int(_param(args, kwargs, 0, "zone_id", 0) or 0),
                    "obj_id": _int_id(_param(args, kwargs, 1, "object_id", 0)),
                    "build_buy_use_flags": int(_param(args, kwargs, 2, "build_buy_use_flags", 0) or 0),
                })
            return original_flags(*args, **kwargs)

        _hook(system, "c_api_set_buildbuy_use_flags", hook_set_flags)

    # --- CLIENT: objects.system.c_api_reset_object --------------------
    if hasattr(system, "c_api_reset_object"):
        original_reset = system.c_api_reset_object

        @functools.wraps(original_reset)
        def hook_reset_object(*args, **kwargs):
            if not _applying and _enabled:
                _send({
                    "action": "reset_object",
                    "zone_id": int(_param(args, kwargs, 0, "zone_id", 0) or 0),
                    "obj_id": _int_id(_param(args, kwargs, 1, "obj_or_id", 0)),
                })
            return original_reset(*args, **kwargs)

        _hook(system, "c_api_reset_object", hook_reset_object)

    # --- CLIENT: objects.system.c_api_set_parent_object ---------------
    if hasattr(system, "c_api_set_parent_object"):
        original_set_parent = system.c_api_set_parent_object

        @functools.wraps(original_set_parent)
        def hook_set_parent(*args, **kwargs):
            if not _applying and _enabled:
                try:
                    joint = _param(args, kwargs, 3, "joint_name", None)
                    if joint is not None and not isinstance(joint, (str, int, float, bool)):
                        joint = None
                    _send({
                        "action": "set_parent",
                        "obj_id": _int_id(_param(args, kwargs, 0, "obj_id", 0)),
                        "parent_id": _int_id(_param(args, kwargs, 1, "parent_id", 0)),
                        "transform": _transform_data(_param(args, kwargs, 2, "transform")),
                        "joint_name": joint,
                        "slot_hash": int(_param(args, kwargs, 4, "slot_hash", 0) or 0),
                        "zone_id": int(_param(args, kwargs, 5, "zone_id", 0) or 0),
                    })
                except Exception as exc:
                    log.error("[BUILDBUY] set_parent serialize failed: {}".format(exc))
            return original_set_parent(*args, **kwargs)

        _hook(system, "c_api_set_parent_object", hook_set_parent)

    # --- CLIENT: ClientObjectMixin.set_definition / _resend_client_scale
    try:
        from objects.client_object_mixin import ClientObjectMixin

        original_set_definition = ClientObjectMixin.set_definition

        @functools.wraps(original_set_definition)
        def hook_set_definition(self, *args, **kwargs):
            if not _applying and _enabled:
                definition_id = _param(args, kwargs, 0, "definition_id", 0)
                _send({
                    "action": "set_definition",
                    "obj_id": _int_id(getattr(self, "id", 0)),
                    "definition_id": _int_id(definition_id),
                })
            return original_set_definition(self, *args, **kwargs)

        _hook(ClientObjectMixin, "set_definition", hook_set_definition)

        if "_resend_client_scale" in ClientObjectMixin.__dict__:
            original_resend_scale = ClientObjectMixin.__dict__["_resend_client_scale"]

            @functools.wraps(original_resend_scale)
            def hook_resend_scale(self, *args, **kwargs):
                if _applying or not _enabled or _network is None:
                    return original_resend_scale(self, *args, **kwargs)
                # Referans: lokal resend yapilmaz, olcek host'a gonderilir.
                _send({
                    "action": "set_scale",
                    "obj_id": _int_id(getattr(self, "id", 0)),
                    "scale": float(getattr(self, "scale", 1.0) or 1.0),
                })
                return None

            _hook(ClientObjectMixin, "_resend_client_scale", hook_resend_scale)
    except Exception as exc:
        log.warning("[BUILDBUY] ClientObjectMixin hook'lari atlandi: {}".format(exc))

    # --- CLIENT: oturum baslangici / bitisi ---------------------------
    if build_buy is not None and hasattr(build_buy, "c_api_buildbuy_session_begin"):
        original_begin = build_buy.c_api_buildbuy_session_begin

        @functools.wraps(original_begin)
        def hook_session_begin(*args, **kwargs):
            global _session_allowance
            result = original_begin(*args, **kwargs)
            BuyState.is_in_buy_build = True
            if not _session_allowance:
                _session_allowance = True
                _allow_local()
            return result

        _hook(build_buy, "c_api_buildbuy_session_begin", hook_session_begin)

    if build_buy is not None and hasattr(build_buy, "c_api_buildbuy_session_end"):
        original_end = build_buy.c_api_buildbuy_session_end

        @functools.wraps(original_end)
        def hook_session_end(*args, **kwargs):
            global _session_allowance
            result = original_end(*args, **kwargs)
            BuyState.is_in_buy_build = False
            if _session_allowance:
                _session_allowance = False
                _disallow_local()
            return result

        _hook(build_buy, "c_api_buildbuy_session_end", hook_session_end)


def _on_build_buy_exit():
    _send({"action": "buildbuy_exit"})


# ------------------------------------------------------------------- uygulama


def _apply_create(data):
    object_id = _int_id(data.get("obj_id"))
    if not object_id:
        return True
    if _is_loading():
        # Local load_items henuz calismadi; simdi yaratirsak ayni ID ile
        # ikinci yaratma denemesinde inventory ID collision olur.
        # game_load sonrasi _flush_pending tekrar dener.
        _pending[object_id] = data
        return False
    if _find_object(object_id) is not None:
        return True

    def_id = _int_id(data.get("def_id"))
    if build_buy is not None:
        try:
            vetted = build_buy.get_vetted_object_defn_guid(object_id, def_id)
            if vetted is not None:
                def_id = _int_id(vetted, def_id)
        except Exception:
            pass
    if not def_id:
        log.error("[BUILDBUY] create def_id yok id={}".format(object_id))
        return True

    loc_type = data.get("loc_type", 0)
    if loc_type in (None, -1):
        loc_type = ItemLocation.ON_LOT if ItemLocation is not None else None

    # Envantere yaratilan objeler: EA create_object bunlari inventory_manager'a
    # kaydetmeli; kayit yoksa referanstaki gibi elle ekle (koyma senkronu).
    inventory_loc_types = _inventory_loc_types()
    try:
        requested_loc_type = int(data.get("loc_type", loc_type) or 0)
    except Exception:
        requested_loc_type = 0
    is_inventory_create = requested_loc_type in inventory_loc_types

    create_kwargs = data.get("create_kwargs") or {}
    if not isinstance(create_kwargs, dict):
        create_kwargs = {}
    for reserved in ("obj_id", "init", "post_add", "loc_type", "content_source",
                     "disable_object_commodity_callbacks"):
        create_kwargs.pop(reserved, None)

    global _applying
    _applying += 1
    _allow_local()
    try:
        obj = objects.system.create_object(
            def_id,
            obj_id=object_id,
            loc_type=loc_type,
            content_source=_int_id(data.get("content_source"), 0),
            disable_object_commodity_callbacks=bool(
                data.get("disable_object_commodity_callbacks", False)),
            **create_kwargs
        )
    except TypeError:
        # obj_state sozlugu create kwargs olarak geldiyse sade cagri dene
        obj = objects.system.create_object(
            def_id,
            obj_id=object_id,
            loc_type=loc_type,
            content_source=_int_id(data.get("content_source"), 0),
        )
    finally:
        _disallow_local()
        _applying -= 1

    if obj is None:
        log.error("[BUILDBUY] create basarisiz id={} def={}".format(object_id, def_id))
        return True
    if is_inventory_create:
        try:
            inventory_manager = services.inventory_manager() or \
                getattr(services.current_zone(), "inventory_manager", None)
            if inventory_manager is not None and inventory_manager.get(object_id) is not obj:
                object_manager = services.object_manager()
                if object_manager is not None and object_manager.get(object_id) is obj:
                    # EA objeyi object_manager'a kaydettiyse ikinci manager'a
                    # add ETME (ayni obje iki manager'da yasar, save'de ciftlenir);
                    # dogru tasima move_to_inventory.
                    object_manager.move_to_inventory(obj, inventory_manager)
                else:
                    inventory_manager.add(obj)
                log.debug("[BUILDBUY] obje inventory_manager'a eklendi id={}".format(object_id))
            # Manager kaydi yetmez: sahibi varsa storage'a da sok (vanilla
            # _post_create_object/add_from_load karsiligi); yoksa item UI'da
            # gorunmez, client sim kendi kopyasini yaratip ciftler.
            owner_id = _int_id(data.get("owner_id"))
            if owner_id:
                owner = _find_object(owner_id)
                inventory_component = getattr(owner, "inventory_component", None) if owner is not None else None
                if inventory_component is not None and obj not in inventory_component:
                    inventory_component.add_from_load(obj)
                    log.debug("[BUILDBUY] obje sahibinin envanterine eklendi id={} owner={}".format(object_id, owner_id))
        except Exception as exc:
            log.error("[BUILDBUY] inventory kayit basarisiz id={}: {}".format(object_id, exc))
    if not _is_client and hasattr(obj, "set_post_bb_fixup_needed"):
        try:
            obj.set_post_bb_fixup_needed()
        except Exception:
            pass
    if hasattr(obj, "try_post_bb_fixup"):
        try:
            obj.try_post_bb_fixup(active_household_id=services.active_household_id())
        except Exception:
            pass
    if not _is_client:
        # Client kaynakli (BB c_api) create'in host kopyasini yarattik; diger
        # client'lara broadcast et ki herkes ayni ID'li kopyayi alsin.
        # Origin client'ta _find_object guard'i ikinci yaratmayi engeller.
        try:
            _send(data)
        except Exception as exc:
            log.error("[BUILDBUY] create rebroadcast basarisiz id={}: {}".format(object_id, exc))
    log.debug("[BUILDBUY] create uygulandi id={} def={}".format(object_id, def_id))
    return True


def _apply_destroy(data):
    object_id = _int_id(data.get("obj_id"))
    obj = None
    try:
        obj = objects.system._get_obj_for_obj_or_id(object_id)
    except Exception:
        pass
    if obj is None:
        obj = _find_object(object_id, data.get("zone_id"))
    if obj is None:
        return True
    global _applying
    _applying += 1
    _allow_local()
    try:
        obj.destroy(source=obj, cause="Destruction request from C.")
    finally:
        _disallow_local()
        _applying -= 1
    return True


def _apply_location_ex(data):
    object_id = _int_id(data.get("obj_id"))
    obj = _find_object(object_id, data.get("zone_id"))
    if obj is None:
        _pending[object_id] = data
        return False
    parent_id = _int_id(data.get("parent_id"))
    parent = None
    if parent_id:
        parent = _find_object(parent_id)
        if parent is None:
            _pending[object_id] = data
            return False
    global _applying
    _applying += 1
    _allow_local()
    try:
        surface = _surface_data_to_surface(data.get("surface"))
        parent_type_info = data.get("parent_type_info") or [0, 0]
        try:
            obj.parent_type_info = (parent_type_info[0], parent_type_info[1])
        except Exception:
            pass
        obj.set_parent(
            parent,
            transform=_make_transform(data["transform"]),
            slot_hash=_int_id(data.get("slot_hash")),
            routing_surface=surface,
        )
        try:
            obj.scale = obj.scale
        except Exception:
            pass
    finally:
        _disallow_local()
        _applying -= 1
    return True


def _surface_data_to_surface(values):
    if values is None:
        return None
    # Primary'yi aynen koru: masa gibi parent objelerde surface primary
    # parent id'sidir; zone ile degistirmek EA'in parent-local donusumunu bozar.
    primary = int(values[0]) if values[0] else int(services.current_zone_id() or 0)
    return routing.SurfaceIdentifier(
        primary,
        int(values[1]),
        routing.SurfaceType(int(values[2])),
    )


def _apply_modify_funds(data):
    amount = data.get("amount", 0) or 0
    household_id = _int_id(data.get("household_id"))
    reason = data.get("reason") or ""
    try:
        business_manager = services.business_service().get_business_manager_for_zone()
    except Exception:
        business_manager = None
    if business_manager is not None:
        business_manager.modify_funds(amount, from_item_sold=False)
        return True
    household_manager = services.household_manager()
    household = household_manager.get(household_id) if household_id else None
    if household is None:
        if household_id:
            household_manager.try_add_pending_household_funds(household_id, amount, reason)
        return True
    if amount > 0:
        household.funds.add(amount, reason, count_as_earnings=False)
    elif amount < 0:
        household.funds.try_remove(-amount, reason)
    return True


def _apply_clear_parent(data):
    object_id = _int_id(data.get("obj_id"))
    obj = _find_object(object_id, data.get("zone_id"))
    if obj is None:
        _pending[object_id] = data
        return False
    global _applying
    _applying += 1
    _allow_local()
    try:
        surface_values = data.get("surface")
        surface = None
        if surface_values is not None:
            surface = routing.SurfaceIdentifier(
                int(services.current_zone_id() or surface_values[0]),
                int(surface_values[1]),
                routing.SurfaceType(int(surface_values[2])),
            )
        obj.build_buy_use_flags = 0
        obj.clear_parent(_make_transform(data["transform"]), surface)
        _reset_object(object_id, data.get("zone_id"), expected=True, cause="Build/Buy")
    finally:
        _disallow_local()
        _applying -= 1
    return True


def _reset_object(object_id, zone_id=0, expected=False, cause=None):
    try:
        if cause is not None:
            objects.system.reset_object(object_id, expected=expected, cause=cause)
        else:
            objects.system.reset_object(int(zone_id or 0), object_id)
    except TypeError:
        objects.system.reset_object(int(zone_id or 0), object_id)


def _apply_set_parent(data):
    object_id = _int_id(data.get("obj_id"))
    obj = _find_object(object_id, data.get("zone_id"))
    if obj is None:
        _pending[object_id] = data
        return False
    parent_id = _int_id(data.get("parent_id"))
    if parent_id and _find_object(parent_id) is None:
        _pending[object_id] = data
        return False
    joint = data.get("joint_name")
    if joint is not None and not isinstance(joint, (str, int, float, bool)):
        joint = None
    global _applying
    _applying += 1
    _allow_local()
    try:
        objects.system.set_parent_object(
            object_id, parent_id, _make_transform(data["transform"]),
            joint, _int_id(data.get("slot_hash")))
    except Exception:
        parent = _find_object(parent_id) if parent_id else None
        obj.set_parent(
            parent,
            transform=_make_transform(data["transform"]),
            joint_name_or_hash=joint,
            slot_hash=_int_id(data.get("slot_hash")),
        )
    finally:
        _disallow_local()
        _applying -= 1
    return True


def _resolve_game_client(account_name):
    game_client = None
    try:
        from distributor.system import Distributor
        distributor = Distributor.instance()
        if distributor is not None and account_name:
            try:
                game_client = distributor.get_client_by_account_name(account_name)
            except Exception:
                game_client = None
    except Exception:
        game_client = None
    if game_client is None:
        try:
            game_client = services.client_manager().get_first_client()
        except Exception:
            game_client = None
    return game_client


def _apply_live_drag_start_capi(data, account_name=None):
    object_id = _int_id(data.get("obj_id"))
    log.debug("[BUILDBUY] apply live_drag_start_capi obj={} account={}".format(
        object_id, account_name))
    obj = _find_object(object_id, data.get("zone_id"))
    game_client = _resolve_game_client(account_name)
    if obj is None or game_client is None:
        log.warning("[BUILDBUY] start_capi obje/client yok obj={} client={}".format(
            object_id, game_client is not None))
        return True
    drag_objects = getattr(game_client, "_live_drag_objects", None)
    if drag_objects is not None and obj in drag_objects:
        log.debug("[BUILDBUY] start_capi zaten drag'de obj={}".format(object_id))
        return True
    try:
        start_system = LiveDragLocation(int(data.get("start_system", 1)))
    except Exception:
        start_system = 1
    with UserPickContext.activate(game_client.id, "live_drag.start"):
        game_client.start_live_drag(
            obj, start_system, bool(data.get("is_stack", False)), False)
    log.debug("[BUILDBUY] start_capi uygulandi obj={}".format(object_id))
    return True


def _apply_live_drag_end_method(data, account_name=None):
    object_id = _int_id(data.get("obj_id"))
    log.debug("[BUILDBUY] apply live_drag_end_method obj={} account={} loc={}".format(
        object_id, account_name, data.get("location") is not None))
    location_data = data.get("location")
    if location_data:
        capi_data = {
            "obj_id": object_id,
            "zone_id": int(services.current_zone_id() or 0),
            "surface": location_data.get("surface"),
            "transform": location_data.get("transform"),
            "parent_id": location_data.get("parent_id", 0),
            "joint_name_or_hash": location_data.get("joint_name_or_hash"),
            "slot_hash": location_data.get("slot_hash", 0),
        }
        return _apply_live_drag_end_capi(capi_data, account_name)
    obj = _find_object(object_id)
    game_client = _resolve_game_client(account_name)
    if obj is None or game_client is None:
        log.warning("[BUILDBUY] end_method obje/client yok obj={}".format(object_id))
        return True
    target_id = _int_id(data.get("target_id"))
    target_obj = _find_object(target_id) if target_id else obj.parent_object()
    try:
        end_system = LiveDragLocation(int(data.get("end_system", 1)))
    except Exception:
        end_system = 1
    with UserPickContext.activate(game_client.id, "live_drag.end"):
        game_client.end_live_drag(obj, target_obj, end_system)
    log.debug("[BUILDBUY] end_method uygulandi obj={}".format(object_id))
    return True


def _sanitize_parent_slot(parent_obj, joint, slot_hash):
    """Native birakma slotu yuzey slotu degilse (orn. SitShared) yoksay.

    Aksi halde obje masa altindaki oturme slotuna gomulup gorunmez oluyor.
    """
    try:
        target_hash = slot_hash or (joint if isinstance(joint, int) else 0)
        if not target_hash or parent_obj is None:
            return joint, slot_hash
        for runtime_slot in parent_obj.get_runtime_slots_gen():
            slot_here = getattr(runtime_slot, "slot_name_hash", None)
            if slot_here is None:
                slot_here = getattr(runtime_slot, "slot_hash", None)
            if slot_here != target_hash:
                continue
            slot_types = getattr(runtime_slot, "slot_types", None) or []
            is_surface = any(
                getattr(t, "implies_owner_object_is_surface", False)
                for t in slot_types)
            type_names = [str(getattr(t, "GUID", t)) for t in slot_types]
            log.debug("[BUILDBUY] slot kontrol hash={} surface={} types={}".format(
                target_hash, is_surface, type_names))
            if not is_surface:
                return None, 0
            return joint, slot_hash
    except Exception:
        log.exception("[BUILDBUY] slot kontrolu patladi")
    return joint, slot_hash


def _slot_local_transform(parent_obj, joint, slot_hash):
    """Slot'un parent'a gore local joint transform'unu dondur (varsa)."""
    try:
        target_hash = slot_hash or (joint if isinstance(joint, int) else 0)
        if not target_hash or parent_obj is None:
            return None
        for runtime_slot in parent_obj.get_runtime_slots_gen():
            if getattr(runtime_slot, "slot_name_hash", None) == target_hash:
                return runtime_slot.location.transform
    except Exception:
        log.exception("[BUILDBUY] slot local transform alinamadi")
    return None


def _apply_live_drag_end_capi(data, account_name=None):
    object_id = _int_id(data.get("obj_id"))
    zone_id = _int_id(data.get("zone_id"))
    obj = _find_object(object_id, zone_id)
    if obj is None:
        log.warning("[BUILDBUY] live_drag end obje bulunamadi id={} (envanterde mi?)".format(object_id))
        _pending[object_id] = data
        return False
    if not _is_client and time.time() - _last_live_drag_end.get(object_id, 0.0) < 2.0:
        return True

    global _applying
    _applying += 1
    _allow_local()
    try:
        surface = _surface_data_to_surface(data.get("surface"))
        parent_id = _int_id(data.get("parent_id"))
        joint = data.get("joint_name_or_hash")
        if joint is not None and not isinstance(joint, (str, int, float, bool)):
            joint = None
        slot_hash = _int_id(data.get("slot_hash"))

        if _is_client:
            # Host kaynakli drag: lokal orijinal c_api uygular (guard'li,
            # wrapper _applying altinda orijinale paslar).
            from server_commands import live_drag_commands as _ldc
            _ldc.c_api_live_drag_end(
                zone_id, object_id, surface, _make_transform(data["transform"]),
                parent_id, joint, slot_hash)
            return True

        # Host: drag'i baslatan client'in game client'i ile bitir.
        # (Orijinal c_api get_first_client kullanir; uzak client icin yanlis.)
        from distributor.system import Distributor

        game_client = None
        distributor = Distributor.instance()
        if distributor is not None and account_name:
            try:
                game_client = distributor.get_client_by_account_name(account_name)
            except Exception:
                game_client = None
        if game_client is None:
            try:
                game_client = services.client_manager().get_first_client()
            except Exception:
                game_client = None
        if game_client is None:
            log.error("[BUILDBUY] live_drag end client bulunamadi id={}".format(object_id))
            return True

        end_system = getattr(LiveDragLocation, "BUILD_BUY", 3) if LiveDragLocation else 3
        transform = _make_transform(data["transform"])

        # Referans server handler'i: BB ile tasinan objeyi isaretle.
        try:
            first_client = services.client_manager().get_first_client()
            moved_set = getattr(first_client, "objects_moved_via_live_drag", None)
            if moved_set is not None:
                if end_system == getattr(LiveDragLocation, "BUILD_BUY", 3):
                    moved_set.add(obj)
                else:
                    moved_set.discard(obj)
        except Exception:
            pass

        # Once EA orijinal akisini dene: drag'i first client'a kaydet,
        # sonra EA c_api_live_drag_end'i oldugu gibi calistir (placement,
        # slotting ve LiveDragEnd op'unu EA uretir).
        try:
            from server_commands import live_drag_commands as _ldc_ea

            first_client = services.client_manager().get_first_client()
            if first_client is None:
                raise RuntimeError("first client yok")
            drag_objects = getattr(first_client, "_live_drag_objects", None)
            if drag_objects is None or obj not in drag_objects:
                first_client.start_live_drag(obj, end_system, False, False)
            ea_joint, ea_slot = joint, slot_hash
            ea_transform = transform
            if parent_id:
                _parent_obj = _find_object(parent_id, zone_id)
                ea_joint, ea_slot = _sanitize_parent_slot(
                    _parent_obj, joint, slot_hash)
                if ea_joint is None and ea_slot:
                    # EA donusumu joint uzerinden yapar; slot hash'ini joint'e de koy.
                    ea_joint = ea_slot
                _local_tf = _slot_local_transform(_parent_obj, ea_joint, ea_slot)
                if _local_tf is not None:
                    # EA slot joint transform'unu gonderilen transform'un
                    # ustune ekler; joint'in kendisini gonderince yukseklik
                    # iki katina cikar. Identity gonder, EA slotu eklesin.
                    ea_transform = sims4.math.Transform(
                        sims4.math.Vector3(0.0, 0.0, 0.0),
                        sims4.math.Quaternion(0.0, 0.0, 0.0, 1.0))
                    log.debug("[BUILDBUY] slot local transform kullanildi parent={} tf={!r}".format(
                        parent_id, _local_tf))
            with UserPickContext.activate(game_client.id, "live_drag.end"):
                _ldc_ea.c_api_live_drag_end(
                    zone_id, object_id, surface, ea_transform,
                    parent_id, ea_joint, ea_slot)
            _last_live_drag_end[object_id] = time.time()
            log.debug("[BUILDBUY] live_drag EA c_api uygulandi id={} parent={} "
                     "still_in_inventory={} loc={!r} loc_surface={!r}".format(
                         object_id, parent_id, obj.is_in_inventory(),
                         getattr(getattr(obj, "location", None), "transform", None),
                         getattr(getattr(obj, "location", None), "routing_surface", None)))
            _send_live_drag_done(object_id, account_name)
            return True
        except Exception:
            log.exception("[BUILDBUY] EA c_api_live_drag_end patladi, manuel yola dusuluyor")

        # Referansin LiveDragEnd server handler'i gibi elle uygula:
        # end_live_drag tek basina envanterdeki objeyi dunyaya cikarmiyor.
        with UserPickContext.activate(game_client.id, "live_drag.end"):
            # EA end_live_drag once drag durumunu temizler, sonra yerlestirir.
            try:
                game_client.cancel_live_drag_on_objects()
            except Exception:
                log.exception("[BUILDBUY] cancel_live_drag_on_objects patladi")
            if parent_id:
                parent_obj = _find_object(parent_id, zone_id)
                if parent_obj is None:
                    try:
                        game_client.cancel_live_drag(obj, end_system)
                    except Exception:
                        pass
                    _pending[object_id] = data
                    return False
                joint, slot_hash = _sanitize_parent_slot(parent_obj, joint, slot_hash)
                if joint is None and slot_hash:
                    joint = slot_hash
                _local_tf = _slot_local_transform(parent_obj, joint, slot_hash)
                if _local_tf is not None:
                    transform = sims4.math.Transform(
                        sims4.math.Vector3(0.0, 0.0, 0.0),
                        sims4.math.Quaternion(0.0, 0.0, 0.0, 1.0))
                # EA Client.end_live_drag hedef dali: component dogrudan
                # target objenin uzerinde (inventoryitem_component degil).
                target_component = getattr(parent_obj, "live_drag_target_component", None)
                _slotted = False
                if target_component is not None:
                    _drop_result = target_component.drop_live_drag_object(obj, False)
                    _slotted = bool(_drop_result[0]) if _drop_result else False
                    log.debug("[BUILDBUY] drop_live_drag_object obj={} parent={} result={!r}".format(
                        object_id, parent_id, _drop_result))
                if not _slotted:
                    if obj.parent_object() is parent_obj:
                        obj.set_location(sims4.math.Location(
                            transform, surface, parent_obj, joint, slot_hash))
                    elif obj.parent_object() is None:
                        # EA: envanterdeyse once cikar, sonra parent'li
                        # Location ile set_location (set_parent degil).
                        try:
                            _in_inv = obj.is_in_inventory()
                        except Exception:
                            _in_inv = False
                        if _in_inv:
                            game_client.remove_drag_object_and_get_next_item(obj)
                        obj.set_location(sims4.math.Location(
                            transform, surface, parent_obj, joint, slot_hash))
                    else:
                        log.error("[BUILDBUY] live_drag parent'a slotlanamadi obj={} parent={}".format(
                            object_id, parent_id))
            else:
                location = sims4.math.Location(transform, surface)
                inv_item = getattr(obj, "inventoryitem_component", None)
                inventory_only = bool(getattr(inv_item, "inventory_only", False)) \
                    if inv_item is not None else False
                if inventory_only:
                    game_client.remove_drag_object_and_get_next_item(obj)
                    obj.set_location(location)
                else:
                    obj.set_location(location)
                    game_client.remove_drag_object_and_get_next_item(obj)

            # Hala envanterdeyse storage'dan zorla cikar (referansin
            # try_remove_object_by_id yolu).
            try:
                still_in_inventory = obj.is_in_inventory()
            except Exception:
                still_in_inventory = False
            if still_in_inventory:
                log.warning("[BUILDBUY] obje hala envanterde, storage'dan cikariliyor id={}".format(
                    object_id))
                try:
                    inv_item = getattr(obj, "inventoryitem_component", None)
                    inventory = inv_item.get_inventory() if inv_item is not None else None
                    if inventory is not None:
                        inventory.try_remove_object_by_id(object_id, obj.stack_count())
                except Exception:
                    log.exception("[BUILDBUY] inventory zorla cikarma patladi")
            try:
                component = getattr(obj, "live_drag_component", None)
                if component is not None and getattr(component, "live_drag_state", None) is not None \
                        and str(component.live_drag_state).endswith("LIVE_DRAGGING"):
                    component.cancel_live_dragging(should_reset=False)
            except Exception:
                pass

        try:
            still_in_inventory = obj.is_in_inventory()
        except Exception:
            still_in_inventory = None
        log.debug("[BUILDBUY] live_drag end uygulandi id={} account={} "
                 "still_in_inventory={} item_location={} visible={} scale={} "
                 "loc_transform={!r} loc_surface={!r} parent={}".format(
                     object_id, account_name, still_in_inventory,
                     getattr(obj, "item_location", None),
                     getattr(obj, "visible_to_client", None),
                     getattr(obj, "scale", None),
                     getattr(getattr(obj, "location", None), "transform", None),
                     getattr(getattr(obj, "location", None), "routing_surface", None),
                     getattr(obj.parent_object(), "id", None)
                     if obj.parent_object() is not None else None))
        _last_live_drag_end[object_id] = time.time()
        # Asil bitis: EA'in end_live_drag'de yaptigi gibi LiveDragEnd op'unu
        # host distributor'dan gonder (client'a omega ile ulasir, native biter).
        # Client'a lokal op eklemek bizde native'e ulasmiyor.
        try:
            from distributor.ops import LiveDragEnd
            from distributor.system import Distributor as _Distributor

            gameplay_ui = LiveDragLocation.GAMEPLAY_UI if LiveDragLocation is not None else 2
            end_op = LiveDragEnd(object_id, gameplay_ui, end_system, None)
            with UserPickContext.activate(game_client.id, "live_drag.end"):
                _Distributor.instance().add_op_with_no_owner(end_op)
            log.debug("[BUILDBUY] host LiveDragEnd op eklendi obj={}".format(object_id))
        except Exception:
            log.exception("[BUILDBUY] host LiveDragEnd op eklenemedi")
        _send_live_drag_done(object_id, account_name)
    finally:
        _disallow_local()
        _applying -= 1
    return True


def _send_live_drag_done(object_id, account_name=None):
    data = {"action": "live_drag_end_done", "object_id": int(object_id)}
    try:
        if not _is_client and account_name and _network is not None:
            target = None
            getter = getattr(_network, "get_n_client_by_name", None)
            if getter is not None:
                target = getter(account_name)
            if target is None:
                for client in tuple(_network.clients.values()):
                    if client.account_name == account_name:
                        target = client
                        break
            if target is not None:
                target.send_message({"pattern": {"type": _EVENT}, "data": [data]})
                return
    except Exception:
        log.exception("[BUILDBUY] live_drag_end_done gonderim hatasi")
    _send(data)


def _apply_live_drag_end_done(data):
    # Referansin LiveDragEndResponse client handler'i: once lokal drag
    # durumunu temizle (host op'u bitisi native'e tasir). Reset YAPMA:
    # cancel_live_dragging(should_reset=True) objeyi eski konumuna
    # (orn. dolap ici slot) reset'ler ve gorunmez yapar.
    try:
        client = services.client_manager().get_first_client()
        drag_objects = list(getattr(client, "_live_drag_objects", []) or []) \
            if client is not None else []
        for drag_obj in drag_objects:
            component = getattr(drag_obj, "live_drag_component", None)
            if component is not None:
                component.cancel_live_dragging(should_reset=False)
        if client is not None and drag_objects:
            try:
                client._live_drag_objects = []
            except Exception:
                pass
    except Exception:
        log.exception("[BUILDBUY] lokal drag temizligi patladi")
    return True


def _apply_floor_feature(data):
    if build_buy is None:
        return True
    try:
        feature_type = build_buy.FloorFeatureType.DUST
        raw_type = data.get("feature_type")
        if isinstance(raw_type, str) and raw_type.upper() == "BURNT":
            feature_type = build_buy.FloorFeatureType.BURNT
        elif isinstance(raw_type, int):
            feature_type = build_buy.FloorFeatureType(raw_type)
        point = data.get("point") or [0.0, 0.0, 0.0]
        vector = sims4.math.Vector3(float(point[0]), float(point[1]), float(point[2]))
        result = build_buy.set_floor_feature(
            int(services.current_zone_id() or 0), feature_type, vector,
            int(data.get("level_index", 0) or 0), float(data.get("value", 0.0) or 0.0))
        if not result:
            log.warning("[BUILDBUY] set_floor_feature basarisiz: {}".format(data))
    except Exception as exc:
        log.error("[BUILDBUY] floor_feature uygulanamadi: {}".format(exc))
    return True


_APPLIERS = {
    "create": _apply_create,
    "create_helper": _apply_create,
    "destroy": _apply_destroy,
    "location_ex": _apply_location_ex,
    "modify_funds": _apply_modify_funds,
    "clear_parent": _apply_clear_parent,
    "set_parent": _apply_set_parent,
    "floor_feature": _apply_floor_feature,
}

_CLIENT_RECEIVABLE = frozenset(("create", "create_helper", "destroy", "location_ex", "floor_feature", "live_drag_end_capi", "live_drag_end_done"))


def _apply_message(data, account_name=None):
    action = data.get("action")
    if action == "business_rules_change":
        try:
            from business.business_rule_enums import BusinessRuleState

            manager = services.business_service().get_business_manager_for_zone(
                _int_id(data.get("zone_id")))
            if manager is not None and getattr(manager, "has_rules", False):
                manager.reset_rules(default_state=BusinessRuleState.DISABLED)
                for rule in data.get("rule_list") or []:
                    manager.set_rule_state(
                        int(rule[0]), int(rule[1]),
                        override_rule_cooldown_time=0)
        except Exception:
            log.exception("[BUILDBUY] business rules apply patladi")
        return True
    if action == "set_flags":
        obj = _find_object(_int_id(data.get("obj_id")), data.get("zone_id"))
        if obj is not None:
            obj.build_buy_use_flags = _int_id(data.get("build_buy_use_flags"))
        return True
    if action == "reset_object":
        _reset_object(_int_id(data.get("obj_id")), data.get("zone_id", 0))
        return True
    if action == "set_definition":
        obj = _find_object(_int_id(data.get("obj_id")))
        if obj is not None:
            obj.set_definition(_int_id(data.get("definition_id")))
        return True
    if action == "set_scale":
        obj = _find_object(_int_id(data.get("obj_id")))
        if obj is not None:
            obj.scale = float(data.get("scale", 1.0) or 1.0)
        return True
    if action == "live_drag_end_capi":
        return _apply_live_drag_end_capi(data, account_name)
    if action == "live_drag_start_capi":
        return _apply_live_drag_start_capi(data, account_name)
    if action == "live_drag_end_method":
        return _apply_live_drag_end_method(data, account_name)
    if action == "live_drag_end_done":
        return _apply_live_drag_end_done(data)
    if action == "buildbuy_exit":
        if build_buy is not None and hasattr(build_buy, "_build_buy_exit_callbacks"):
            try:
                build_buy._build_buy_exit_callbacks()
            except Exception as exc:
                log.error("[BUILDBUY] exit callbacks failed: {}".format(exc))
        return True
    applier = _APPLIERS.get(action)
    if applier is None:
        log.warning("[BUILDBUY] bilinmeyen action: {}".format(action))
        return True
    return applier(data)


def _process_batch(payload, account_name=None):
    # host: gelen client bagli degilse reddet
    if not _is_client and account_name and _network is not None and _network.clients:
        connected = any(
            client.account_name == account_name
            for client in _network.clients.values())
        if not connected:
            log.warning("[BUILDBUY] reddedildi sender={}".format(account_name))
            return

    for data in payload:
        if not isinstance(data, dict):
            continue
        action = data.get("action")
        if _is_client and action not in _CLIENT_RECEIVABLE:
            continue
        if not _is_client and action == "floor_feature":
            continue
        try:
            _apply_message(data, account_name)
        except Exception as exc:
            log.exception("[BUILDBUY] apply failed action={}: {}".format(action, exc))

    # bekleyen konum/parent islerini tekrar dene
    for pending_id, pending_data in list(_pending.items()):
        try:
            if _apply_message(pending_data, account_name):
                _pending.pop(pending_id, None)
        except Exception:
            pass


def _receive(message):
    payload = message.get("data")
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        return
    batch = [copy.deepcopy(data) for data in payload if isinstance(data, dict)]
    if not batch:
        return
    if dispatcher is not None:
        try:
            dispatcher.enqueue(_process_batch, (batch, message.get("account_name")))
            return
        except Exception as exc:
            log.error("[BUILDBUY] dispatch failed count={}: {}".format(len(batch), exc))
    _process_batch(batch, message.get("account_name"))


# ------------------------------------------------------------------------ giris


def inject_buildbuy(network, is_client):
    global _enabled, _is_client, _network, _exit_callback_registered, _session_allowance
    global _pending_flush_registered
    if _enabled:
        uninject_buildbuy()
    _enabled = True
    _is_client = bool(is_client)
    _network = network
    _pending.clear()
    if not _pending_flush_registered:
        try:
            Ctx.add_callback("game_load", _flush_pending)
            _pending_flush_registered = True
        except Exception as exc:
            log.warning("[BUILDBUY] game_load pending flush kaydi basarisiz: {}".format(exc))

    network.ev.on({"type": _EVENT}, _receive)
    _install_hooks()
    if _is_client and not any(name == "c_api_live_drag_end" for _t, name, _r in _hooks):
        log.warning("[BUILDBUY] c_api_live_drag_end hook kurulamadi!")

    if _is_client and build_buy is not None and hasattr(build_buy, "register_build_buy_exit_callback"):
        try:
            build_buy.register_build_buy_exit_callback(_on_build_buy_exit)
            _exit_callback_registered = True
        except Exception as exc:
            log.warning("[BUILDBUY] exit callback kaydedilemedi: {}".format(exc))
    log.info("[BUILDBUY] inject client={}".format(_is_client))


def uninject_buildbuy():
    global _enabled, _network, _exit_callback_registered, _session_allowance
    global _pending_flush_registered
    if not _enabled:
        return
    if _pending_flush_registered:
        try:
            Ctx.remove_callback("game_load", _flush_pending)
        except Exception:
            pass
        _pending_flush_registered = False
    if _session_allowance:
        _session_allowance = False
        _disallow_local()
    if _exit_callback_registered and build_buy is not None and hasattr(build_buy, "unregister_build_buy_exit_callback"):
        try:
            build_buy.unregister_build_buy_exit_callback(_on_build_buy_exit)
        except Exception:
            pass
    _exit_callback_registered = False
    _unhook_all()
    if _network is not None:
        _network.ev.off({"type": _EVENT}, _receive)
    _pending.clear()
    _enabled = False
    _network = None
    log.info("[BUILDBUY] uninject")


__all__ = ["inject_buildbuy", "uninject_buildbuy", "BuyState"]
