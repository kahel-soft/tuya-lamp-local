# Tuya Local Direct

<p align="center">
  <a href="#-english"><strong>🇬🇧 English</strong></a> &nbsp;|&nbsp; 
  <a href="#-deutsch"><strong>🇩🇪 Deutsch</strong></a>
</p>

---

# 🇬🇧 English

**100% local, latency-free control for Tuya Wi-Fi lights, multi-channel floor lamps (main light + base), and smart sockets/power strips.**  
*Zero cloud dependency, no bridge required, zero latency – optimized for Home Assistant Green & Home Assistant OS (HOAS).*

## 🌟 Key Features & Highlights

* **100% Local LAN Control with Real-Time Local Push (`local_push`):** Direct TCP port 6668 communication with persistent heartbeat & non-blocking push receive loop (plus optional `poll_only` mode per device). Works completely offline without the Tuya Cloud.
* **SmartLife / Tuya App QR-Code Setup:** Import all devices, `local_key`s, and DP datamodels via QR code without a Tuya Developer account (temporary session discarded immediately after import).
* **Multi-Fixture Floor Lamps, Dual-Channel Lights & Effects:** Automatic detection for **Main Light** and **Base/Sockel**, dedicated `ColorMode.WHITE`, HS/RGB colors, and **Scenes / Effects & Music Mode** (`LightEntityFeature.EFFECT`).
* **Smart Sockets, Multi-Outlet Power Strips & Energy Monitoring (`switch` + `sensor`):** Automatic `outlet` switches plus native Energy-Dashboard-ready sensors for **Power (W)**, **Voltage (V)**, **Current (mA)**, and **Energy (kWh)** with automatic `updatedps` refresh.
* **Config Entities, Auto-DHCP IP Recovery, Diagnostics & Services:** Automatic `relay_status` / `light_mode` / `child_lock` / `do_not_disturb` config entities, verified DHCP IP recovery (UDP port 7000), redacted Diagnostics download, and `set_dp` / `send_dps` / `rescan_device` services.
* **Broad Protocol Support:** Tuya protocols **3.1, 3.2, 3.3, 3.4, 3.5** plus explicit `device22` variants (**3.22, 3.42, 3.52**).

## 🔌 Supported Device Types

| Device Type | Detection | Home Assistant Platform | Features |
| :--- | :---: | :---: | :--- |
| **Smart Socket / Plug** | `cz`, Socket DPs | `switch` (`outlet`) | On/Off, Relay protection with power monitoring |
| **Multi-Outlet Power Strip** | `pc`, Multi DPs (1..7) | `switch` (`outlet`) | Independent switches (`Socket 1`, `Socket 2`, `USB`) |
| **Wall Switch / In-Wall Relay** | `kg`, `wk`, `dlq` | `switch` (`switch`) | Relay On/Off control |
| **Simple Dimmer Light** | DP 20/22 or 1/3 | `light` | On/Off, Brightness (1–255) |
| **CCT Color Temperature Light** | DP 20/22/23 or 1/3/4 | `light` | Brightness, Kelvin temperature (Warm White to Cool White) |
| **RGB / RGBCW Light** | DP 20/22/23/24 or 1/3/4/5 | `light` | Brightness, Kelvin, Color picker (HS / RGB colors) |
| **Multi-Channel Floor Lamp** | DP 101 / 102 / 103 / 105 | `light` (2 entities) | Independent control of **Main Light** and **Base/Sockel** |

---

# 🇩🇪 Deutsch

**100 % lokale, latenzfreie Steuerung für Tuya Wi-Fi Lampen, Multi-Lichtquellen (z. B. Stehlampen mit Sockel) und smarte Steckdosen.**  
*Keine Cloud-Abhängigkeit, kein Bridge-Zwang, keine Latenz – optimiert für Home Assistant OS (HOAS) und Home Assistant Green.*

## 🌟 Highlights & Funktionen

* **100 % Lokale Steuerung mit Echtzeit Local Push (`local_push`):** Direkte TCP-Port-6668-Kommunikation mit persistentem Heartbeat und nicht-blockierendem Push-Empfang (inkl. optionalem `poll_only`-Modus pro Gerät). Funktioniert dauerhaft autark ohne Tuya-Cloud.
* **SmartLife / Tuya App QR-Code-Einrichtung:** Alle Geräte, `local_key`s und DP-Datenmodelle per QR-Code ohne Tuya-Developer-Account importieren (temporäre Sitzung wird sofort verworfen).
* **Multi-Lichtquellen (Dual-Channel) & Szenen-Effekte:** Automatische Erkennung für **Hauptlicht** und **Sockel/Base**, echter Weißmodus (`ColorMode.WHITE`), HS/RGB-Farben sowie **Szenen / Effekte & Musikmodus** (`LightEntityFeature.EFFECT`).
* **Smarte Steckdosen, Mehrfachleisten & Strommessung (`switch` + `sensor`):** Automatische `outlet`-Schalter sowie Energy-Dashboard-fähige Sensoren für **Leistung (W)**, **Spannung (V)**, **Strom (mA)** und **Energie (kWh)** inkl. automatischem `updatedps`-Refresh.
* **Config-Entitäten, Auto-DHCP-IP-Recovery, Diagnostics & Services:** Automatische Konfigurations-Entitäten (`relay_status`, `light_mode`, `child_lock`, `do_not_disturb`), verifizierte DHCP-IP-Recovery (UDP Port 7000), maskierter Diagnose-Download und `set_dp` / `send_dps` / `rescan_device` Services.
* **Breite Protokoll-Unterstützung:** Tuya-Protokollversionen **3.1, 3.2, 3.3, 3.4, 3.5** sowie explizite `device22`-Varianten (**3.22, 3.42, 3.52**).

## 🔌 Unterstützte Gerätetypen

| Gerätetyp | Erkennung | Home Assistant Plattform | Unterstützte Funktionen |
| :--- | :---: | :---: | :--- |
| **Smarte Steckdose / Zwischenstecker** | `cz`, Socket-DPs | `switch` (`outlet`) | Schalten (Ein/Aus), Spannungsschutz bei Strommessung |
| **Mehrfachsteckdosenleiste** | `pc`, Multi-DPs (1..7) | `switch` (`outlet`) | Unabhängige Schalter (`Steckdose 1`, `Steckdose 2`, `USB`) |
| **Smarte Wand- & Relaisschalter** | `kg`, `wk`, `dlq` | `switch` (`switch`) | Ein/Aus Relais-Steuerung |
| **Einfache Dimm-Lampe** | DP 20/22 bzw. 1/3 | `light` | Ein/Aus, Helligkeit (1–255) |
| **Farbtemperatur-Lampe (CCT)** | DP 20/22/23 bzw. 1/3/4 | `light` | Dimmen, Kelvin-Einstellung (Warmweiß bis Kaltweiß) |
| **RGB / RGBCW Farb-Lampe** | DP 20/22/23/24 bzw. 1/3/4/5 | `light` | Dimmen, Kelvin, Farbkreis (HS / RGB-Farben) |
| **Multi-Licht Stehleuchten (Dual-Channel)** | DP 101 / 102 / 103 / 105 | `light` (2 Entitäten) | Unabhängige Steuerung von **Hauptlicht** und **Sockel/Base** |
