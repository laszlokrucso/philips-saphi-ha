# 0.4.0 – nyomógombok és távirányító

A változat 46 JointSpace nyomógombot tesz elérhetővé külön HA button
entitásként, a két explicit tápvezérlő gomb mellett. Egy remote entitás
ugyanezeket a neveket fogadja a remote.send_command műveletben.

## Gombnevek

- Navigáció: CursorUp, CursorDown, CursorLeft, CursorRight, Confirm, Back, Home.
- Menü: Options, Info, Find, Adjust, Viewmode, Source, WatchTV, Online.
- Számok: Digit0–Digit9, Dot.
- Színek: RedColour, GreenColour, YellowColour, BlueColour.
- Hangerő: VolumeUp, VolumeDown, Mute (némítás váltása).
- Csatorna: ChannelStepUp, ChannelStepDown.
- Lejátszás: PlayPause, Pause, Stop, Next, Previous, FastForward, Rewind, Record.
- Továbbiak: Teletext, Subtitle, AmbilightOnOff.

A Source a TV bemenetválasztó menüjének gombja, nem közvetlen HDMI-választás.
A Record a TV felvételgombja. A Mute és AmbilightOnOff váltógombok, explicit
gombnyomásra hatnak. A be-/kikapcsolás nem Standby billentyűt küld, hanem
a 0.3.0-ban igazolt On/Standby célállapot-parancsokat használja.

## Használat

A frissítés és HA-újraindítás után az eszköz vezérlői között megjelennek a
nyomógombok; bármelyik hozzáadható a saját műszerfalhoz. Az alábbi példában
a remote entitás nevét a saját HA-ban megjelenő névre kell cserélni:

```yaml
action: remote.send_command
target:
  entity_id: remote.sajat_tv_taviranyito
data:
  command:
    - Home
    - CursorDown
  num_repeats: 1
  delay_secs: 0.5
```

Legfeljebb 20 gombnyomás lehet egy hívásban, ismétlésekkel együtt;
num_repeats 1–5, delay_secs 0–5 másodperc. Hosszú nyomást és tanítást a
protokollút nem támogat; a hold_secs csak 0 lehet. Ismeretlen gomb vagy hibás
sorozat esetén a teljes hívást az első küldés előtt visszautasítja.
Minden gomb ugyanazon nyolcelemű parancssoron, műveleti záron és HTTP-kliensen
halad át, mint a hangerővezérlés. A kérésköz legalább 500 ms, POST-ismétlés
nincs. A sorozat egyes gombjai között más explicit művelet/polling is futhat;
egyetlen gombküldés és teljes pollingciklus továbbra sem keveredik.

## Ellenőrzés és korlátok

A neveket a JointSpace dokumentáció adja. A régi API-dokumentáció nem igazolja
önmagában minden gomb fizikai hatását ezen a SAPHI modellen. A hangerő és
tápvezérlés korábbi hardverpróbája megmarad; az új 44 gomb fizikai hatása
külön ellenőrizendő. HTTP 200 nyugta nem garantál látható műveletet, mert
például a csatornaváltás és lejátszásvezérlés az aktuális TV-bemenettől függ.

A fejlesztés során az új gombok nem futnak automatikusan a valódi TV-n.
Setup, polling, entitástulajdonság és diagnosztika továbbra sem küld gombot.
Az ismeretlen vagy régi Standby jelentés melletti hangerő/gombvezérléshez
először az explicit Bekapcsolás kérhető a jelentett állapot helyreállítására.

Források:

- https://jointspace.sourceforge.net/projectdata/documentation/jasonApi/1/doc/API-Method-input-key-POST.html
- https://contributors.home-assistant.io/core/entities/remote/
