<p align="center">
  <img src="https://raw.githubusercontent.com/kahel-soft/tuya-lamp-local/main/brand/logo.png" width="160" alt="Tuya Local Direct Logo">
</p>

<p align="center">
  <a href="#-tuya-local-direct-for-home-assistant-english"><strong>🇬🇧 English</strong></a> &nbsp;|&nbsp; 
  <a href="#-tuya-local-direct-für-home-assistant-deutsch"><strong>🇩🇪 Deutsch</strong></a>
</p>

<p align="center">
  <a href="https://github.com/kahel-soft/tuya-lamp-local/releases"><img src="https://img.shields.io/github/v/release/kahel-soft/tuya-lamp-local?style=flat-square&color=blue" alt="Latest Release"></a>
  <a href="https://hacs.xyz"><img src="https://img.shields.io/badge/HACS-Custom-orange.svg?style=flat-square" alt="HACS Custom Repository"></a>
  <a href="https://www.home-assistant.io"><img src="https://img.shields.io/badge/Home%20Assistant-2024.1+-blue.svg?style=flat-square" alt="Home Assistant Compatibility"></a>
  <a href="https://github.com/kahel-soft/tuya-lamp-local/blob/main/LICENSE"><img src="https://img.shields.io/github/license/kahel-soft/tuya-lamp-local?style=flat-square" alt="License"></a>
</p>

---

# 🇬🇧 Tuya Local Direct for Home Assistant (English)

<p align="center">
  <strong>100% local, latency-free control for Tuya Wi-Fi lights, multi-channel floor lamps (main light + base), and smart sockets/power strips.</strong><br>
  <em>Zero cloud dependency, no bridge required, zero latency – optimized for Home Assistant Green & Home Assistant OS (HOAS).</em>
</p>

## 🌟 Key Features

* **100% Local LAN Control with Real-Time Local Push (`local_push`):** Direct communication via TCP port 6668 in your local Wi-Fi with persistent heartbeat & non-blocking push receive loop. Instant updates when toggled physically, plus optional `poll_only` fallback per device. Operates completely independently from the Tuya Cloud — works even during full internet outages.
* **SmartLife / Tuya App QR-Code Setup (No Developer Account Required):**
  * Scan a QR code directly inside the Home Assistant setup wizard using the SmartLife/Tuya app to import all devices, `local_key`s, and DP datamodels (`min`/`max`/`scale`) automatically.
  * The temporary cloud session is discarded immediately after import — runtime control remains 100% local.
* **Multi-Fixture Floor Lamps, Dual-Channel Lights & Effects:**
  * Automatic detection and independent control for multi-light fixtures (e.g. floor lamps with **Main Uplight** and **Base/Sockel Ambient Light**).
  * Main light and Base/Auxiliary light are created as **separate Home Assistant entities** (`Main Light` and `Base Light`).
  * Full support for dedicated **White Mode** (`ColorMode.WHITE`), Color Mode (`ColorMode.HS` / `ColorMode.RGB`), and **Scenes / Effects & Music Mode** (`LightEntityFeature.EFFECT`).
* **Smart Sockets, Multi-Outlet Power Strips & Energy Monitoring (`switch` + `sensor`):**
  * Plugs and power strips (categories `cz`, `pc`) are automatically recognized and registered as **`switch` with device class `outlet`** — not misidentified as lights!
  * **Automatic Energy Monitoring Sensors:** Detects Power (W, DP 19), Voltage (V, DP 20), Current (mA, DP 18), and Energy (kWh, DP 17) as native Home Assistant Energy-Dashboard-compatible sensors with automatic `updatedps` refresh.
  * **Multi-Outlet Strips (`pc`):** Each outlet (`Socket 1`, `Socket 2`, `USB`) is registered as a separate switch entity under a unified device.
* **Automatic Config Entities & State Restore (`select`, `switch`, `RestoreEntity`):**
  * Automatically exposes device configuration entities when reported (e.g. Power-On Behavior `relay_status`, Status LED `light_mode`, Child Lock `child_lock`, Do-Not-Disturb `do_not_disturb`).
* **Conservative Auto-DHCP IP Recovery & Zombie Recovery:**
  * If a device goes offline repeatedly after a router DHCP lease change, an active LAN discovery probe (including UDP port 7000 for v3.4/3.5 devices) verifies the new IP with the stored `local_key` and updates the host automatically.
* **Diagnostics & Raw DP Services:**
  * Built-in Home Assistant **Diagnostics** download (with automatic redaction of `local_key`, `device_id`, and `host`) and services (`tuya_lamp_local.set_dp`, `send_dps`, `rescan_device`).
* **Broad Protocol Support:**
  * Tuya protocols **3.1, 3.2, 3.3, 3.4, 3.5** plus explicit `device22` variants (**3.22, 3.42, 3.52**).

---

## 📦 Installation via HACS

Install as a **custom repository** in HACS:

1. Open **HACS** in Home Assistant.
2. Click the three dots in the top-right corner $\rightarrow$ **Custom repositories**.
3. Enter:
   * **Repository:** `https://github.com/kahel-soft/tuya-lamp-local`
   * **Category:** `Integration`
4. Click **Add**.
5. Search for **Tuya Local Direct**, click on it, and select **Download**.
6. Restart Home Assistant (**Developer Tools $\rightarrow$ Restart**).

---

## ⚙️ Device Setup (Web UI)

Navigate in Home Assistant to **Settings $\rightarrow$ Devices & Services $\rightarrow$ Add Integration** and search for **Tuya Local Direct**.

```mermaid
flowchart TD
    Start["Add Integration: Tuya Local Direct"] --> Choice{"Select Setup Method"}
    Choice -->|"Previously Discovered"| Cached["Add Discovered Devices (Persistent Cache)"]
    Choice -->|"Local Add-on Running"| Server["Tuya Local Key Add-on (Server URL)"]
    Choice -->|"Copy & Paste"| JSON["Paste Raw JSON (from Add-on)"]
    Choice -->|"Tuya Developer"| Cloud["Tuya IoT Developer Cloud"]
    Choice -->|"Direct Parameters"| Manual["Manual Setup (IP, ID, Key)"]

    Server --> Multi["Device List with [💡 Light] / [🔌 Socket]"]
    JSON --> Multi
    Cloud --> Multi
    Cached --> Multi

    Multi -->|Select Checkboxes| Import["1-Click Multi-Import / Connection Test"]
    Import --> Ready["Done: Entities Created as Light or Switch!"]
```

### Discovery Methods:
1. **Discovered Devices Cache (Fastest):** If you previously queried devices, unconfigured devices are cached locally. Select them via checkboxes and add them in bulk.
2. **Tuya Local Key Add-on (Server URL):** Automatically fetches all devices from the running add-on (`http://localhost:8000`).
3. **Paste Raw JSON:** Copy the Raw JSON export from your Tuya Local Key add-on and paste it directly. Local IPs are auto-resolved if not specified.
4. **Tuya IoT Developer Cloud:** Direct query using your iot.tuya.com developer credentials (Access ID, Access Secret, Region, Device ID).
5. **Manual Setup:** Directly enter IP address, Device ID, and 16-character Local Key.

---

## 🎛️ Options Flow & Device Customization

Click **Configure** on any device card in Home Assistant:

1. **Rescan Device Type, Outlets & Live DPs:** Live query that re-probes all active data points, detects newly available channels (e.g. base light), and updates entity states.
2. **Network & Connection Settings:** Update IP address (after DHCP changes), update Local Key, choose protocol version (`auto`, `3.3`, `3.4`, `3.5`, `3.1`), or change polling interval.
3. **Data Points & Value Ranges:** Fine-tune brightness ranges (e.g. 10–1000), color temperature limits (Kelvin ranges), color encoding, or secondary/auxiliary light DPs (power DP 102, brightness DP 103, color DP 105, mode DP 106).

---

## 🔌 Supported Device Types

| Device Type | Detection Criteria | HA Platform | Features |
| :--- | :---: | :---: | :--- |
| **Smart Plug / Single Socket** | `cz`, standard socket DPs | `switch` (`outlet`) | Power switching, voltage protection, socket icon |
| **Power Strip (Multi-Outlet)** | `pc`, multiple switch DPs (1..7) | `switch` (`outlet`) | Individual switches (`Socket 1`, `Socket 2`, `USB`) |
| **Smart Wall Switch / Relay** | `kg`, `wk`, `dlq` | `switch` (`switch`) | On/Off relay switching |
| **Standard Dimmable Light** | DP 20/22 or DP 1/3 | `light` | On/Off, Brightness dimming (1–255) |
| **CCT Tunable White Light** | DP 20/22/23 or DP 1/3/4 | `light` | Dimming, Kelvin adjustment (Warm to Cold) |
| **RGB / RGBCW Color Light** | DP 20/22/23/24 or DP 1/3/4/5 | `light` | Dimming, Kelvin, Hue/Saturation, RGB color wheel |
| **Multi-Light Floor Lamp** | DP 101 / 102 / 103 / 105 | `light` (2 entities) | Independent control of **Main Light** and **Base/Sockel** |

---
---

# 🇩🇪 Tuya Local Direct für Home Assistant (Deutsch)

<p align="center">
  <strong>100 % lokale, latenzfreie Steuerung von Tuya Wi-Fi Lampen, Multi-Lichtquellen (z. B. Stehlampen mit Sockel) und smarten Steckdosen.</strong><br>
  <em>Keine Cloud-Abhängigkeit, kein Bridge-Zwang, keine Latenz – optimiert für Home Assistant Green & Home Assistant OS (HOAS).</em>
</p>

## 🌟 Highlights & Funktionen

* **100 % Lokale Steuerung mit Echtzeit Local Push (`local_push`):** Direkte Kommunikation über TCP Port 6668 mit persistentem Heartbeat und Push-Empfang – sofortige Status-Updates auch beim Schalten am physischen Taster (inkl. optionalem `poll_only`-Modus pro Gerät). Funktioniert dauerhaft autark ohne Internet.
* **SmartLife / Tuya App QR-Code-Einrichtung (ohne Developer-Account):**
  * Einfach im Einrichtungsassistenten per SmartLife-/Tuya-App einen QR-Code scannen – alle Geräte, `local_key`s und DP-Datenmodelle (`min`/`max`/`scale`) werden automatisch geladen.
  * Der temporäre Cloud-Token wird sofort wieder verworfen – der Betrieb bleibt zu 100 % lokal.
* **Multi-Lichtquellen (Dual-Channel) & Szenen-Effekte:**
  * Automatische Erkennung und unabhängige Steuerung von Stehlampen mit **Hauptlicht** und **Sockel/Base-Beleuchtung**.
  * Echter Weißmodus (`ColorMode.WHITE`), Farbmodus (`ColorMode.HS` / `ColorMode.RGB`) sowie **Szenen / Effekte & Musikmodus** (`LightEntityFeature.EFFECT`) für beide Lichtquellen.
* **Smarte Steckdosen, Mehrfachleisten & Strommessung (`switch` + `sensor`):**
  * Steckdosen und Mehrfachleisten (`cz`, `pc`) werden automatisch als `switch` (`outlet`) angelegt – inklusive separater Entitäten pro Steckdose (`Steckdose 1`, `Steckdose 2`, `USB`).
  * **Automatische Strommessungs-Sensoren:** Erkennt Leistung (W, DP 19), Spannung (V, DP 20), Strom (mA, DP 18) und Energie (kWh, DP 17) automatisch als Energy-Dashboard-kompatible Sensoren inkl. `updatedps`-Refresh.
* **Automatische Konfigurations-Entitäten & State-Restore (`select`, `switch`):**
  * Legt erkannte Zusatzfunktionen als `EntityCategory.CONFIG` an (z. B. Einschaltverhalten `relay_status`, Status-LED `light_mode`, Kindersicherung `child_lock`, Nicht stören `do_not_disturb`).
* **Konservative Auto-DHCP-IP-Recovery & Zombie-Recovery:**
  * Ändert sich die IP-Adresse eines Geräts nach einem Router-Neustart, sucht die aktive LAN-Discovery (inkl. UDP Port 7000 für v3.4/3.5) nach 3 Fehlversuchen automatisch die neue IP, verifiziert sie per `local_key` und aktualisiert die Konfiguration.
* **Diagnose & Services:**
  * Home Assistant **Diagnose-Download** (mit automatischer Maskierung von `local_key`, `device_id`, `host`) sowie Services `tuya_lamp_local.set_dp`, `send_dps` und `rescan_device`.
* **Breite Protokoll-Unterstützung:**
  * Tuya-Protokollversionen **3.1, 3.2, 3.3, 3.4, 3.5** sowie explizite `device22`-Varianten (**3.22, 3.42, 3.52**).

---

## 📦 Installation über HACS

Die Integration kann als **benutzerdefiniertes Repository** in HACS installiert werden:

1. Öffne **HACS** in Home Assistant.
2. Klicke oben rechts auf das Drei-Punkte-Menü $\rightarrow$ **Benutzerdefinierte Repositories**.
3. Trage folgende Daten ein:
   * **Repository:** `https://github.com/kahel-soft/tuya-lamp-local`
   * **Typ:** `Integration`
4. Klicke auf **Hinzufügen**.
5. Suche nach **Tuya Local Direct**, klicke darauf und wähle **Herunterladen**.
6. Starte Home Assistant neu (**Entwicklerwerkzeuge $\rightarrow$ Neu starten**).

---

## ⚙️ Geräte einbinden (Webinterface)

Navigiere in Home Assistant zu **Einstellungen $\rightarrow$ Geräte & Dienste $\rightarrow$ Integration hinzufügen** und suche nach **Tuya Local Direct**.

Wähle deine bevorzugte Einrichtungsmethode:
* **Gefundene Geräte hinzufügen (Cache):** Schnellauswahl bereits abgefragter Geräte ohne neue Abfrage.
* **SmartLife / Tuya App (QR-Code):** Empfohlene Methode – QR-Code mit der App scannen (kein Developer-Account nötig, Token wird nach dem Import verworfen).
* **Tuya Local Key Add-on (Server-URL):** Direkter Abruf über `http://localhost:8000`.
* **Raw JSON einfügen:** Kopierten JSON-Text aus dem Add-on einfügen (lokale IP wird automatisch ermittelt).
* **Tuya IoT Developer Cloud:** Direkte Abfrage über iot.tuya.com Zugangsdaten.
* **Manuelle Einrichtung:** Direkteingabe von IP, Device ID und Local Key.

---

## 🎛️ Konfiguration & Nachträgliche Anpassung (Options Flow)

Über **Konfigurieren** auf der Gerätekarte stehen folgende Funktionen bereit:
1. **Gerätetyp, Steckdosen, Sensoren & Live-DPs neu scannen:** Führt eine Live-Abfrage im WLAN durch und registriert neu gefundene Kanäle (z. B. Sockel-Licht oder Energiesensoren) sofort.
2. **Netzwerk & Verbindung:** IP-Adresse, Local Key, Protokollversion (`auto`, `3.3`, `3.4`, `3.5`, `3.1`, `3.2`, `3.22`, `3.42`, `3.52`), Local-Push / `poll_only`-Modus, Abfrageintervall und Reset-DPs (Zombie-Recovery) bearbeiten.
3. **Datenpunkte & Grenzwerte:** Manuelle DP-Zuweisung, Dimm- und Kelvin-Grenzwerte, Farb-Codierung, Szenen-DPs (25/107), Sockel-Licht DPs (102–107) und Sensor-Skalierungen (W, V, mA, kWh).

---

## 🧪 Vorab-Schnelltest direkt am PC (Optional)

Falls du Zugangsdaten und Verbindung vorab direkt vom Computer ohne Home Assistant prüfen möchtest:

```bash
python test_lamp.py
```

Das Skript fragt IP, ID und Key ab, testet automatisch die Protokollversionen (3.3 / 3.4 / 3.5), schlüsselt alle Live-DPs auf, meldet gefundene Lichtquellen oder Steckdosen und bietet einen kurzen Schalttest.

---

## 📁 Dateistruktur

```
custom_components/tuya_lamp_local/
├── __init__.py           # Setup, Lifecycle (light, switch, sensor, select) & Services
├── manifest.json         # Metadaten, PyPI-Abhängigkeiten (tinytuya, tuya-device-sharing-sdk) & v2.0.0
├── const.py              # DP-Definitionen, Szenen-Presets, Farbraum-Konverter & Protokoll-Parser
├── coordinator.py        # Hybrid Local-Push Coordinator (Socket-Lock, Coalescing, Auto-Detection)
├── cloud_qr.py           # Temporärer SmartLife/Tuya QR-Code-Login & Datenmodell-Import
├── discovery.py          # Konservative Auto-DHCP-IP-Recovery (UDP Port 7000 + Verifikation)
├── light.py              # Light-Plattform (Hauptlicht & Sockel, Weiß-/Farbmodus, Effekte, Restore)
├── switch.py             # Switch-Plattform (Steckdosen, Leisten, Config-Switches & Restore)
├── sensor.py             # Sensor-Plattform (Leistung W, Spannung V, Strom mA, Energie kWh)
├── select.py             # Select-Plattform (Einschaltverhalten relay_status, Status-LED light_mode)
├── number.py             # Number-Plattform (Hardware-Countdown-Timer in Sekunden)
├── diagnostics.py        # Home Assistant Diagnose-Export mit automatischer Redaction
├── services.yaml         # HA-Services (set_dp, send_dps, rescan_device)
├── icons.json            # MDI-Icon-Definitionen
├── config_flow.py        # UI-Assistent (QR-Login, Cache, Add-on, JSON, Cloud, Multi-Select, Options)
├── strings.json          # Basistexte (Englisch)
├── brand/                # Brand Icons (icon.png, logo.png)
└── translations/
    ├── de.json           # Deutsche Übersetzung
    └── en.json           # Englische Übersetzung
```

---

## 📄 Lizenz

Dieses Projekt steht unter der [MIT Lizenz](LICENSE).
