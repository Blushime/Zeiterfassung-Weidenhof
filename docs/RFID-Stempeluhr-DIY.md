# DIY-Stempeluhr: Raspberry Pi + RFID (13,56 MHz) — Aufbauanleitung

**Ziel:** Eigenes Stempeluhr-Terminal für die Zeiterfassung-Weidenhof-App. Mitarbeiter halten eine
RFID-Karte dran → der Pi liest die Chip-ID per WLAN → bucht direkt per HTTP in die Web-App
(`quelle="stempeluhr"`, `origin="RFID/<UID>"`). **Kein Datei-Export/Import nötig.**

> Stand: Dezember 2026, Preise ca. inkl. MwSt. Amazon-/AliExpress-Angebote wechseln häufig —
> bei BerryBase/Reichelt gibt es die Teile dauerhaft zum Listenpreis.

## 1. Einkaufsliste (Kaufempfehlungen)

| # | Teil | Empfohlen | Preis ca. | Wo |
|---|------|-----------|-----------|-----|
| 1 | **Raspberry Pi Zero 2 W** (WLAN/BT integriert, 512 MB RAM) | Zero 2 **WH** (GPIO-Leiste schon verlötet, spart Löten) | ~21–24 € | berrybase.de (`raspberry-pi-zero-2-wh`), reichelt.de |
| 2 | **Starter-Kit** (SD-Karte + Micro-USB-Netzteil 5 V/2 A + Gehäuse + Kabel) — *einfacher als einzeln* | „Zero 2 W Full Starter Kit" | ~54 € | berrybase.de |
| 3 | **RFID-Leser RC522** (13,56 MHz, MIFARE Classic S50) als Kit mit Karten + Schlüsselanhängern | z. B. „HiLetgo/SunFounder RC522 Kit" (Modul + 2 S50-Karten + 1 Fob) | ~4–8 € | amazon.de, aliexpress.com |
| 4 | *Alternative mit mehr Reichweite/echter NFC:* **PN532-Modul V3** (I2C/SPI/UART) | HiLetgo PN532 Kit | ~8–12 € | amazon.de |
| 5 | **microSD 32 GB** (Class 10) — nur wenn nicht im Kit | SanDisk Ultra | ~6–8 € | überall |
| 6 | **USB-Micro-Netzteil 5 V / mind. 2 A** — nur wenn nicht im Kit | offizielles Raspberry-Netzteil | ~8–10 € | berrybase.de |
| 7 | *Optional:* **3,5" Touch-Display 480×320** (steckt direkt auf die GPIO-Leiste) | Waveshare „3.5inch RPi LCD (A)" / iUniker / Hosyond 3.5" | ~16–30 € | amazon.de, waveshare.com |
| 8 | *Optional:* Summer + 2 LEDs (grün/rot) + Gehäuse mit Ausschnitt | Standard-Bauteile | ~3–5 € | reichelt.de |
| 9 | **RFID-Karten MIFARE Classic S50**, 1 pro Mitarbeiter + Reserve | 10er-Pack | ~10–15 € (1–1,50 €/Stk.) | amazon.de, aliexpress.com |
| 10 | *Empfohlen bei Offline-Betrieb:* **RTC-Modul DS3231 mit Batterie** (Uhr läuft auch ohne Strom/NTP weiter) | DS3231-Modul | ~4–6 € | amazon.de, aliexpress.com |

**Gesamtkosten:**
- **Minimal (ohne Display, mit Starter-Kit):** ~55–65 € einmalig
- **Mit 3,5" Touchscreen:** ~75–95 € einmalig
- **Laufende Kosten: 0 €** (kein Abo, kein Cloud-Account; Strom ~2–4 €/Jahr)

> Achtung: RC522 ist ein **3,3-V-Bauteil** — nie mit 5 V am Pi betreiben (Pin VCC = 3,3 V).
> Reichweite realistisch 2–5 cm. 125-kHz-Reader (RDM6300) lesen KEINE 13,56-MHz-Karten!

## 1b. Bezug aus Deutschland/EU (statt Direktimport China)

Wenn du **keinen Direktversand aus China** willst, sondern deutsche Händler mit Gewährleistung/Rechnung
und echten EU-Herstellern:

| Teil | Empfehlung | Preis ca. | Shop |
|------|-----------|-----------|------|
| RC522-Modul-Kit (MIFARE S50, inkl. Karte + Schlüsselanhänger) | **Joy-IT SBC-RFID-RC522 Set** (NXP MFRC522, SPI, inkl. Karte+Fob) | **~6,90 €** | [conrad.de](https://www.conrad.de/de/p/joy-it-sbc-rfid-rc522-rfid-set-1-st-1503746.html) |
| RC522-Set + 5 RFID-Karten extra | **Joy-IT RFID-Set** bei Reichelt | ~7–10 € | [reichelt.de](https://www.reichelt.de) (Suche „RC522 RFID-Set Joy-IT") |
| RC522-Kit (BerryBase-Eigenmarke) | BerryBase RFID-Kit RC522 | ~6–9 € | [berrybase.de](https://www.berrybase.de) |
| GY-RC522 Transponder-Kit | Makershop.de (deutscher Shop, Versand aus DE) | ~7–9 € | [makershop.de](https://www.makershop.de) |
| **USB-Reader „Made in Germany"** (kein GPIO nötig, Pi per USB) | **Elatec TWN4 MultiTech 2** (Puchheim b. München, MIFARE/NFC/125 kHz, USB-HID/COM) | **~170–210 €** | [falke-kassen.com](https://www.falke-kassen.com/TWN4-Multitech) (183,86 € inkl. MwSt.), [elatec-shop.de](https://www.elatec-shop.de) |
| Industrie-Reader (Zugangs­systeme) | **FEIG Electronic** (Wetterau, DE) ID ISC/PR101 etc. | ab ~150 € | feig.de / Fachhändler |
| RFID-Karten MIFARE S50 (10er) | deutsche Karten-Shops (primacards, youcard24, karley) | ~10–15 € | [primacards.de](https://www.primacards.de), [youcard24.de](https://www.youcard24.de) |
| Pi Zero 2 WH + Starter-Kit | BerryBase / Reichelt (Versand aus DE) | ~24 € / ~54 € | berrybase.de, reichelt.de |

> Hinweis: Joy-IT/BerryBase-Bauteile werden zwar in Asien gefertigt, aber von **deutschen Händlern mit
> 2 Jahren Gewährleistung, Rechnung und Support** verkauft — kein AliExpress-Direktversand.
> Wer „Made in Germany" will: **Elatec TWN4** (~184 €) als USB-Reader — der Pi liest die UID dann einfach
> per USB (HID-Tastatur-Emulation oder COM-Port), ohne Löten.

## 2. Verdrahtung (RC522 → Pi Zero, SPI)

| RC522 | Pi Zero 2 W (GPIO, BCM) |
|-------|--------------------------|
| SDA   | GPIO8  (CE0, Pin 24)    |
| SCK   | GPIO11 (Pin 23)         |
| MOSI  | GPIO10 (Pin 19)         |
| MISO  | GPIO9  (Pin 21)         |
| IRQ   | nicht anschließen       |
| GND   | GND (Pin 6/9/…)         |
| RST   | GPIO25 (Pin 22)         |
| 3.3V  | 3V3 (Pin 1) — **nicht 5 V!** |

Display (Waveshare 3.5" (A)/(G)): steckt komplett auf die 40-polige GPIO-Leiste (SPI + eigene Pins).

## 3. Software auf dem Pi (Skizze)

1. **Pi OS Lite** per Raspberry Pi Imager auf die SD-Karte flashen; WLAN-Zugangsdaten in
   `wpa_supplicant.conf` bzw. per Imager vorkonfigurieren; SSH aktivieren.
2. SPI aktivieren: `sudo raspi-config` → Interface Options → SPI → Enable.
3. Pakete: `sudo apt install python3-pip python3-venv`; `pip install mfrc522 requests` (bzw. PN532-Lib).
4. Uhrzeit automatisch holen lassen (wichtig fürs BAG — „verlässlich"): `timedatectl set-ntp true`
   (default an; prüfen mit `timedatectl status` → „System clock synchronized: yes").
5. Kleines Python-Skript (läuft als systemd-Service): liest UID, `POST https://<server>/api/rfid`
   mit `{"uid": ..., "secret": ...}` → App legt Buchung an (Start/Stop-Wechsel) mit Quelle
   `stempeluhr`, Origin `RFID/<uid>`; Pausenregel wird serverseitig automatisch angewendet.
   Auf dem Display/Summer: „Kommen 08:00“ / „Gehen 17:00“ anzeigen.
6. **RFID-UID ↔ Mitarbeiter zuordnen:** in der App pro Mitarbeiter das Feld `rfid_uid` pflegen
   (Admin → Mitarbeiter). Die App bucht dann automatisch für den richtigen User.

> Der Server-Endpunkt (`POST /api/rfid` mit Secret + UID→User-Mapping + Kommen/Gehen-Logik)
> liefern wir als eigenes PR, sobald du „go" sagst.

## 3b. Offline-Betrieb (Internet fällt aus)

Ja — das Terminal arbeitet **offline weiter** und puffert die Stempelungen, bis der Server wieder erreichbar ist:

1. **Lokale Queue auf dem Pi** (SQLite-Datei oder JSON): jeder RFID-Scan wird sofort mit **Scan-Zeitpunkt** (Pi-Uhr) in die Queue geschrieben — auch wenn der Server nicht antwortet.
2. **Retry mit Backoff:** alle 30–60 s erneut versuchen; bei Erfolg die Queue **in alter Reihenfolge** an die App senden.
3. **Zeitstempel vom Client zählt:** die App bucht mit dem **Scan-Zeitpunkt**, nicht mit der Empfangszeit — die Zeiten bleiben korrekt, auch bei stundenlangem Ausfall.
4. **Pi-Uhr ohne Internet:** NTP braucht Netz. Empfehlung: **RTC-Modul DS3231 mit Batterie (~4–6 €)** dazu kaufen — dann läuft die Uhr auch bei Stromausfall/Neustart weiter (sonst: nach Reboot ohne NTP falsch). Kurze Ausfälle (<1 h) ohne RTC meist unkritisch.
5. **Nur das Terminal braucht kein Internet** — die Web-App selbst läuft lokal im LAN ohnehin weiter (Mitarbeiter buchen im Büro-Netz per Browser). Erst der Zugriff von außen (VPS/Domain) braucht Internet.
6. Nach dem Wiederverbinden siehst du im Admin-Bereich die Buchungen mit `quelle="stempeluhr"`, `origin="RFID/<uid>"` — wie gewohnt prüf-/löschbar.

> Wird in PR zum Server-Endpunkt (`/api/rfid`) direkt mitgebaut: Queue, Retry, clientseitiger Zeitstempel.

## 4. Was die App schon kann (ohne Extra-Code)

- Buchungen landen als normale `stempeluhr`-Einträge → Pausenregel, Import-Historie,
  Admin-Ansicht (Pause-Spalte/Summe), PDF — alles wie gewohnt.
- Mitarbeiter sehen ihre Zeiten in der Web-App (Login) → BAG „zugänglich" erfüllt.
- Änderungen nur durch Admin/Chef, gesperrte Monate geschützt.

## 5. Rechtliches (Deutschland, BAG-Urteil 13.09.2022, 1 ABR 22/21)

Pflicht: Arbeitszeit **elektronisch** erfassen, System muss **objektiv, verlässlich, zugänglich** sein.

- ✅ elektronisch: Buchung landet automatisch in der zentralen Datenbank
- ✅ verlässlich: Uhr per NTP synchron (nicht manuell stellbar), Buchungen nachträglich nur als Admin änderbar
- ✅ zugänglich: Mitarbeiter sehen Zeiten jederzeit online + PDF; Aufbewahrung ≥ 2 Jahre (DB + Backup)
- ⚠️ manipulationssicher: DIY-Gerät ist nicht versiegelt — dokumentieren, wer Admin-Rechte hat;
  für kleinen Betrieb üblich und ausreichend. (Kein Anwaltsrat — bei Betriebsrat/Audit ggf. prüfen.)
- ⚠️ DSGVO: RFID-UIDs sind personenbezogene Daten → App nur mit Login (ist so), Backups verschlüsseln,
  UID beim Austritt entfernen (Mitarbeiter deaktivieren/löschen).

## 6. Aufwand & Entscheidungshilfe

- Aufbau mit Starter-Kit + RC522 + Display: ca. **1,5–2 h** (Flashen, Verkabeln, Skript deployen).
- Kosten einmalig ~55–95 €, danach 0 €.
- Alternative „fertig kaufen": ZKTeco K40 Pro ~150–200 € (standalone, WLAN, Excel-Export, dann Import in die App).

**Tipp:** Wenn du willst, baue ich zuerst den Server-Endpunkt + das Pi-Skript als PR —
dann brauchst du nur noch die Hardware aus dieser Liste.
