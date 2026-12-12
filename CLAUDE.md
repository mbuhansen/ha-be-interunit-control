# Project notes

- A Home Assistant add-on (Docker, like Heat-pilot/Energy Pilot) with an ingress web UI:
  `be_interunit_control/` (config.yaml, Dockerfile), Python package `be_interunit_control/be_interunit_control/`.
- A thin companion integration, domain `be_interunit_control`, in
  `be_interunit_control/integration/be_interunit_control/`. The add-on copies it into
  `/homeassistant/custom_components/` and announces it through Supervisor discovery (no HACS).
- Data source: MQTT topics published by Battery-Emulator (one emulator per pack, 3 packs now, 6 later,
  plus one controller emulator).
- Tests: `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest` (global HA test plugins block sockets).
  The Battery-Emulator source is in `C:\VScode_projekter\Battery-Emulator`.
- Goals are listed in README.md.
- Chat with the user in Danish; code, commits and GitHub text in English.
- Propose design and numbers and wait for the user's OK before editing, committing or pushing.
