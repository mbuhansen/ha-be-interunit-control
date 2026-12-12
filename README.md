# BMW i3 Battery Control

Home Assistant custom integration that watches several BMW i3 battery packs run by
[Battery-Emulator](https://github.com/dalathegreat/Battery-Emulator), using the data each
emulator publishes over MQTT.

Status: planning, no code yet.

## Goals

1. **Balancing need**: keep an eye on each pack and show when it needs a balancing.
2. **Usable capacity per pack**: work out the maximum usable kWh of each pack from its MQTT data.
3. **Capacity for Predbat**: give Predbat the total usable capacity of the packs that are
   online, and show when a pack is out and its capacity is missing.
4. **Stored energy**: a sensor for the total energy in the packs. The packs' own BMS values
   drift, so this is counted from the energy charged in and taken out, for example from the
   inverter's data.
