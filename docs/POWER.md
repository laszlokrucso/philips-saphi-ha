# Be- és kikapcsolás – fejlesztési és mérési jegyzet

## Jogosultság és környezet

A projektgazda engedélyezte a be- és kikapcsolás fejlesztését és a kapcsolódó
rövid TV-próbákat. Az asszisztens a működő Home Assistant telepítését és
konfigurációját nem módosítja. A TV MAC- és IP-címe nem része a forráskódnak.

A helyi forrás 0.3.0 fejlesztői változat; a működő HA korábbi változata ettől
független. Hosszú stabilitási mérés helyett célzott funkciópróbák történnek.

## Az adott TV-n megfigyelt eredmények

1. A kézzel indított `GET /6/network/devices` sikeres. Az aktív Wi-Fi
   interfészen a `wake-on-lan` mező `Enabled`, az Ethernet interfészen
   `Disabled`. Ez képességjelzés, nem sikeres fizikai ébresztés bizonyítéka.
   A végpontot az integráció nem pollolja automatikusan.
2. `On` válasz után egyszeri `POST /6/input/key {"key":"Standby"}`:
   HTTP 200, ismert HTML OK nyugta. A következő olvasás `Standby`.
3. Egyetlen UDP magic packet az általános broadcast címre, 8 s várakozás,
   majd egyetlen powerstate GET: az 5 s határidőn belül nem jött válasz.
   Nincs automatikus ismétlés vagy további gombparancs. Több aktív hálózati
   adapter miatt az általános broadcast útvonala külön vizsgálandó.
4. A projektgazda távirányítóval visszakapcsolta a készüléket. Később az
   új kliens ismét `Standby` választ olvasott, ezért a tervezett következő
   kikapcsolási parancsot nem küldte el.
5. A projektgazda ekkor megerősítette: látható kép van, a TV be van kapcsolva,
   csak a lejátszás van megállítva. Ebből következően a `powerstate` ezen a
   példányon bizonyos helyzetben eltérhet a tényleges fizikai állapottól.
   A lejátszási szünetet nem tekintjük készenlétnek.
6. Láthatóan bekapcsolt TV mellett `POST /6/powerstate {"powerstate":"On"}`:
   HTTP 200, ismert HTML OK nyugta. Két másodperc után a GET `On` értéket ad.
   Ez egyelőre a jelentett állapot változását igazolja, nem egy készenléti
   készülék tényleges bekapcsolását.
7. Ezt követően egyszeri explicit `POST /6/powerstate
   {"powerstate":"Standby"}` HTTP 200 nyugtát kapott. A fizikai hatását
   a projektgazda megerősítette: a TV kikapcsolt.

## Következmények

- A JSON válasz és a HTTP nyugta nem elegendő a tényleges képernyőállapot
  igazolására. A konkrét firmware viselkedése elsőbbséget élvez a más
  modellekről származó tapasztalatokkal szemben.
- Automatikus `Standby` gombnyomás nem alapozható kizárólag egy `Standby`
  API-válaszra, ha közben a készüléken látható kép van. Egy friss, de hibás
  állapotból kiinduló toggle is rossz irányba kapcsolhat.
- A korábbi `Standby -> off` M2 értelmezés fizikai megbízhatóságát is
  felül kell vizsgálni; ezt az M0 olvasási próba nem fedte fel.
- A képernyőállapot korábbi ellentmondásai miatt a `screenstate` sem
  használható automatikus helyettesítő jelként.
- A toggle út helyett explicit célállapot-parancs szükséges. A későbbi
  sikeres fizikai ciklust és a végleges parancsutat alább rögzítettük.

## Előkészített helyi elemek

- Saját, egycsomagos UDP ébresztés; állítható MAC és helyi IPv4 célcím.
- HA beállítási felület magyar és angol szöveggel; mentéskor nincs TV-parancs.
- Az API alvása közben is használható külön ébresztőgomb.
- Beállított MAC mellett HA-újraindításkor is létrehozható az ébresztőgomb,
  ha a kezdeti HTTP próba hálózati elérhetetlenség miatt sikertelen.
- A kapcsolás a meglévő közös műveleti és HTTP zárolást használja, véges
  várakozással, eszközazonosító-ellenőrzéssel és automatikus POST-retry nélkül.

Ezek a helyi elemek önmagukban nem igazolják a TV ébreszthetőségét.

## Források

- [43PUS7805 kézikönyv, WoWLAN beállítás](https://www.manualslib.com/manual/2805732/Philips-43pus7805.html?page=48)
- [Másik SAPHI készülék kétlépcsős ébresztése](https://github.com/home-assistant/core/issues/198722)
- [Referencia-kliens powerstate POST megvalósítása](https://github.com/danielperna84/ha-philipsjs/blob/3.3.0/haphilipsjs/__init__.py)

## Végleges választott parancsút és sikeres ciklus

Az explicit Standby tényleges kikapcsolását a projektgazda megerősítette.
Az első explicit On próba eredménye nem értékelhető önálló fizikai ébresztésként,
mert közben a projektgazda a távirányítóval visszakapcsolta a TV-t.

A következő, előre egyeztetett automatikus ciklus már a 0.3.0 saját kliensével
futott, távirányító használata nélkül:

1. GET system, powerstate, audio/volume: sikeres, On.
2. Friss eszközazonosító-ellenőrzés után POST powerstate Standby.
3. Két másodperc múlva GET powerstate: Standby. Hangerőt ilyenkor nem olvas.
4. 35 másodperc várakozás készenlétben.
5. Egyetlen magic packet a TV megfelelő interfészére, a tényleges alhálózat
   célzott broadcast címén, UDP 9. Ezután 8 másodperc várakozás.
6. GET system: azonos eszköz. POST powerstate On.
7. Két másodperc múlva GET powerstate: On; GET audio/volume: sikeres.

Eredmény: 10/10 sikeres HTTP-kérés, egy UDP csomag, körülbelül 51 másodperc.
A projektgazda megerősítette: a TV magától kikapcsolt és visszakapcsolt.
Az API válasza és a fizikai megfigyelés ebben a ciklusban egyezett.

A kiadott útvonal nem használ input/key Standby parancsot. Az explicit
On/Standby kérést nem hagyja el pusztán a jelentett állapot egyezése miatt.
A media player `assumed_state`, mert a távirányítós változás fizikai állapotát
az API nem minden megfigyelt helyzetben követi helyesen. Az állapot kijelzése
jelentett adat, nem független képernyőérzékelés.

A helyi beállítási felületen a MAC és a broadcast cím menthető. A külön
Bekapcsolás gomb az API készenléti elérhetetlenségénél is használható;
beállított MAC mellett a TV alvása alatti HA-újraindítás is támogatott.
Mentéskor, setupkor, pollingkor és diagnosztikánál nincs automatikus írás.
A normál 60/120/300 másodperces HTTP backoffot az ébresztés sem kerüli meg.
A teljes explicit művelet legfeljebb 90 másodperc, a várakozási sor legfeljebb
nyolc hívó. Bizonytalan kapcsolás után 30 másodpercig újabb kapcsolást és
hangerőparancsot sem indítunk. POST vagy GET hiba esetén nincs automatikus retry.

A 35 másodperces készenlét sikerét nem terjesztjük ki többórás készenlétre,
áramtalanításra, más firmware-re vagy más hálózatra. A PC-ről sikeres célzott
broadcast a HA hálózatából is elérhető kell legyen. A 0.3.0 HA-telepítése és
ottani próbája a projektgazda következő lépése; az asszisztens nem telepített.
