# BE Interunit Control

Watches several packs run by Battery-Emulator over MQTT (made for BMW i3; generic NMC and LFP profiles too). It works out the usable capacity of each pack and counts the
stored energy. It also shows when a pack needs balancing and picks a window for it.

## Before you start

- Every emulator (packs and controller) must publish to one MQTT broker. The Mosquitto broker add-on is found on its
  own; for another broker, fill in `mqtt_host`, `mqtt_port`, `mqtt_user` and `mqtt_password` in the add-on's
  configuration.
- Predbat is optional. The balancing window uses the prices from the Open Spot Forecast integration (its
  `open_spot_forecast.get_forecast` action, 7 days ahead; `predbat.rates` when it gives nothing) and Predbat's
  forecast of the stored energy, `predbat.soc_kw_best`.

## First start

1. Start the add-on and open **BE Interunit** in the sidebar.
2. Under **Settings → Emulators**, check that each pack has the role *Pack*, the right name and the right battery
   type, and that the controller has the role *Controller*.
3. Restart Home Assistant once. **BE Interunit Control** then shows as discovered under Settings → Devices & services.
   Add it.

## Battery types

Each pack has a battery type (BMW i3 by default):

| | BMW i3 | Generic NMC | Generic LFP |
|---|---|---|---|
| Nominal capacity | 22.04 kWh | the emulator's `total_capacity` | the emulator's `total_capacity` |
| Full / empty at cell | 4.10 / 3.40 V | 4.10 / 3.40 V | 3.45 / 2.95 V |
| Valid cell readings | 2.5–4.3 V | 2.5–4.3 V | 2.0–3.7 V |
| Voltage-based SoC at rest | `bmwi3_soc_havrla` | – | – |
| Can be told to balance | yes | no | no |
| Sleeps while balancing | yes | no | no |

A type that cannot be told to balance still shows its delta, need and capacity. It gets no window and no start or
stop buttons. The watch and needed thresholds are the same for every type; for LFP they may need other values.

## Pages

- **Overview**: stored energy, capacity online and missing, the controller, and one card per pack. The stored energy is
  what can be taken out above the inverter's minimum, from the BMS-based figure; below it what the controller says is
  left (for the packs that are in; not shown while a pack is paused) and the app's own count. Each pack is compared
  with the remaining energy its own BMS reports.
- **Zoom** (Cells and Balancing): Ctrl + wheel over a chart, drag to move, double-click to reset; on a phone pinch
  and drag with one finger. The charts of a page zoom together.
- **Cells**: highest and lowest cell voltage, cell delta and SoC for the last 6–48 hours. Grey areas are periods when
  the pack slept (balancing). Its values are frozen then and are not used. The dots are the daily delta near full.
  **All** puts every pack in one chart each for SoC, highest cell and delta, to see which pack jumps. Click a name
  to hide or show its line (remembered in the browser). The controller's SoC, the one the inverter sees, is the
  dashed line in the SoC chart (kept from 0.10.0 on).
- **Cell monitor**: one bar per cell for each pack, drawn like Battery-Emulator's own cell monitor (from the lowest
  cell − 20 mV to the highest + 20 mV), above the pack's average in one colour and below it in the other, with a line
  between the 12-cell modules of a BMW i3. Average, highest and lowest cell, delta and spread on top; a table under
  it. It needs "send all cell voltages" turned on in Battery-Emulator's MQTT settings (`<topic>/spec_data`, once a
  minute). A BMW i3 does not send while it balances, so its last real values are shown, marked as frozen.
- **Balancing**: the auto switch, the plan and its window over the price forecast and Predbat's SoC forecast, and
  the running session. A window can be days ahead (prices are usually lowest at the weekend); one past Predbat's
  forecast of the stored energy (48 hours) is marked provisional: its stored energy is estimated from the same clock
  time in the forecast (≈) until the forecast reaches it, and it is never started. The plan shows its deadline.
  Also the rejoin state, the need per pack with buttons, and the history.
- **Settings**: thresholds and emulator roles.

### How fast a balancing works

The pack sleeps while it balances, so its delta cannot be followed during the balancing. The pilot measures it on
both sides instead:

- at the start: the median of the live delta over the 10 minutes before the pack fell asleep;
- at the end: the median over the first 10 minutes after it woke up, if it is still full and at rest.

The drop per hour is (start − end) / hours. It is kept in the balancing history. A sleep of at least 4 hours counts as
a balancing; a shorter one gets no rate, as the cells only settle.

- **When the end value is missing:** the start and end fall back to the daily delta at full before and after.
- **Done early:** an end at 5 mV or below means the pack was probably balanced before the time ran out. The rate is
  then a minimum.
- **Recommended time:** (delta at full − 5 mV) divided by the median rate of the last 3 balancings, kept within
  4–24 h. It is shown per pack. In Home Assistant it is the attribute `recommended_hours` of the pack's balancing
  need sensor. It is only a recommendation; the session length is still the setting.
- **Log**: what the pilot did and saw.

## Automatic balancing

It is off by default. When off, the pilot only shows the plan and logs "would start". When on, the pilot does this:

- It plans over the whole price forecast (7 days): a later window, often at the weekend, is waited for only when its
  mean price is at least 30 øre/kWh below the earliest good one. A pack that is *needed* is balanced within 7 days
  of first needing it, one on *watch* within 14 days of first watch; past that day, the best window of the next 24
  hours. The numbers are under **Settings → Balancing window**.
- It starts a balancing when the window opens and the pack is at least 95 % full.
- It stops the balancing after the set hours (12 by default).
- It stops early when the hour is expensive and the stored energy is down to the inverter's minimum.
- When a pack has waited 10 minutes to reconnect with a higher voltage than the others, it runs the rejoin assist: that
  pack is made the main pack, and the controller lets the others in with its pre-join. While the others charge they
  come up to it by themselves, so the assist waits until:
  - the system has discharged for 15 minutes, at least 300 W on average (charging above 150 W starts them over), and
  - Predbat's forecast shows no charge (more than 1 kWh up) starting within 3 hours, or the packs that are in would
    have less than 2 kWh above the inverter's minimum left when it starts. Without a fresh forecast this is skipped.

  With 2 kWh or less left in the packs that are in, it only takes that the system discharges at least 300 W. The page
  shows what the assist waits for. The button does not wait for any of this, only for the 300 W.

**Abort all** stops a balancing and the rejoin assist, and lets every pack in again (RESUME).

## Inverter

The inverter's own minimum and maximum SoC (5 % and 100 %, under **Settings → Energy counting**) are the fixed points
of the stored energy: when the inverter stops there, every pack that is in is set to its minimum or to full. They are
fixed on purpose. The inverter may raise its own minimum a little (5 to 6 %): a stop after discharging with the
controller's SoC at most 2 points above the minimum counts as one, and the energy is set to what that SoC (the lowest
in the stop, before it springs back up) holds above the minimum. A minimum raised further, to hold the battery, is
never taken as a stop; the counting just goes on. Each stop is logged with the stored energy before and after.

**Controller SoC minimum** (same place, 0 % by default) is the lower limit of the SoC scaling in the controller's
Battery-Emulator; use the same number, also when it is negative. To check it, compare the controller's real and scaled
SoC: with −5, a real 5 % shows as 9.52 %. The upper limit is taken to be 100 %, and the packs' own emulators are
taken to have no scaling. The overview uses it to take what lies below the inverter's minimum off the remaining energy
the controller and the packs report.

**Calibrate stored energy to the BMS** (under **Settings → Energy counting**) sets the count of every pack that is
online to the BMS's own figure, for when the packs' SoCs agree and the count has drifted. Counting goes on from there;
the learned capacity is not touched, as it only uses what was counted between the two fixed points. Best when the
battery has rested a while.

Under **Settings → Home Assistant sources** the inverter's battery power entity (Kostal: `sensor.<scb>_battery_power`)
can be set. It is only shown next to the packs' sum, as a check. Kostal counts discharging as positive, hence the
factor −1.

## Per pack: auto and the next charge

On the Balancing page each pack has two ticks, also switches on the pack's device in Home Assistant:

- **May balance automatically** (on by default). Off: auto balancing never picks the pack. Start balancing by hand
  still works.
- **Balance at the next charge** (off by default, works with auto off too). When a charge stops (the controller
  charged and then stays under 150 W for 2 minutes) and the controller's SoC, the one the inverter sees, is at the
  start level (95 %) or more, the pack goes to balance for the balancing hours. The pack's own BMS SoC is not used, as
  it may have drifted. The usual rules hold: one pack at a time and all others in; if not, it waits for the next
  charge. The tick is cleared once the balancing starts. Predbat's prices are not checked: it is the owner's choice.

## Charge taper near full

Off by default (switch on the Balancing page and in Home Assistant). Packs that are not well balanced do not all
reach full together, and the pack ahead may get too much current at the end. While the system charges, when the pack
with the highest SoC is 3 points above the lowest and its highest cell is at 4.095 V or more, the add-on writes a lower
charge rate to the inverter (`number.set_value` on **Settings → Charge taper near full → inverter charge rate**):
first 100 W below the charge power that flows, then 100 W lower a minute while that cell is still at 4.095 V or more
(held while it is below), never below 400 W per pack. The 3 points only count for the start: once it runs, it goes on
while the highest cell of any pack is at the limit, also when the others have caught up. It never raises it again until
the controller reports 100 % or the system has discharged for 2 minutes; then the value from before is written back.
After a restart of the add-on it is written back at once. Every step is in the log.

## Predbat

When the stored energy has matched the inverter for a few days, point Predbat's `soc_kw` at
`sensor.be_interunit_control_stored_energy`. You can also point `soc_max` at
`sensor.be_interunit_control_usable_capacity_online`. Both are on Predbat's scale: 0 to 100 %, with the inverter's
minimum (5 %) inside, so Predbat's own reserve lands where the inverter stops. They are unknown while no pack is in
and unavailable for a moment while the add-on updates. The energy that can be taken out above
the minimum is the attribute `stored_usable_kwh`.

For now the count drifts with cycling (about 3 % each way, more in the cold), so there is a second figure on the same
scale for Predbat to use meanwhile: `sensor.be_interunit_control_stored_energy_bms`, from the BMS. Per pack it moves
with the counted DC energy and is pulled toward the BMS's own SoC (brought to the inverter's scale) by at most
0.5 kWh an hour, so a jump in the BMS SoC is spread out. While a pack balances (asleep, frozen values) and for 10
minutes after it wakes up, its figure is held. At the inverter's stops it is set like the counted one. The attributes
give its difference to the counted figure and the figure per pack.

While the inverter is stopped at its maximum, this figure is held at the capacity, so Predbat sees 100 %. A pack that
balances or waits to come in counts as full there if it is at 95 % or more (5 points below the inverter's maximum),
although it cannot be charged until it is in again. This ends once 0.1 kWh has been discharged at 150 W or more (a shorter
load only shows while it lasts), when the inverter's SoC is 2 points below its maximum, or 0.5 points after a restart or
a minute without the controller. It starts again at the next charge to full.

A pack is counted in both as long as its energy is there, in or not: also while it balances (whoever started it), is
paused, wakes up or waits to come in. Only a pack that is really out is taken off:

- its emulator reports an error (contactors opened by hand, or something serious from the battery) for 10 minutes,
- its emulator is offline for 5 minutes.

The delays keep an emulator update from reaching Predbat. The pack is counted again as soon as it is online without an
error. One exception: a pack that sleeps, is paused or waits with a higher voltage than the others is not counted once the
others hold 2 kWh or less above the inverter's minimum, until it is in again. The inverter stops before it
gets to that energy. A pack that waits below the others comes in as they are discharged and stays counted.

A pack that is counted without being in is listed as held (attribute `packs_held` on the missing capacity sensor, `held`
on the pack-out sensor, which stays on). While packs wait, only the ones that are in are charged, so a charge may end
before Predbat expects.
