"""Map four recordings and operate one slot per explicit user action."""

import re

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector

from . import COMMANDS, DOMAIN

PLAY = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=["switch", "button"])
)
LEARN = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=["select", "button"])
)
LABELS = dict(
    zip(
        COMMANDS,
        ("Power toggle", "Speed up", "Speed down", "Oscillation toggle"),
        strict=True,
    )
)


def slot_defaults(hass, first):
    """Suggest numbered switches and their ON controls. Never guess an OFF slot."""
    result = {"power": first}
    if not first.startswith("switch.") or not re.search(r"switch_?1$", first):
        return result
    for i, command in enumerate(COMMANDS, 1):
        target = first[:-1] + str(i)
        if hass.states.get(target):
            result[command] = target
        learn = "select." + target.split(".", 1)[1] + "_on"
        if hass.states.get(learn):
            result[f"learn_{command}"] = learn
    return result


def valid_mapping(hass, data):
    targets = [data[key] for key in COMMANDS]
    controls = [data[f"learn_{key}"] for key in COMMANDS if f"learn_{key}" in data]
    entities = targets + controls
    if len(set(entities)) != len(entities):
        return False
    for entity in entities:
        state = hass.states.get(entity)
        if not state or entity.endswith("_off"):
            return False
        if entity.startswith("select.") and "study" not in state.attributes.get(
            "options", []
        ):
            return False
    return True


class LearnerFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """One profile per blaster."""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return LearnCommands()

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            self.profile = {
                "name": user_input["name"],
                **slot_defaults(self.hass, user_input["power"]),
            }
            return await self.async_step_slots()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("name"): selector.TextSelector(),
                    vol.Required("power"): PLAY,
                }
            ),
        )

    async def async_step_reconfigure(self, user_input=None):
        self.profile = dict(self._get_reconfigure_entry().data)
        return await self.async_step_slots()

    async def async_step_slots(self, user_input=None):
        errors = {}
        if user_input is not None:
            self.profile = user_input
            if not valid_mapping(self.hass, user_input):
                errors["base"] = "invalid_slots"
            elif bool(user_input.get("fan")) != bool(user_input.get("emitter")):
                errors["base"] = "source_pair"
            elif self.source == config_entries.SOURCE_RECONFIGURE:
                return self.async_update_reload_and_abort(
                    self._get_reconfigure_entry(),
                    title=user_input["name"],
                    data=user_input,
                )
            else:
                return self.async_create_entry(
                    title=user_input["name"], data=user_input
                )
        fields = {vol.Required("name"): selector.TextSelector()}
        for key in COMMANDS:
            fields[vol.Required(key)] = PLAY
            fields[vol.Optional(f"learn_{key}")] = LEARN
        fields[vol.Optional("fan")] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain="fan", integration="fan_speed_control")
        )
        fields[vol.Optional("emitter")] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain="infrared", device_class="emitter")
        )
        return self.async_show_form(
            step_id="slots",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields), self.profile
            ),
            errors=errors,
        )


class LearnCommands(config_entries.OptionsFlow):
    """Read live status on every visit. Never persist a simulated success."""

    def status(self, key):
        control = self.config_entry.data.get("learn_" + key)
        if not control or control.startswith("button."):
            return "manual"
        state = self.hass.states.get(control)
        return state.state if state else "unavailable"

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            self.key = user_input["command"]
            return await self.async_step_command()
        choices = [
            {
                "value": key,
                "label": f"{LABELS[key]} · {self.status(key)} · {self.config_entry.data[key]}",
            }
            for key in COMMANDS
        ]
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required("command"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=choices, mode=selector.SelectSelectorMode.LIST
                        )
                    )
                }
            ),
        )

    async def async_step_command(self, user_input=None):
        data = self.config_entry.data
        control = data.get("learn_" + self.key)
        status = self.status(self.key)
        errors = {}
        message = ""
        if user_input is not None:
            action = user_input["operation"]
            if action == "back":
                return await self.async_step_init()
            if action == "learn" and status != "unregistered":
                return await self.async_step_confirm()
            try:
                if action == "learn":
                    await self.learn()
                    message = "Learning requested. Check the receiver before sending."
                elif action == "send":
                    if status not in ("study", "manual"):
                        raise HomeAssistantError("Receiver is not listening")
                    if any(
                        not (state := self.hass.states.get(data[key]))
                        or state.state == "unavailable"
                        for key in ("fan", "emitter")
                    ):
                        raise HomeAssistantError("Source unavailable")
                    await self.hass.services.async_call(
                        "fan_speed_control",
                        "send_training_command",
                        {
                            "entity_id": data["fan"],
                            "emitter": data["emitter"],
                            "command": self.key,
                        },
                        blocking=True,
                    )
                    message = "Source sent once. Refresh to check registration."
                elif action == "test":
                    if status not in ("registered", "manual"):
                        raise HomeAssistantError("Slot is not ready")
                    target = data[self.key]
                    await self.call(
                        target, "press" if target.startswith("button.") else "turn_on"
                    )
                    message = "Playback requested. Check the physical fan."
            except HomeAssistantError:
                errors["base"] = "failed"
        status = self.status(self.key)
        actions = []
        if control and status in ("registered", "unregistered", "manual"):
            actions.append("learn")
        if data.get("fan") and status in ("study", "manual"):
            actions.append("send")
        if status in ("registered", "manual"):
            actions.append("test")
        actions.extend(["refresh", "back"])
        return self.async_show_form(
            step_id="command",
            description_placeholders={
                "command": LABELS[self.key],
                "target": data[self.key],
                "status": status,
                "message": message,
                "control": control or "Use the blaster’s learning controls",
                "source": data.get("emitter", "Physical remote"),
            },
            data_schema=vol.Schema(
                {
                    vol.Required("operation"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=actions,
                            translation_key="operation",
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_confirm(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                if user_input["replace"]:
                    await self.learn()
                return await self.async_step_command()
            except HomeAssistantError:
                errors["base"] = "failed"
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={
                "command": LABELS[self.key],
                "target": self.config_entry.data[self.key],
            },
            data_schema=vol.Schema(
                {vol.Required("replace", default=False): selector.BooleanSelector()}
            ),
            errors=errors,
        )

    async def learn(self):
        control = self.config_entry.data["learn_" + self.key]
        if control.startswith("button."):
            await self.call(control, "press")
        else:
            await self.call(control, "select_option", option="study")

    async def call(self, entity, service, **kwargs):
        state = self.hass.states.get(entity)
        if not state or state.state == "unavailable":
            raise HomeAssistantError("Control unavailable")
        await self.hass.services.async_call(
            entity.split(".", 1)[0],
            service,
            {"entity_id": entity, **kwargs},
            blocking=True,
        )
