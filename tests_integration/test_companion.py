from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

URL = "http://local-be-interunit-control:8099"


def state(packs=3, plan=True):
    return {
        "version": "test",
        "settings": {"auto_balancing": False, "balancing_hours": 12.0},
        "system": {"stored_kwh": 32.5, "stored_soc": 70.1, "capacity_online_kwh": 46.4, "capacity_total_kwh": 46.4,
                   "capacity_missing_kwh": 0.0, "packs_out": []},
        "packs": [
            {"topic": f"battery-emulator-{i}", "name": f"Battery {i}", "status": "online", "capacity_kwh": 15.1,
             "capacity_source": "bms", "energy_kwh": 11.0, "soc": 78.0, "delta_at_full_mv": 12.0, "delta_daily": [],
             "need": "watch", "need_reason": "x", "voltage_gap": 0.2, "last_balanced": None, "software_version": "v13"}
            for i in range(1, packs + 1)
        ],
        "session": None,
        "plan": {"pack": "battery-emulator-2", "name": "Battery 2", "level": "needed",
                 "window": {"start": "2026-12-13T00:00:00+01:00", "end": "2026-12-13T12:00:00+01:00"}, "reason": "ok"} if plan else None,
    }


async def test_entities_and_buttons(hass: HomeAssistant, aioclient_mock):
    aioclient_mock.get(f"{URL}/api/state", json=state())
    aioclient_mock.post(f"{URL}/api/action", json={"ok": True, "error": None})
    aioclient_mock.post(f"{URL}/api/settings", json={"ok": True, "errors": []})
    entry = MockConfigEntry(domain="be_interunit_control", data={"url": URL}, unique_id="be_interunit_control")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    states = {s.entity_id: s for s in hass.states.async_all()}
    print(sorted(states))
    assert states["sensor.be_interunit_control_stored_energy"].state == "32.5"
    assert states["sensor.be_interunit_control_usable_capacity_online"].state == "46.4"
    assert states["binary_sensor.be_interunit_control_pack_out"].state == "off"
    assert states["switch.be_interunit_control_auto_balancing"].state == "off"
    assert states["sensor.battery_1_usable_capacity"].state == "15.1"
    assert states["sensor.battery_2_balancing_need"].state == "watch"
    assert states["binary_sensor.battery_2_balancing_recommended"].state == "on"
    assert states["binary_sensor.battery_1_balancing_recommended"].state == "off"
    from homeassistant.helpers import device_registry as dr

    devices = dr.async_get(hass)
    system = devices.async_get_device(identifiers={("be_interunit_control", "pilot")})
    pack = devices.async_get_device(identifiers={("be_interunit_control", "battery-emulator-1")})
    assert pack.via_device_id == system.id  # the pack sits under the system device

    await hass.services.async_call("button", "press", {"entity_id": "button.battery_1_start_balancing"}, blocking=True)
    assert any(c[0] == "POST" and str(c[1]).endswith("/api/action") and c[2] == {"action": "start_balancing", "pack": "battery-emulator-1"}
               for c in aioclient_mock.mock_calls)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.be_interunit_control_auto_balancing"}, blocking=True)
    assert any(str(c[1]).endswith("/api/settings") and c[2] == {"auto_balancing": True} for c in aioclient_mock.mock_calls)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_a_new_pack_gets_its_entities(hass: HomeAssistant, aioclient_mock):
    aioclient_mock.get(f"{URL}/api/state", json=state(packs=3))
    entry = MockConfigEntry(domain="be_interunit_control", data={"url": URL}, unique_id="be_interunit_control")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.battery_4_usable_capacity") is None
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{URL}/api/state", json=state(packs=4))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.battery_4_usable_capacity").state == "15.1"


async def test_refused_action_raises(hass: HomeAssistant, aioclient_mock):
    import pytest
    from homeassistant.exceptions import HomeAssistantError

    aioclient_mock.get(f"{URL}/api/state", json=state())
    aioclient_mock.post(f"{URL}/api/action", status=409, json={"ok": False, "error": "another balancing is running"})
    entry = MockConfigEntry(domain="be_interunit_control", data={"url": URL}, unique_id="be_interunit_control")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError, match="another balancing"):
        await hass.services.async_call("button", "press", {"entity_id": "button.battery_2_start_balancing"}, blocking=True)


async def test_discovery_flow(hass: HomeAssistant, aioclient_mock):
    from homeassistant.config_entries import SOURCE_HASSIO
    from homeassistant.helpers.service_info.hassio import HassioServiceInfo

    aioclient_mock.get(f"{URL}/api/state", json=state())
    result = await hass.config_entries.flow.async_init(
        "be_interunit_control",
        context={"source": SOURCE_HASSIO},
        data=HassioServiceInfo(config={"host": "local-be-interunit-control", "port": 8099}, name="BE Interunit Control", slug="local_be_interunit_control", uuid="x"),
    )
    assert result["type"] == "form" and result["step_id"] == "confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry"
    assert result["data"] == {"url": URL}
