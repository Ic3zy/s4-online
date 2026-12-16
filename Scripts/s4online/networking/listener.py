from threading import Thread
from s4online.utils import Logger, load_pyd
from .ev import ev
import time

log = Logger(__name__)

rapid = load_pyd("rapidjson", "rapidjson.cp37-win_amd64.pyd")


class Listener:
    """
    Tek bir listener; host değişse bile (reconnect) aynı thread çalışmaya devam eder.
    """

    def __init__(self, server):
        self.server = server
        self.tick_interval = 1000 / server.net_tick
        self.running = True
        self.thread = Thread(target=self.listen_loop, daemon=True)
        self.thread.start()
        log.info(f"listener basladi engine={id(server.engine)} is_client={server.is_client}")

    def on_tick(self):
        self.listen_loop()

    def listen_enet(self):
        event = self.server.engine.poll_events()
        data = event.get("payload")

        obj = {}
        if data is not None:
            try:
                obj = rapid.loads(data.decode("latin1"))

            except Exception as e:
                log.error(f"packet parse error: {e}")

        return (event, obj)

    def listen_loop(self):
        while True:
            try:
                data, obj = self.listen_enet()

                if data["type"] == "data":
                    if obj.get("type") == "auth":
                        self.server.accept_thread(
                            data["peer"],
                            obj.get("account_name"),
                            reconnect=obj.get("reconnect"),
                        )
                        continue

                    pattern = obj.get("pattern")
                    if pattern is None:
                        log.info(f"veri kısmında hata oluştu! Pattern yok: {obj}")
                        continue

                    ev.emit(pattern.get("type"), obj, log.debug)

                elif data["type"] == "error":
                    # Rust producer hatalari (bind/connect/read/payload):
                    # eskiden sessizce yutuluyordu, kopma sebebi buraya dussun.
                    log.error(
                        f"Rust event error peer_id={data.get('peer_id')} msg={data.get('msg')}",
                        no_traceback=True,
                    )
                elif data["type"] == "disconnected":
                    log.warning(f"Rust peer disconnected peer_id={data.get('peer_id')}")
                elif data["type"] == "connected":
                    log.info(f"Rust peer connected peer_id={data.get('peer_id')}")

                # elif data["type"] == "connected":
                #     self.server.accept_thread(data.peer, self.lock, reconnect=False)
                # elif data.type == enet.EVENT_TYPE_DISCONNECT:
                #     log.info("client disconnected")
                #     if self.server.is_client:
                #         self.server.create_client_socket(re_connect=True)
                #         continue

            except RuntimeError as e:
                # Rust event channel kapanışı kalıcıdır; döngüyü sürdürmek
                # her turda hata loglayıp CPU tüketir.
                log.error(f"Recv channel closed: {e}")
                return
            except Exception as e:
                log.error("Recv error:", e)
