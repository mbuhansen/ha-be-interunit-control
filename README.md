# BE Interunit Control

Home Assistant add-on that works with several battery packs, each run by its own
[Battery-Emulator](https://github.com/dalathegreat/Battery-Emulator), plus the controller emulator that joins them. It
uses the data each emulator publishes over MQTT. It was made for BMW i3 packs; other packs can be set to a
generic NMC or LFP profile. It has its own web UI (a panel in Home Assistant's sidebar) and
puts its main figures and buttons into Home Assistant as one device.

Status: first version, not yet run live.

## Goals

1. **Balancing need**: keep an eye on each pack and show when it needs a balancing.
2. **Usable capacity per pack**: work out the maximum usable kWh of each pack from its MQTT data.
3. **Capacity for Predbat**: give Predbat the total usable capacity of the packs that are
   available (in, balancing or waiting to come in), and show when a pack is out and its capacity is missing.
4. **Stored energy**: a sensor for the total energy in the packs. The packs' own BMS values
   drift, so this is counted from the energy charged in and taken out.

## How it works

- **Packs** are found on MQTT (`<emulator>/info`, `<emulator>/status`). An emulator reporting more than
  30 kWh, or publishing `/info_multi`, is taken as the controller; the role and name of each emulator can be
  changed in the web UI. Any number of packs works.
- **Fixed points**: the inverter's own stops. At its maximum SoC (100 %) or minimum SoC (5 %): the controller's SoC
  (the one the inverter sees) at the limit and its power under 150 W for 2 minutes. The packs follow the same
  voltage, so every pack that is in is set to full or to the minimum then. The cell voltages are no sign of full
  (they reach about 4.09 V on a charge to 90 % too) and only act as a safety net at the bottom.
- **Usable capacity** per pack is learned from the energy that actually went into or out of it between the two fixed
  points, either way, with any number of charges and pauses between, over days if need be. The highest counted value
  of the last 180 days that a second one confirms (within 3 %) is held, else the latest one. Until the first count
  the BMS's own energy at full is used: the median of the last 5 full charges where its SoC was 98 % or more
  and its remaining energy had followed the SoC. Before
  that the BMS estimate is shown as preliminary. A gap in the data over 10 minutes gives no count. A
  minimum raised to hold the battery, or in the cold, is never a fixed point: the counting just goes on.
- **Stored energy**: each pack's own DC power is integrated 1:1 (the charge and discharge losses are Predbat's, so
  they are not counted twice). Between the fixed points nothing else moves it, so a jump in the BMS's SoC never
  reaches Predbat. The pack's SoC is used once, as a first guess before the first fixed point, and a button in the
  settings sets the count to the BMS's figure by hand.
- **Cell monitor**: with "send all cell voltages" on in Battery-Emulator, every cell of every pack as bars, to see
  which cells and modules are out of line.
- **Per pack on the Balancing page** (and as switches in Home Assistant): *May balance automatically* (on by
  default; off keeps auto balancing from ever picking the pack) and *Balance at the next charge* (works with auto off
  too): once a charge stops (the controller under 150 W for 2 minutes after charging) with the controller's SoC at
  95 % or more, the marked pack goes to balance for the set hours, if no other pack balances and the others are in.
  It is cleared once started; below 95 % it waits for the next charge.
- **Charge taper near full** (switch, off by default): while charging, when one pack is ahead of the others (its SoC
  3 points above the lowest pack's) and its highest cell reaches 4.095 V, the inverter's charge rate
  (`number.plenticore_l_g3_set_charge_rate`) is lowered gently: first to 100 W below the charge power that flows, then
  100 W a minute while that cell is still at 4.095 V (held while it is below), never below 400 W per pack and never
  raised again, until the controller reports 100 % or the system discharges. Then the
  rate it had is written back, also after an add-on restart.
- **Check against the BMS**: the overview compares the stored energy above the inverter's minimum with the remaining
  energy the controller and each pack report. `sensor.be_interunit_control_bms_difference` (and one per pack) is the
  counted energy minus the BMS's SoC times the capacity, so it can be followed over time how far apart they are.
- **Predbat's scale**: Predbat counts its battery from 0 to `soc_max` with its reserve (5 %) inside `soc_kw`, where
  the inverter stops. So the sensors give it that scale: the capacity is the counted one / 0.95 and the stored energy
  is the counted energy above the minimum plus 5 % of that capacity. At the inverter's stop it shows Predbat's
  reserve, not 0. The energy above the minimum is an attribute and is shown in the app. If the controller scales its
  SoC from something else than 0 % (the setting *Controller SoC minimum*), the BMS's capacity and SoC are brought to
  that scale. Without a pack in, the figures are unknown, never 0.
- **Balancing need**: the cell delta measured near full (SoC > 90 %, current < 5 A, median over 10 minutes). One
  a day is kept, the one at the highest SoC; the delta just after a balancing counts too. *Watch* at 10 mV, *needed* at 15 mV (2 of the last 3), or after 90 days.
- **Balancing window**: the balancing time (8–24 hours, 12 by default) in which the other packs cover everything Predbat expects to take
  out, with 20 % margin. The prices come from Open Spot Forecast's `get_forecast` action (7 days; Predbat's rates
  if it gives nothing). The whole week is searched, because weekends are usually cheapest: the plan goes to the
  earliest window whose mean price is no more than 30 øre/kWh above the cheapest. Among those of that day, windows with
  fewer expensive half hours (above the 24-hour median + 10 %) and ending before an evening discharge are preferred.
  A pack that *needs* it is balanced within 7 days of first needing it, one on *watch* within 14 days. A window past
  Predbat's 48-hour forecast of the stored energy is provisional (estimated from the same clock time in that
  forecast) until the forecast reaches it, and is never started. The pack must be at 95 % or more.
  Only one pack balances at a time.
- **Rejoin assist**: the controller emulator joins packs itself (from a 1.8 V gap it runs a pre-join and discharges the
  highest pack down to 0.5 V), but it cannot change which pack is the main pack. When the DC bus is empty, as after
  its start-up, the controller closes the highest pack first. The assist uses that, and only while the system
  discharges: it PAUSEs the controller, waits 5 s so the inverter stops discharging, STOPs the controller (every
  contactor opens), waits until no pack carries current and RESUMEs the controller. The packs are never commanded.
  If the bus is not empty within 60 s, or a pack faults or the controller goes away, the controller is RESUMEd.
- **Auto balancing is off by default.** Then the pilot only shows its plan and logs what it would do.

## In Home Assistant

The add-on copies the companion integration into `custom_components/be_interunit_control` and announces itself.
After one restart of Home Assistant, "BE Interunit Control" shows as discovered under Devices & services.

| Entity | What |
|---|---|
| `sensor.be_interunit_control_stored_energy` | kWh in the packs that are available, in or not: for Predbat's `soc_kw` |
| `sensor.be_interunit_control_usable_capacity_online` | kWh capacity of the packs that are available: for Predbat's `soc_max` |
| `sensor.be_interunit_control_capacity_missing` | capacity of the packs that are out (offline or error) |
| `binary_sensor.be_interunit_control_pack_out` | a pack is out, or not in but still counted (attributes: which) |
| `switch.be_interunit_control_auto_balancing` | let the pilot start balancings and the rejoin assist itself |
| per pack | usable capacity, delta near full, balancing need, status, voltage gap, start/stop balancing |

The entity IDs follow Home Assistant's language when the integration is added: in Danish they read
`sensor.be_interunit_control_lagret_energi`, `..._brugbar_kapacitet_online` and so on.

Point Predbat at the new sensors only after comparing them with the inverter for a few days.

## Install

Add this repository under Settings → Add-ons → Add-on store → Repositories, install
"BE Interunit Control", start it, then restart Home Assistant once. It uses the Mosquitto broker add-on, or the broker set in the add-on's configuration.

Standalone Docker: see `docker/Dockerfile`.

## Development

```
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest                     # the add-on
python -m pytest tests_integration -o asyncio_mode=auto           # the companion integration in a test Home Assistant
```
