# s4online

🌐 **Türkçe** · [English](README.md)

The Sims 4 için **host-authoritative multiplayer** script modu. Bir oyuncu host olur; diğer oyuncular aynı dünyaya bağlanıp objeleri, etkileşimleri ve build/buy durumunu host'un otoritesiyle senkron şekilde oynar.

> ⚠️ Geliştirme aşamasındaki deneysel bir moddur. Sürüm notu olarak bak: test edildiği oyun sürümü **1.129.39** (TS4_x64, Python 3.7). Travel akışı kısmi/deneysel, her şeyin kusursuz çalıştığı iddia edilmez.

## Özellikler

- **Host-authoritative object sync** — obje yaratım/silme/konum değişimleri host'tan tek koruma kaynağıyla istemcilere basılır; istemci lokalde ürettiği yaşam döngüsü değişiklikleri host tarafından reddedilir/uygulanır (`patch/object_sync.py`).
- **Snapshot senkronu** — istemci bağlandığında host, dünyadaki objeleri chunk'lar hâlinde ilk snapshot olarak gönderir (`add` … `snapshot_done`).
- **Distributor değişimi** — oyunun distributor'ı `DistributorNew` ile değiştirilir: journal, view update'ler, owner-scoped event'ler ve client bazlı op yönlendirmesi buradan akar (`core/system.py`).
- **Komut aynalama** — host'taki canlı komutlar istemcide ağa sarılır; istemcide çalıştırılan komut host'ta `UserPickContext` ile doğru client kimliğiyle uygulanır (`patch/commands/`).
- **Build/Buy senkronu** — BB oturumu, satın alma/yerleştirme, live drag ve envanter↔dünya taşıma host authoritative olarak senkronlanır (`patch/buildbuy/`).
- **Dialog yönlendirme, client_manager yaması, travel yönetimi** ve çeşitli pick/context guard'ları.

## Mimari

```
┌─────────────┐   ┌──────────────────────┐   ┌─────────────────┐
│  Gameplay   │   │  s4online (Python)   │   │ s4cpoxide (Rust)│
│  (TS4 CP37) │◀─▶│  distributor patch   │◀─▶│  TCP + framing  │
│             │   │  omega_host/client   │   │  crossbeam chan │
│ _omega.send │   │  object_sync/buildbuy│   │  tokio runtime  │
└─────────────┘   └──────────────────────┘   └────────┬────────┘
                                                      │ TCP (4B BE len + payload)
                                              ┌───────┴────────┐
                                              │  host ◀──▶ client│
                                              └────────────────┘
```

- **`networking/`** — `NetworkServer` (host/client modları, 30 Hz tick thread'i), `Listener` (Rust engine'i poll eden thread), istemci başına `Network_client` + coalescing `TransactionQueue`, `ev` event bus.
- **`core/`** — `DistributorNew` (distributor değişimi), `custom_omega` (host ops'larını ağa basan `omega_host`, ağ komutlarını lokale `_omega.send` ile uygulayan `omega_client`), client kurulumu ve travel akışı.
- **`patch/`** — komut injector'ı, object sync, build/buy, dialog routing, client_manager, live drag ve guard yamaları.
- **`base/`** — `Ctx` callback bus'ı (atama → callback tetikleme), `TaskScheduler`, `TransactionQueue`, `UserPickContext`.
- **`utils/`** — `Config` (JSON config), `Logger`, `pydLoader` (`.pyd` yükleyici), UI bildirimleri.
- **`C_Pyd/`** — CP37 Windows `.pyd`'ler: `s4cpoxide` (Rust), `rapidjson`, `dispatcher` (main thread'e pending call), `enet`, `loopmod`.
- **`s4cpoxide` (Rust)** — TCP sunucu/istemci, her frame `uint32 BE uzunluk + payload` (maks 64 MiB), event'ler crossbeam kanalından Python tarafına `poll_events()` ile gelir; `Peer::send` tokio mpsc üzerinden yazar. Kapatma (shutdown) API'si yoktur; süreç/oyun kapanışı bağlantıyı da kapatır. (Rust kaynağı ayrı bir yerel çalışma alanında tutulur, bu repo'da değildir; burada yalnızca `C_Pyd/` altındaki derlenmiş `.pyd` bulunur.)

## Gereksinimler

- The Sims 4 (1.129.x ile test edildi), `Game Options > Other` altında **Enable Custom Content and Mods** ve **Script Mods Allowed** açık olmalı.
- Windows'ta native veya Wine/Proton üzerinde Linux'ta çalışır (geliştirme bu ortamda yapıldı).
- Rust tarafını yeniden derlemek istersen: `cargo` (crate `abi3-py37` / `pyo3 0.21` kullanır).

## Kurulum

Mod klasörü `Mods/<klasörAdı>/Scripts/` yapısında durur; **aynı anda yalnızca bir kopya** kurulu olmalı (çift kopya = çift bind / yanlış kod yüklenmesi).

**Seçenek A — symlink (Linux/Wine geliştirme):**

```bash
mkdir -p "Mods/s4online"
ln -s /path/to/s4online/Scripts "/path/to/Mods/s4online/Scripts"
```

**Seçenek B — kopya (Windows):**

`Scripts/` klasörünü `Documents/Electronic Arts/The Sims 4/Mods/s4online/Scripts/` altına kopyala. Kopyadan önce üretilmiş bytecode cache klasörlerini sil: oyun CP37 bytecode cache'i üretir ve eski `.pyc`'ler güncel `.py`'yi gölgeleyebilir.

## Yapılandırma

Config dosyası: `%APPDATA%\s4online\s4online_config.json` (Wine: `.../drive_c/users/steamuser/AppData/Roaming/s4online/`)

> ⚠️ **Bu dosyayı ilk açılıştan önce kendin oluşturmalısın.** Mod `%APPDATA%\s4online\` klasörünü (ve `log\` alt klasörünü) otomatik oluşturuyor ama `s4online_config.json` dosyasını **hiç yazmıyor** — config yazma kodu ölü/erişilemez durumda. Dosya yoksa config okumaları boş dönüyor ve network hiç başlamıyor (hata da `is_debug` logu çalışamadığı için görünmez).

```json
{
    "is_client": false,
    "is_debug": true,
    "account_name": "test1host",
    "ip": "0.0.0.0",
    "port": "33612",
    "connected_clients_info": [
        { "account_name": "test2client" }
    ]
}
```

| Alan | Anlamı |
|---|---|
| `is_client` | `false` = host (dinler), `true` = client (bağlanır) |
| `ip` | Host'ta bind adresi (genelde `0.0.0.0`), client'ta host IP'si |
| `port` | TCP portu |
| `account_name` | Bu makinenin oyuncu adı (auth paketinde gider) |
| `connected_clients_info` | Host'un oluşturacağı sahte client hesapları (host tarafında `100000+` id'li client'lar yaratılır) |
| `is_debug` | **Tüm logların anahtarı.** Kapalıysa Logger hiçbir şey yazmaz ve hatalar sessizce kaybolur. Değiştirince oyun **yeniden başlatılmalı** (değer import anında cache'lenir) |
| `logger_directory` | (opsiyonel) log klasörü; yoksa `%APPDATA%\s4online\log` |
| `is_hcp_debug` | (opsiyonel) host context pick hook'unda ayrıntılı debug logları |

## Çalıştırma

1. Oyunu başlat; mod boot sırasında import edilip `main.py`'deki `start()` otomatik koşar (`inject_all`): config'e göre host dinlemeye başlar veya client bağlantısı hazırlanır.
2. **Host:** Dünyayı yükle. Host, `connected_clients_info`'daki hesapları sahte client olarak yaratır ve istek geldiğinde snapshot'ı basar.
3. **Client:** Dünyayı yükle; `client_manager_load` callback'i `send_auth`'u tetikler, auth paketi gider, listener başlar ve snapshot istenir. Zone spin-up sırasında host objeleri `pending`'e alınır, `game_load`'da flush edilir (ID collision'ı önlemek için).
4. Cheat ile aç/kapat: oyunda `start` (inject) / `start true` (uninject).

### Cheat komutları

| Komut | İşlev |
|---|---|
| `start` / `start true` | Modu inject et / uninject et |
| `alive` | Bağlantı ve client sayısını yazdır |
| `blockevent` | Event bloklama anahtarı |
| `time_advence <saat>` | Oyun saatini ilerlet |
| `capi_transform_watch` | c_api transform çağrılarını logla |
| `object_location <id>` | Objeyi bulup konumunu yazdır |
| `logsc <isim>` | Bir fonksiyonun çağrılarını loglayan wrapper kur |
| `objtest` | Obje yeniden kayıt testi |

## Ağ protokolü

- **Taşıma:** TCP, her mesaj `4 byte big-endian uzunluk + payload`. Payload JSON (latin1 kodlu, rapidjson). 64 MiB üstü payload alıcıda reddedilir ve bağlantı kapanır.
- **Zarf:** `{"pattern": {"type": <tip>, "times": ...}, "data": [...], "account_name": ...}`
- **Tipler:** `auth` (özel tepeden paket: `{"type":"auth","account_name":...,"reconnect":...}`), `omega`, `object_sync` (`add/remove/location/client_location/snapshot_request/snapshot_done`), `buildbuy`, `server_command`, `live_drag_end`.
- **Kuyruk:** Host tarafında aynı tip ardışık paketler `TransactionQueue`'da birleştirilir; frame başına **50 kayıt** sınırı vardır (517 objelik snapshot tek dev frame'e dönüşmesin diye).

## Loglar ve sorun giderme

Loglar `%APPDATA%\s4online\log\` altında, her satır `[HH:MM:SS]` timestamp'li: `error.log`, `info.log`, `debug.log`, `warning.log`, `log.log`, `time.log`. **Önce `is_debug: true` olduğundan emin ol** (ve oyunu yeniden başlat).

Aranacak satırlar:

| Satır | Anlamı |
|---|---|
| `Starting server...` / `server socket acildi` | Host dinlemeye başlamış |
| `listener basladi` | Rust engine'i poll eden thread ayakta |
| `Rust event error ... msg=...` | Rust tarafı hatası: `Failed to bind...`, `Connection failed...`, `Payload too large`, okuma hataları — kopmanın asıl sebebi genelde burası |
| `Rust peer disconnected` | Peer TCP'yi kapatmış (FIN) |
| `Recv channel closed: Event channel disconnected` | Rust producer thread ölmüş; listener thread kalıcı olarak bitmiş demektir |
| `snapshot basladi ... objects=517` / `snapshot queued` | Snapshot başlangıcı/bitişi |
| `duplicate snapshot skipped` | Aynı bağlantıda ikinci snapshot isteği bastırıldı |
| `buyuk frame gonderildi bytes=...` | 256KB üstü tek frame gönderimi |
| `Py_AddPendingCall başarısız oldu` | Main thread pending-call kuyruğu yetişemiyor; genelde paket yağmuru / spin-up donması belirtisi |

Canlı port kontrolü (Linux/Wine host):

```bash
ss -tlnp | grep 33612        # dinliyor mu?
ss -tanp | grep 33612        # kurulu bağlantı var mı?
```

### Bilinen tuzaklar

- **`is_debug: false` iken hiçbir şey görünmez.** Import hataları `s4online/__init__.py` içinde yutulup loglanıyor; log kapalıysa mod sessizce yarım yükleniyor sanılabilir.
- **Çift mod kopyası kurma.** İki klasör de aynı porta bind etmeye çalışırsa ikincisi `Failed to bind` ile ölür ve kanal kopar.
- **Eski bytecode cache'leri.** Dağıtımda `.pyc` taşıma; oyun CP37 bytecode üretiyor, eski cache güncel kodu gölgeleyebilir.
- **`Scripts/__init__.py` importer hatası zararsızdır.** `lastException.txt`'te `Empty module name` görebilirsin; Sims importer o dosyayı atlayıp paketi yüklemeye devam ediyor.
- **Pakete kapalı komutlar `None` import edilir** (örn. EP15 yokken bazı `multi_unit.*` komutları). Injector bunları atlar, orijinal kaydı bozmaz.
- **Rust kanal kopması kalıcıdır.** Host'ta bind fail olursa listener ölür ve restart mekanizması yoktur; client tarafında `send_auth` döngüsü 3 saniyede bir yeniden bağlanmayı dener ve başarılı olunca yeni listener açar.
- **TCP keepalive ayarlı değil** (sadece `TCP_NODELAY`). Aynı LAN'da sorun olmaz; NAT üzerinden bağlanılacaksa uygulama katmanında heartbeat düşünülmeli.

## Geliştirme

```bash
# Python sözdizimi kontrolü
python3 -m py_compile Scripts/s4online/patch/object_sync.py
```

- Değişikliklerin oyunda görünmesi için **oyun yeniden başlatılmalı** (hot reload yok).
- Rust tarafı gerçek socket'lerle server/client roundtrip, bind-fail ve connect-fail senaryolarıyla ayrıca test edildi.
- Rust build alanı yereldir ve bu repo'nun parçası değildir; repo'da yalnızca `C_Pyd/` altındaki derlenmiş `.pyd` bulunur.

## Proje yapısı

```
Scripts/
  __init__.py                  # (Sims importer'ı atlar, zararsız)
  s4online/
    main.py                    # giriş noktası: inject_all/uninject_all, cheat'ler
    __init__.py                # alt paketleri import eder
    base/                      # Ctx, scheduler, TransactionQueue, UserPickContext
    core/                      # DistributorNew, custom_omega, client/host kurulumu
    networking/                # NetworkServer, Listener, Network_client, ev
    patch/                     # commands, object_sync, buildbuy, dialog, client_manager...
    utils/                     # Config, Logger, pydLoader, injector yardımcıları
    C_Pyd/                     # CP37 .pyd'ler (s4cpoxide, rapidjson, dispatcher...)
```
