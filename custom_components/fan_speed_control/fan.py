"""A serialized, optimistic fan driven by native HA action sequences."""

import asyncio
import logging
import math
from contextlib import asynccontextmanager
from time import monotonic

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.components.infrared import async_send_command
from homeassistant.const import STATE_ON
from homeassistant.exceptions import HomeAssistantError, TemplateError, Unauthorized
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.script import Script
from homeassistant.helpers.template import Template

from .config import BroadlinkCommand, config_schema
from .const import DOMAIN, SLOT_ACTIONS

_LOGGER = logging.getLogger(__name__)
CALIBRATE = "Calibrate fan"


def percentage_to_step(percentage, count):
    """Keep the legacy script's nearest-step mapping."""
    return (
        int(max(1, min(count, (percentage * count + 50) // 100))) if percentage else 0
    )


def step_to_percentage(step, count):
    """Expose a discrete step as an integer percentage."""
    return max(1, min(100, (step * 100 + count // 2) // count)) if step else 0


def choose_direction(current, target, count, wrap_increase, wrap_decrease):
    """Use shortest permitted path; ties prefer the direct path."""
    direction = "increase" if target >= current else "decrease"
    presses = abs(target - current)
    if (
        (direction == "increase" and wrap_decrease)
        or (direction == "decrease" and wrap_increase)
    ) and count - presses < presses:
        return ("decrease" if direction == "increase" else "increase"), count - presses
    return direction, presses


async def async_setup_entry(hass, entry, async_add_entities):
    """Validate and add a fan without transmitting at startup."""
    raw = dict(entry.options or entry.data)
    config = config_schema(raw)(raw)
    entry.runtime_data = ActionFan(hass, entry.entry_id, config)
    async_add_entities([entry.runtime_data])


class ActionFan(FanEntity, RestoreEntity):
    """Own power/speed state; never call back into this fan's services."""

    _attr_should_poll = False
    _attr_percentage = 0
    _attr_oscillating = False
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )

    def __init__(self, hass, unique_id, config):
        self._attr_name = config["name"]
        self._attr_unique_id = unique_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, unique_id)},
            name=config["name"],
            model="Remote-controlled fan",
        )
        self._config = config
        self._last_percentage = config["power_on_percentage"]
        self._attr_speed_count = config["speed_count"]
        self._lock = asyncio.Lock()
        self._removing = False
        self._scripts = {}
        if not config["wrap_increase"]:
            self._attr_supported_features |= FanEntityFeature.PRESET_MODE
            self._attr_preset_modes = [CALIBRATE]
        if "oscillate" in config or "slots" in config:
            self._attr_supported_features |= FanEntityFeature.OSCILLATE

    async def async_added_to_hass(self):
        """Restore estimates only; a restart never presses remote buttons."""
        await super().async_added_to_hass()
        # Registry renames remove and re-add the same entity instance.
        self._removing = False
        self._scripts = {
            key: Script(
                self.hass,
                self._config[key],
                f"{self.unique_id}_{key}",
                DOMAIN,
                logger=_LOGGER,
            )
            for key in ("turn_on", "turn_off", "increase", "decrease", "oscillate")
            if key in self._config
            and "emitter" not in self._config
            and "slots" not in self._config
        }
        state = await self.async_get_last_state()
        if state:
            for key in ("last_percentage", "percentage"):
                value = state.attributes.get(key)
                if key == "percentage" and state.state != STATE_ON:
                    continue
                if isinstance(value, (int, float)) and 1 <= value <= 100:
                    self._last_percentage = value
            # Match HA's displayed power state, including legacy unknown restores.
            self._attr_percentage = (
                self._last_percentage if state.state == STATE_ON else 0
            )
            self._attr_oscillating = state.attributes.get("oscillating") is True

    @property
    def extra_state_attributes(self):
        """Keep the resume speed restorable while the visible off percentage is zero."""
        return {"last_percentage": self._last_percentage}

    async def async_will_remove_from_hass(self):
        """Stop scripts and wait for commands to leave their critical section."""
        self._removing = True
        await asyncio.gather(
            *(script.async_unload() for script in self._scripts.values())
        )
        async with self._lock:
            pass
        await super().async_will_remove_from_hass()

    @asynccontextmanager
    async def _operation(self):
        async with self._lock:
            if self._removing:
                raise HomeAssistantError("Fan is unloading")
            try:
                yield
            finally:
                self.async_write_ha_state()

    async def async_send_training_command(self, command, emitter):
        """Transmit one original capture without updating the fan estimate."""
        async with self._operation():
            if self._context and self._context.user_id:
                user = await self.hass.auth.async_get_user(self._context.user_id)
                if not user or not user.permissions.check_entity(
                    emitter, POLICY_CONTROL
                ):
                    raise Unauthorized(
                        context=self._context,
                        entity_id=emitter,
                        permission=POLICY_CONTROL,
                    )
            capture = self._config.get(SLOT_ACTIONS[command])
            if not isinstance(capture, BroadlinkCommand):
                if (
                    not capture
                    or len(capture) != 1
                    or capture[0].get("action", capture[0].get("service"))
                    not in ("remote.send_command", "ir.send_command")
                ):
                    raise HomeAssistantError(
                        "Training needs a single Broadlink IR code"
                    )
                try:
                    capture = BroadlinkCommand(
                        capture[0].get("data", {}).get("command")
                    )
                except vol.Invalid as err:
                    raise HomeAssistantError(
                        "Training requires a Broadlink b64: code"
                    ) from err
            await async_send_command(self.hass, emitter, capture, context=self._context)

    async def _run(self, action, **variables):
        if self._removing:
            raise HomeAssistantError("Fan is unloading")
        if slots := self._config.get("slots"):
            target = slots["power" if action in ("turn_on", "turn_off") else action]
            state = self.hass.states.get(target)
            if not state or state.state == "unavailable":
                raise HomeAssistantError(f"IR slot {target} is unavailable")
            domain = target.split(".", 1)[0]
            await self.hass.services.async_call(
                domain,
                "turn_on" if domain == "switch" else "press",
                {"entity_id": target},
                blocking=True,
                context=self._context,
            )
            return
        if emitter := self._config.get("emitter"):
            await async_send_command(
                self.hass, emitter, self._config[action], context=self._context
            )
            return
        result = await self._scripts[action].async_run(variables, context=self._context)
        if result is None:
            raise HomeAssistantError(f"Fan action {action} did not complete")

    async def async_set_preset_mode(self, preset_mode):
        """Expose the one-shot action in the native fan dialog."""
        self._valid_preset_mode_or_raise(preset_mode)
        await self.async_calibrate()

    async def async_turn_on(self, percentage=None, preset_mode=None, **kwargs):
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)
            return
        async with self._operation():
            await self._set_percentage(
                self._last_percentage if percentage is None else percentage
            )

    async def async_turn_off(self, **kwargs):
        async with self._operation():
            await self._set_percentage(0)

    async def async_set_percentage(self, percentage):
        async with self._operation():
            await self._set_percentage(percentage)

    def _record_step(self, step):
        self._attr_percentage = step_to_percentage(step, self.speed_count)
        if step:
            self._last_percentage = self._attr_percentage

    async def _set_percentage(self, percentage):
        target = percentage_to_step(percentage, self.speed_count)
        if target == 0:
            if self.is_on:
                await self._run("turn_off")
                self._record_step(0)
            return
        if not self.is_on:
            await self._run("turn_on")
            startup = (
                self._last_percentage
                if self._config["remembers_speed"]
                else self._config["power_on_percentage"]
            )
            self._record_step(percentage_to_step(startup, self.speed_count))
            await asyncio.sleep(self._config["startup_delay"])
        current = percentage_to_step(self._attr_percentage, self.speed_count)
        direction, presses = choose_direction(
            current,
            target,
            self.speed_count,
            self._config["wrap_increase"],
            self._config["wrap_decrease"],
        )
        delta = 1 if direction == "increase" else -1
        for index in range(presses):
            await self._run(direction)
            # Keep completed presses even if the next command fails or is cancelled.
            current = (current - 1 + delta) % self.speed_count + 1
            self._record_step(current)
            if index + 1 < presses:
                await asyncio.sleep(self._config["command_delay"])

    async def async_oscillate(self, oscillating):
        async with self._operation():
            if not self.is_on:
                raise HomeAssistantError("Turn the fan on before changing oscillation")
            if self._attr_oscillating == oscillating:
                return
            try:
                await self._run("oscillate", oscillating=oscillating)
            except (Exception, asyncio.CancelledError):
                self._attr_oscillating = None
                raise
            self._attr_oscillating = oscillating

    async def async_sync_state(
        self, percentage=None, oscillating=None, percentage_template=None
    ):
        """Record a physically verified state without sending commands."""
        async with self._operation():
            if percentage is None:
                if percentage_template is None:
                    raise HomeAssistantError(
                        "Enter a percentage or a percentage template"
                    )
                try:
                    percentage = float(
                        Template(percentage_template, self.hass).async_render()
                    )
                except (TemplateError, ValueError, TypeError) as err:
                    raise HomeAssistantError(
                        "Synchronization template must return a percentage from 0 to 100"
                    ) from err
                if not math.isfinite(percentage) or not 0 <= percentage <= 100:
                    raise HomeAssistantError(
                        "Synchronization template must return a percentage from 0 to 100"
                    )
            self._record_step(percentage_to_step(percentage, self.speed_count))
            if not percentage:
                self._attr_oscillating = False
            elif oscillating is not None:
                self._attr_oscillating = oscillating

    async def async_calibrate(self):
        """Speed-up powers on the fan and drives it to the maximum speed."""
        async with self._operation():
            if self._config["wrap_increase"]:
                raise HomeAssistantError("Cannot calibrate a direction that wraps")
            self._attr_preset_mode = CALIBRATE
            self.async_write_ha_state()
            try:
                deadline = monotonic() + 10
                presses = 0
                # The first up command may only power on a stopped fan.
                while monotonic() < deadline or presses < self.speed_count:
                    await self._run("increase")
                    current = percentage_to_step(
                        self._attr_percentage, self.speed_count
                    )
                    self._record_step(min(current + 1, self.speed_count))
                    presses += 1
                    if self._config["command_delay"]:
                        await asyncio.sleep(self._config["command_delay"])
            finally:
                self._attr_preset_mode = None
