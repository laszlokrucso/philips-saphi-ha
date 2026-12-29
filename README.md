# Philips SAPHI – Home Assistant integráció

**Állapot: 0.4.0 – nyomógombok, távirányító és explicit tápvezérlés.**

Új: 46 külön nyomógomb és egy HA remote entitás. Navigáció, számok, színek,
csatornaléptetés, lejátszás, menük, felirat és további távirányítógombok.
Használat és korlátok: [távirányító leírása](docs/REMOTE.md).
Az új gombok helyi szimulált tesztekkel ellenőrzöttek, fizikai hatásuk még
nincs mind igazolva ezen a TV-n.

A projektgazda a 0.2.0 hangerőállítását, fel/le léptetését és némítását a saját
HA-telepítésén működőnek igazolta. A 0.3.0 saját kliensével ezután sikeres,
távirányító nélküli fizikai ki-/bekapcsolási próba történt: 35 másodperces
készenlét után célzott WoL és explicit On parancs, 10/10 sikeres HTTP-kérés.

A projekt önálló, minimális JointSpace API-kliensre épül, `ha-philipsjs`
függőség nélkül. A 0.3.0 a helyi projektben készült; az asszisztens a működő
Home Assistant telepítését és konfigurációját nem módosította.

GitHub: [laszlokrucso/philips-saphi-ha](https://github.com/laszlokrucso/philips-saphi-ha).

## Telepítés GitHubról

A repó saját tárolóként adható hozzá a HA Marketplace felületén:

1. Beállítások → Marketplace → Hozzáadás hivatkozásból.
2. Tároló: `https://github.com/laszlokrucso/philips-saphi-ha`.
3. Válaszd az integráció típusát, és telepítsd. Ha újraindítást kér, indítsd
   újra a Home Assistantot.
4. Kapcsold ki a TV-t párhuzamosan lekérdező más integrációkat.
5. Bekapcsolt TV mellett Beállítások → Eszközök és szolgáltatások → Integráció
   hozzáadása → Philips SAPHI; add meg a TV helyi címét.

A már telepített integráció frissítése után indítsd újra a HA-t. A hálózati
ébresztést az integráció Beállítások/Configure felületén lehet megadni:

- **TV MAC-címe:** a TV aktív, WoWLAN-képes Wi-Fi vagy Ethernet interfésze.
- **Ébresztési IPv4-cím:** a TV alhálózatának broadcast címe; az általános
  `255.255.255.255` több hálózati adapter/VLAN mellett nem feltétlenül jut el
  a TV-hez. A célzott címhez a tényleges hálózati maszkot kell használni.
- A TV menüjében a **Bekapcsolás Wi-Fi-vel (WoWLAN)** legyen engedélyezve.

Üres MAC mellett nincs UDP ébresztés; HTTP-n csak az elérhető TV vezérelhető.
Beállított MAC mellett megjelenik egy külön **Bekapcsolás** gomb. Ezt használd,
ha az API alvása miatt a media player `unavailable`. Ez a gomb beállított MAC
mellett egy készenlét alatti HA-újraindítás után is használható. Egy ébresztés
legfeljebb 90 másodpercig tarthat, beleértve a korábbi hiba miatti várakozást;
nincs automatikus ismétlés. A beállítások mentése önmagában nem ébreszt.

A GitHubra feltöltés önmagában nem telepít semmit a HA-ba.

Régebbi HACS-on az Egyéni tárolók alatt ugyanez a GitHub-cím használható,
Integráció kategóriával. A támogatott minimum HA-verzió 2026.12.3.

## Megvalósított funkciók

- Kézi hozzáadás a HA konfigurációs felületén IP-címmel vagy helyi hostnévvel.
- Jelenleg egyetlen profil: HTTP, 1925-ös port, API 6, Linux, pairing `none`.
- Egy elsődleges media player: olvasott tápállapot, aktuális hangerő/némítás,
  explicit hangerőállítás, némítás/visszaállítás, natív hangerőléptetés és
  célállapotot megadó be-/kikapcsolás.
- Egy kliens és kommunikációs zár feloldott helyi IP-címenként; ugyanazt a
  klienst használja a konfigurációs folyamat és a futó integráció.
- Automatikusan csak `GET /6/system`, `GET /6/powerstate`, `GET /6/audio/volume`.
- Kizárólag explicit parancsra `POST /6/audio/volume` egyetlen `current` vagy
  `muted` mezővel; `POST /6/input/key` a dokumentált 46 gomb valamelyikével.
- Explicit `POST /6/powerstate` csak On vagy Standby célállapottal. Nincs
  Standby gomb-toggle, és a kérést nem hagyjuk el a jelentett állapot alapján.
- Kifejezett bekapcsoláskor, beállított MAC mellett egyetlen saját UDP
  magic packet a megadott helyi cím 9-es portjára, majd 8 s várakozás,
  eszközazonosító-ellenőrzés, explicit On és állapot-visszaolvasás.
- A parancs és a polling teljes művelete is soros. Legfeljebb nyolc aktív/várakozó
  parancs lehet; a további parancsot hibaüzenettel visszautasítjuk.
- Parancs után 2 másodperces összevonási ablakban kért power/volume olvasás
  frissíti a kijelzett állapotot. Nincs optimista hangerő- vagy némításállapot.
- 60 másodperces alapfrissítés, kérések között legalább 500 ms szünet.
- 5 másodperces kérési timeout, legfeljebb 64 KiB feldolgozott válasz.
- Hiba után az aktuális ciklus megáll; 60, 120, majd 300 másodperces backoff.
- Nincs alkalmazásszintű azonnali retry. Az aiohttp belső GET-ismétlését is
  blokkolja egy kérésenkénti middleware.
- Elérhetetlen TV esetén egyetlen ritkított `/system` helyreállítási próba.
- A `Retry-After` hosszabb várakozási idejét is tiszteletben tartja.
- Három diagnosztikai entitás: API-kapcsolat, utolsó kérés időtartama és az
  utolsó sikeres, validált kommunikáció időpontja.
- Memóriából előállított diagnosztikai letöltés; nem indít TV-kérést, és nem
  tartalmaz hostot, nyers rendszernevet, eszközazonosítót vagy választestet.
- Újrakonfiguráláskor csak azonos eszközazonosító mellett módosítható a cím.
- Unload és HA-leállítás megszakítja a futó ciklust, és tiltja a további I/O-t.

A közvetlen HDMI-választás és Ambilight színvezérlés későbbi feladat.
A Source és AmbilightOnOff távirányítógomb ebben a változatban már elérhető.

A HA 2026.12.3 nem rendelkezik külön standby állapottal. A media player a
TV jelentett `powerstate` értékét jeleníti meg (`Standby`/`StandbyKeep`/`Off`
-> `off`), kommunikációs hibánál `unavailable`. **A jelentett tápállapot
bizonyos távirányítós visszakapcsolás után Standby maradhat látható kép
mellett.** Emiatt az entitás `assumed_state`, és mindig explicit célállapotot
küldünk; a hibás jelentésből nem keletkezhet ellenkező irányú gomb-toggle.
Az explicit Bekapcsolás a jelentett állapotot is helyreállítja a vizsgált TV-n.
Lejátszási szünetet nem tekintünk készenlétnek. A képernyő fizikai állapotát
nem ígérjük biztosan követni; lejátszást, alkalmazást és bemenetet nem találunk ki.

## A megfigyelt TV viselkedése

Az elsődleges teszteszköz Philips 43PUS7805/12, JointSpace 6.1.0, NetTV
4.6.0.1. Az IP-címe nincs a forráskódba vagy tesztadatokba égetve.

- A `/powerstate` a vizsgált bekapcsolt állapotokban `On`.
- A `/screenstate` látható Home képernyő mellett is `Off` volt; ezért nem
  kérdezzük le automatikusan, és nem következtetünk belőle bekapcsoltságra.
- Az `/activities/current` HDMI 1 és Home esetén egyaránt `other` értéket
  adott; ezért nem használjuk bemenetazonosításra és nem polloljuk.
- Készenlétben kapcsolódási timeout történt, majd távirányítós bekapcsolás
  után az API visszatért. API-kiesésből önmagában nem következtetünk `off`-ra.
- A 15 perces, percenként két külön curl-kérést használó próbában 30/30
  sikeres válasz érkezett.
- Az M1 Python-kliens ezután külön, jóváhagyott próbában 5/5 sikeres GET-et
  teljesített egy induló és egy 60 másodperccel későbbi frissítéssel. A session
  nyitva maradt, de öt TCP-kapcsolat jött létre; TCP-újrahasználatot nem mértünk.

Részletes döntések és megfigyelések: [M0 specifikáció](docs/M0.md).
Az M2 funkcióhatárai és elfogadási feltételei: [M2 fejlesztési jegyzet](docs/M2.md).

## Kommunikáció és adatvédelem

A kliens az injektált sessiont kölcsönzi. HA alatt az
`async_get_clientsession(hass)` adja a sessiont; az integráció nem zárja be.
A kliens nem követ átirányítást, nem keres alternatív portot/protokollt, és
nem indít discoveryt, notifyChange-et vagy háttérben végpontfelderítést.

A hostnév helyi IP-re oldódik fel; globális címet tartalmazó DNS-válasz
elutasításra kerül. Az adott kliens a feloldott címet használja élettartama
alatt. DNS/IP-változás után újratöltés vagy újrakonfigurálás szükséges.
Helyi DNS-hiány esetén IP-cím használható. A más címcsaládon elérhető ugyanazon
TV-t nem szabad párhuzamosan két vezérlőként konfigurálni.

Az eszközazonosító a TV által visszaadott azonosító SHA-256 lenyomata.
Titkosított mezőt nem fejtünk vissza és nem tárolunk nyersen. Az M0 során az
átlátszatlan azonosító változatlan volt a standby/visszakapcsolás cikluson át;
gyári visszaállítás vagy firmware-váltás utáni állandósága nincs igazolva.
Az azonosító változását nem fogadjuk el automatikusan.

A 403/404 hibát metódus–végpont szinten karanténba helyezzük. Kötelező olvasási
végpont hibájánál a coordinator nem folytatja automatikusan a lekérdezést.
Újratöltés vagy kifejezett konfigurációs újraellenőrzés oldhatja a karantént,
de a már aktív kommunikációs várakozást ez sem kerüli meg.

POST-hiba nem tiltja le végleg a megfelelő GET-et. A várakozási idő után az
állapotolvasás helyreállhat, miközben az érintett írási funkció tiltva marad.
POST-timeout vagy megszakítás esetén a végrehajtás bizonytalan; automatikus
újraküldés nincs. Üres, JSON-objektum vagy ismert szöveges OK nyugtát fogadunk
el; más válasz hibát jelent. Egy HTTP-nyugta önmagában nem állapotigazolás.

A hangerővezérlés friss, teljes, bekapcsoltnak jelentett állapotot igényel. Két percnél régebbi
teljes állapot alapján, vagy kommunikációs hiba után nem küld hangerőparancsot.
Az explicit tápvezérlés saját eszközazonosító-ellenőrzést és visszaolvasást végez;
a HTTP backoffot hálózati ébresztés után is betartja.
Gyors egymás utáni mute/unmute kérést nem hagyunk el egy még nem frissült
cache miatt. A hangerőállítás nem ír mute mezőt, a mute nem ír hangerőt.

A kapcsolati jelző sikeres teljes frissítést jelez, nem független pinget.
Az utolsó sikeres kommunikáció időpontja és az utolsó kérés időtartama
hibánál is látható marad; ezek a nevük szerinti múltbeli eseményt mutatják.
A memóriabeli kérésnapló legfeljebb 64 bejegyzés.

## Helyi fejlesztői ellenőrzés

Célverzió: Home Assistant Core **2026.12.3**, Python **3.14.2 vagy újabb**.
A projektben létrehozott `.venv` és `work/` kizárólag helyi fejlesztői eszköz.
Nem része a telepítendő integrációnak.

Friss fejlesztői környezetben, a projekt gyökeréből:

```powershell
uv venv --python 3.14
uv pip install -e ".[test,ha-test]"
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --basetemp work/pytest
.\.venv\Scripts\python.exe -B -m ruff check custom_components tests
.\.venv\Scripts\python.exe -B -m ruff format --check custom_components tests
```

A tesztek szintetikus loopback HTTP-szervert és ideiglenes, helyi HA
objektumokat használnak. Nem csatlakoznak valódi TV-hez vagy HA-szerverhez,
és nem indítják el a felhasználó Home Assistantját. A HA-adaptertesztekhez
a `ha-test` fejlesztői függőség szükséges; hiányában az a tesztmodul kimarad.

## Elfogadás és korlátok

A hangerőfunkciókat a projektgazda a telepített HA-ban igazolta. A helyi
0.3.0 saját kliensével végzett 51 másodperces ciklus fizikai ki- és
bekapcsolását távirányító használata nélkül szintén megerősítette.
Ez 35 másodperces készenlétre vonatkozó eredmény; többórás készenlét,
áramtalanítás, más router vagy más firmware viselkedése nincs igazolva.
A hálózati ébresztés a HA tényleges hálózati elérésétől is függ.

A 0.3.0 HA-telepítését és a konfiguráció megadását a projektgazda végezheti;
az asszisztens ezeket külön engedély nélkül nem végzi el.
A kiadási licenc még nincs kijelölve; a repó jelenleg nem ad külön
újrafelhasználási licencet. Részletek: [kapcsolási mérési jegyzet](docs/POWER.md).
