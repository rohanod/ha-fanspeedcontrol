"""Run the standalone learner and fan together in Home Assistant."""

import pytest
from homeassistant.components.infrared import InfraredEmitterEntity
from homeassistant.components.infrared.const import DATA_COMPONENT
from homeassistant.data_entry_flow import FlowResultType, InvalidData

KEYS = ("power", "increase", "decrease", "oscillate")


async def profile(hass, source=False):
    flow = hass.config_entries.flow
    start = await flow.async_init("ir_slot_learner", context={"source": "user"})
    targets = {}
    for i, key in enumerate(KEYS, 1):
        target = f"switch.battery_ir_switch{i}"
        targets[key] = target
        hass.states.async_set(target, "on")
        if source:
            control = f"select.battery_ir_switch{i}_on"
            hass.states.async_set(
                control,
                "registered" if i == 1 else "unregistered",
                {"options": ["study", "registered", "unregistered"]},
            )
            targets["learn_" + key] = control
    if source:
        targets.update(fan="fan.bedroom_fan", emitter="infrared.nanoc6")
    args = {"name": "Battery IR", "power": targets["power"]}
    slots = await flow.async_configure(start["flow_id"], args)
    assert slots["step_id"] == "slots"
    if source:
        suggested = {
            str(k): k.description["suggested_value"]
            for k in slots["data_schema"].schema
            if k.description
        }
        assert suggested["learn_power"] == "select.battery_ir_switch1_on"
        assert suggested["oscillate"] == "switch.battery_ir_switch4"
    duplicate = await flow.async_configure(
        start["flow_id"], {**args, **targets, "increase": targets["power"]}
    )
    assert duplicate["errors"]["base"] == "invalid_slots"
    done = await flow.async_configure(start["flow_id"], {**args, **targets})
    assert done["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return done["result"]


async def test_learn_send_test_and_play(hass):
    sent = []
    calls = []

    class Source(InfraredEmitterEntity):
        entity_id = "infrared.nanoc6"

        async def async_send_command(self, command):
            sent.append(command.get_raw_timings())

    async def record(call):
        calls.append((call.service, call.data["entity_id"]))
        if call.service == "select_option":
            assert call.data["option"] == "study"
            hass.states.async_set(
                call.data["entity_id"],
                "study",
                {"options": ["study", "registered", "unregistered"]},
            )

    hass.services.async_register("switch", "turn_on", record)
    hass.services.async_register("select", "select_option", record)
    flow = hass.config_entries.flow
    setup = await flow.async_init("fan_speed_control", context={"source": "user"})
    fan = (
        await flow.async_configure(
            setup["flow_id"], {"timing": {"command_delay": 0, "startup_delay": 0}}
        )
    )["result"]
    await hass.async_block_till_done()
    await hass.data[DATA_COMPONENT].async_add_entities([Source()])
    entry = await profile(hass, True)
    options = hass.config_entries.options
    start = await options.async_init(entry.entry_id)

    async def step(**data):
        return await options.async_configure(start["flow_id"], data)

    await step(command="power")
    assert (await step(operation="learn"))["step_id"] == "confirm"
    await step(replace=False)
    assert not calls and not sent
    await step(operation="back")
    await step(command="increase")
    with pytest.raises(InvalidData):
        await step(operation="test")
    studying = await step(operation="learn")
    assert studying["description_placeholders"]["status"] == "study"
    assert calls == [("select_option", "select.battery_ir_switch2_on")]
    assert not sent
    await step(operation="send")
    assert len(sent) == 1 and sent[0][:2] == [2223, -852]
    hass.states.async_set("select.battery_ir_switch2_on", "registered")
    await step(operation="refresh")
    await step(operation="test")
    assert calls[-1] == ("turn_on", "switch.battery_ir_switch2")
    assert hass.states.get("fan.bedroom_fan").state == "off"
    calls.clear()

    async def apply(choice):
        menu = await options.async_init(fan.entry_id)
        await options.async_configure(menu["flow_id"], {"next_step_id": "playback"})
        await options.async_configure(menu["flow_id"], {"profile": choice})
        await hass.async_block_till_done()

    await apply(entry.entry_id)
    assert not calls
    await hass.config_entries.async_unload(entry.entry_id)

    async def run(service, **kw):
        await hass.services.async_call(
            "fan", service, {"entity_id": "fan.bedroom_fan", **kw}, blocking=True
        )

    await run("set_percentage", percentage=30)
    await run("set_percentage", percentage=20)
    await run("oscillate", oscillating=True)
    await run("oscillate", oscillating=False)
    await run("turn_off")
    assert calls == [
        ("turn_on", f"switch.battery_ir_switch{i}") for i in (1, 2, 2, 3, 4, 4, 1)
    ]
    await apply("original")
    assert "slots" not in fan.options
    assert fan.options["turn_on"] == fan.data["turn_on"]


async def test_manual_learning(hass):
    entry = await profile(hass)
    options = hass.config_entries.options
    start = await options.async_init(entry.entry_id)
    form = await options.async_configure(start["flow_id"], {"command": "power"})
    assert form["description_placeholders"]["status"] == "manual"
    assert form["data_schema"].schema["operation"].config["options"] == [
        "test",
        "refresh",
        "back",
    ]


async def test_reconfigure_buttons_and_relearn(hass):
    entry = await profile(hass)
    flow = hass.config_entries.flow
    result = await flow.async_init(
        "ir_slot_learner", context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    calls = []

    async def press(call):
        calls.append(call.data["entity_id"])

    hass.services.async_register("button", "press", press)
    for entity in ("button.study", "button.replay", "select.blaster_switch1_off"):
        hass.states.async_set(entity, "unknown", {"options": ["study"]})
    data = {**entry.data, "power": "button.replay"}
    bad = await flow.async_configure(
        result["flow_id"], {**data, "learn_power": "select.blaster_switch1_off"}
    )
    assert bad["errors"]["base"] == "invalid_slots"
    done = await flow.async_configure(
        result["flow_id"], {**data, "learn_power": "button.study"}
    )
    assert done["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    options = hass.config_entries.options
    start = await options.async_init(entry.entry_id)

    async def submit(**data):
        return await options.async_configure(start["flow_id"], data)

    await submit(command="power")
    await submit(operation="learn")
    assert not calls
    await submit(replace=True)
    await submit(operation="test")
    assert calls == ["button.study", "button.replay"]
    hass.states.async_set("button.replay", "unavailable")
    error = await submit(operation="test")
    assert error["errors"]["base"] == "failed"
    assert len(calls) == 2
