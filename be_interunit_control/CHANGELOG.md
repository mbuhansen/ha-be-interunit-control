# Changelog

## 0.12.16

- Fixed: the usable capacity could drop by more than 1 kWh after a full charge. When a BMS's SoC jumps up near full, its
  remaining energy can follow most of an hour later, and the capacity was measured from the two in between. It is now
  measured only once they agree. If they do not within 2 hours, or before the pack is discharged, that full charge
  is not used.
- Measurements at full from before this version that are more than 5 % below the highest of them are dropped at the
  update, and the stored energy is moved with the capacity.

## 0.12.15

- Fixed: a pack could be sent to balance on a misleading cell delta. The last measurement of the day was kept, also when
  it was taken while the pack was discharged toward the SoC limit, where the delta is larger. The day's measurement at
  the highest SoC is now kept (the latest of equals), and one from before a balancing is always replaced after it.
- The delta measured in the first 10 minutes after a balancing now counts for the balancing need, also after a balancing
  too short to count as one. It was only used for the mV/h rate.

## 0.12.14

- The overview shows the stored energy above the inverter's minimum, from the BMS-based figure Predbat uses, and
  compares it with the remaining energy the controller and each pack report, without the reserve added to either. The
  app's own count is shown below. The sensors are unchanged.

## 0.12.13

- Fixed: the usable capacity measured by the BMS at full came out too high (about 49 kWh where the inverter and the
  BMSs agree on about 45). The highest measurement was held, and one taken while the BMS's SoC lagged behind its energy
  was too high. It is now the median of the last 5 full charges, measured only at a BMS SoC of 98 % or more. A capacity
  counted between full and the inverter's minimum still comes first.
- The old measurements at full are dropped at the update. Until the next full charge (or as long as
  a pack stays below 98 % there) the BMS estimate is used. The stored energy counted down from full is moved with the
  capacity; a calibrated one and the BMS-based one start anew from the BMS.

## 0.12.12

- Stored energy (BMS) now equals the online capacity while the inverter is stopped at its maximum, so Predbat sees
  100 %. A pack that balances or waits to come in counts as full there if it is at most 5 points below the maximum
  (95 %), and a BMS that shows 99.5 % no longer pulls the figure down. It ends once 0.1 kWh has been discharged at
  150 W or more, so one short load does not end it; from there each pack is pulled toward its BMS as before, a balancing pack from 10 minutes after it wakes. The counted
  stored energy is unchanged.

## 0.12.11

- New sensor `stored_energy_bms` (Stored energy (BMS)): the stored energy from the BMS, on Predbat's scale and with
  the same packs counted, for Predbat to use while the count drifts. It moves with the counted DC energy and is pulled
  toward the BMS's SoC by at most 0.5 kWh an hour per pack, so jumps in the BMS SoC are spread out. Held while a pack
  balances and for 10 minutes after it wakes, and set at the inverter's stops like the counted figure. The stored
  energy sensor itself is unchanged.

## 0.12.10

- Fixed: a stop at the inverter's minimum was missed when the inverter had raised it itself (5 to 6 %) and the SoC
  sprang back up a step once the load was off. A stop after discharging with the controller's SoC at most 2 points
  above the minimum now counts; the energy is set to what the lowest SoC in the stop holds above the minimum, and that
  is carried into the capacity counted to the next full. A minimum raised further is still not taken as a stop.

## 0.12.9

- When the inverter stops at its minimum or maximum SoC, the log says what the stored energy was just before, per
  pack and for all packs in, and what it is set to. The difference is how far the count was off: before pointing
  Predbat at the stored energy, it should be small at the minimum.

## 0.12.8

- Fixed: a balancing got no end value, and so no rate, when the pack went to balance again within 20 minutes of waking
  up. The delta just before the new sleep (full and at rest since waking) is now the end of the last one. A pack asleep
  again when the add-on starts gets it then too.

## 0.12.7

- Changed: a sleep of 4 hours or more now counts as a balancing (was 6): it gets a rate (mV/h) and sets the last
  balancing. Entries already in the history from 4 hours get their rate when the add-on starts.
- The balancing time can be set from 8 hours (was 12), up to 24. The recommended time goes down to 4 hours.

## 0.12.6

- Changed: a pack stays in the stored energy and the capacity online as long as its energy is there, also while it
  waits to come in, is paused or balances, whoever started it. It is only taken off when its emulator reports an
  error for 10 minutes or is offline for 5 minutes. The time limits from 0.12.5 for a balancing are gone.
- As before, a sleeping pack is not counted while the others hold 2 kWh or less above the inverter's minimum. The same
  now goes for a pack that is paused or waits with a higher voltage than the others.
- Fixed: with one pack in and two waiting, only one of them was shown as waiting. The voltage is now compared with the
  packs that carry current, not with others that wait too, and a waiting pack stays so until it carries current or has the
  voltage of the packs that are in.
- The automatic rejoin assist only starts for the pack with the highest voltage, once it has been above the others for
  10 minutes. A short sag under load no longer counts.
- It also waits until the system has discharged for 15 minutes, so a cloud or a kettle does not start it. And it waits
  for a charge within 3 hours in Predbat's forecast (sun or a cheap night), as the others come up to the pack by
  themselves then, unless they would run low before it. The page shows what it waits for.
- An emulator status of ERROR now counts as a fault, not only the BMS status FAULT.

## 0.12.5

- Fixed: the stored energy and the capacity online jumped down and up during the day. A pack was taken out of them the
  moment it was not in, also for an emulator update or a short MQTT gap. Such a pack is now still counted for 5
  minutes, with the energy it had.
- A pack that sleeps in a balancing the add-on started is counted for the balancing hours, as agreed for Predbat, and
  after Stop balancing while it wakes up and comes back in, at most 2 hours. Not
  one started on the emulator's own page, not once its emulator is offline, and not while the other packs hold 2 kWh or
  less above the inverter's minimum (then it stays out for the rest of that balancing).
- A pack that is held in either way is listed as held on the overview and on the pack-out sensor, which stays on.

## 0.12.4

- Fixed: the charge taper stopped lowering the charge rate when the pack ahead was no longer 3 points above the lowest.
  That lead is now only needed to start it. Once it runs, it goes on while the highest cell of any pack is at the limit.
- Fixed: the balancing history showed a rate (mV/h) for a pack that was only out for a short while. The cells had just
  settled. A rate now needs at least 6 hours, also for the entries already there. The recommended time never used them.

## 0.12.3

- Fixed: the line in the chart of Predbat's SoC forecast was missing where the stored energy stands still for an hour
  or more. Predbat leaves out those points; they are now filled in.
- A forecast that stands still for more than 6 hours no longer makes a balancing window look as if it had no forecast.

## 0.12.2

- Balancing: an **i** on the first card explains its functions: automatic balancing, the charge taper, the rejoin
  assist and abort all.
- Fixed: the mark "Balance at next charge" on a pack was squeezed into a small circle (from 0.12.1).

## 0.12.1

- Overview: hold the mouse over the **i** on the stored energy card to see what the stored, BMS and controller
  figures are and why the last two differ a little.

## 0.12.0

- New setting under **Settings → Energy counting**: the controller's SoC minimum (its SoC scaling, 0 by default). With
  a scaling below 0 % the inverter's 5 to 100 % holds more than 95 % of the packs' real capacity. Without the setting
  a full charge then counted too much and the stored SoC went above 100 %. It is used for the capacity from the BMS,
  the calibration and the comparison with the BMS and the controller. A counted capacity is not changed.
- The stored energy stops at 100 % of the capacity (before, at about 105 %).
- After a restart of the add-on the packs that were in are counted with their last energy until they are heard, for
  up to 2 minutes. With no pack in, stored energy, stored SoC and capacity online are unknown instead of 0.
- The add-on stops at once when a page is open. Before, it was killed after 10 seconds.

## 0.11.0

- Zoom in the time charts (Cells and Balancing): Ctrl + wheel (or a trackpad pinch) over a chart zooms around the
  pointer, a drag moves the shown span, a double-click or **Reset zoom** goes back. On a phone: pinch, and drag with
  one finger; a vertical swipe still scrolls the page. The charts of a page zoom together, down to 30 minutes, and
  the y axis fits what is shown. The zoom stays while the page updates and when another pack is picked.
- Cells: 12 hours added to the periods (6/12/24/48).

## 0.10.1

- The page asks for `app.js` and `style.css` with a hash of the file (`?v=…`), so a browser loads the new ones after
  an update. Before, a browser could keep the old files: Ctrl+F5 reloads Home Assistant's page, not the add-on's
  frame, so a new button (like **All** on Cells) did not show.

## 0.10.0

- Cells: **All** shows every pack in one chart each for SoC, highest cell and delta, to compare them and find the
  pack that jumps. Each name in the legend hides or shows its line; the choice is kept in the browser. A pack keeps
  its colour when others are hidden. Six series colours, for six packs.
- The controller's SoC (the one the inverter sees) is now kept in the history, once a minute, and drawn dashed in
  the combined SoC chart.

## 0.9.0

- Prices from the Open Spot Forecast integration's `open_spot_forecast.get_forecast` action: the confirmed prices
  and then the 7-day forecast, hourly. Predbat's `predbat.rates` is the fallback, shown as such. Predbat's
  `soc_kw_best` is still the forecast of the stored energy.
- The balancing window is searched over the whole week, as weekends are usually cheapest: the plan goes to the
  earliest window whose mean price is no more than 30 øre/kWh above the cheapest (`defer_margin`), within
  `plan_days` (7). A pack that needs it is balanced within `needed_within_days` (7) of first needing it, one on
  watch within `watch_within_days` (14) of first watch; the deadlines hold while the need flaps between the two.
- A window past Predbat's 48-hour forecast of the stored energy is provisional: its stored energy is estimated from
  the same clock time a day or more earlier in the forecast, so a cheap night far ahead does not win while the
  battery is only full in the afternoon. It is never started, and gets the real check once the forecast reaches it.
- An empty or stale forecast (not read for 30 minutes) is shown and not planned or started on. Prices in an unknown
  unit are refused (Predbat's rates instead).
- The plan shows the weekday, the mean price and the deadline (also an attribute of
  `sensor.be_interunit_control_next_balancing`).

## 0.8.1

- Overview: the controller check is now its own remaining energy (`remaining_capacity_real`, the sum of the
  packs' BMS figures) and the difference to the count, instead of its scaled SoC times the capacity, which meant
  nothing as energy.

## 0.8.0

- Settings → Energy counting: "Calibrate stored energy to the BMS" sets the counted energy of every pack that is
  online to the BMS's own figure. Counting goes on from there; the learned capacity is not touched.

## 0.7.1

- Overview: under a pack's status, "Auto" when auto balancing is on and the pack is in it, "No auto balancing" when
  the pack is left out, and "Balance at next charge" when it is marked. A pack in normal service shows only its status.

## 0.7.0

- Per pack on the Balancing page and as switches in Home Assistant: "May balance automatically" (off: auto never
  picks it) and "Balance at the next charge" (also with auto off): when a charge stops with the controller's SoC at
  95 % or more, the pack goes to balance for the set hours, once.

## 0.6.0

- New, off by default: charge taper near full. When one pack is ahead of the others (SoC 3 points above the lowest)
  and its highest cell reaches 4.095 V while charging, the inverter's charge rate is lowered gently: 100 W below the
  charge power that flows, then 100 W a minute while that cell is still at 4.095 V, never below 400 W per pack and
  never raised, until the controller reports 100 % or the system
  discharges; then the old rate is written back. A switch in Home Assistant and on the Balancing page.

## 0.5.0

- New page: cell monitor. One bar per cell for each pack from Battery-Emulator's `spec_data` ("send all cell
  voltages"), drawn with the heights of its own cell monitor, coloured above and below the pack's average, with the
  BMW i3's modules marked. Average, highest, lowest, delta and spread, and a table view. A sleeping pack keeps its
  last real values.

## 0.4.1

- A minimum SoC raised to hold the battery (or in the cold) no longer counts as the inverter's stop at its minimum.
  It had set the stored energy from the SoC the hold was set to. Only the fixed 5 % and 100 % are fixed points now;
  the settings for the inverter's minimum and maximum SoC entities are gone.

## 0.4.0

- Full is the inverter's stop at its maximum SoC (the controller's SoC at 100 % and under 150 W for 2 minutes), like
  the minimum: every pack that is in is set to full. The cells reach about 4.09 V on a charge to 90 % too, so they
  were no sign of full.
- The power is counted 1:1: the charge and discharge losses are Predbat's and are no longer counted twice. The
  settings "charge efficiency" and "full below current" are gone; "inverter maximum SoC" and its entity are new.
- Check against the BMS: its SoC times the capacity and the difference, per pack and for the system, also as the
  sensor `bms_difference`.

## 0.3.1

- The stored energy and capacity sensors are on Predbat's scale: 0 to 100 %, with the inverter's minimum (5 %)
  inside. Capacity = counted / 0.95, stored energy = counted above the minimum + 5 % of the capacity, so at the
  inverter's stop it equals Predbat's reserve. The energy and capacity above the minimum are shown next to them
  and as attributes. Predbat's reserve stays as it is.

## 0.3.0

- Stored energy counts from 0 kWh at the inverter's minimum SoC to the capacity at full. Those are the only fixed
  points: the pack's SoC is used once, as a first guess, and never again, so a drifting SoC cannot make it jump.
  0 kWh is set when the controller's SoC is at the minimum and its power under 150 W for 2 minutes.
- Usable capacity is the energy counted between full and the inverter's minimum, either way, with charges and pauses
  between. It comes before the BMS estimate. The Havrla-based measurement is gone.
- Gaps in the data up to 10 minutes (an add-on restart included) are counted across.
- New settings: the inverter's minimum SoC (5 %, replaces the reserve) and, optional, its entity and the inverter's
  battery power entity, shown next to the packs' sum.

## 0.2.4

- The log names the controller commands as the emulator's buttons in Home Assistant: Pause charge/discharge (PAUSE),
  Open Contactors (STOP) and Resume charge/discharge (RESUME). So does the rejoin assist's confirm text.

## 0.2.3

- Simpler rejoin assist: only the controller is commanded. PAUSE, 5 s for the inverter to stop discharging, STOP
  (the controller opens every contactor), and once no pack carries current, RESUME: the controller finds the bus
  empty and closes the highest pack first, as after its start-up; the others come in by its pre-join. The waits
  count from when a command actually went out.

## 0.2.2

- New rejoin assist: the controller now joins packs itself with its pre-join, so the assist only makes the pack with
  the highest voltage the main pack (controller PAUSE, every contactor open, the highest closed first, controller
  RESUME, then the others RESUMEd). Only while discharging; not in within 10 minutes means everything is RESUMEd.
- The settings "let in at voltage gap" and "give up after" are gone. A pack let in again counts as released once it
  no longer reports paused, since it may wait a long time for the pre-join.

## 0.2.1

- The pack devices are put under the system device by id; Home Assistant had warned that `via_device` stops working
  in 2027.8. The device model shows the battery type.

## 0.2.0

- Renamed to BE Interunit Control. Battery types per pack: BMW i3, generic NMC and generic LFP.
- Usable capacity is measured and held: the BMS's capacity at each full charge and the energy counted over a large
  swing. The highest measurement of the last 180 days that a second one confirms (within 3 %) is used, so it follows
  the pack's ageing down. Until then the BMS estimate is shown as preliminary.
- Balancing rate: the delta before and after each balancing, in mV per hour, and a recommended balancing time.

## 0.1.0

- First version: MQTT discovery of the emulators, usable capacity and stored energy per pack, balancing need and
  window from Predbat, automatic balancing (off by default), rejoin assist, a web UI and the companion integration.
