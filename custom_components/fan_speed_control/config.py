"""Validate native action configuration, including existing entries."""

import math
from base64 import b64decode

import voluptuous as vol
from broadlink_async.remote import parse_packet
from homeassistant.components.infrared import InfraredCommand
from homeassistant.helpers import config_validation as cv

from .const import SLOT_ACTIONS


def unique_slots(slots):
    if len(set(slots.values())) != len(slots):
        raise vol.Invalid("Use distinct playback targets")
    return slots


def finite_delay(value):
    """Reject non-finite and negative delays."""
    value = vol.Coerce(float)(value)
    if not math.isfinite(value) or not 0 <= value <= 60:
        raise vol.Invalid("Delay must be between 0 and 60 seconds")
    return value


class BroadlinkCommand(InfraredCommand):
    """Translate a Broadlink IR capture to signed microsecond timings."""

    def __init__(self, code):
        try:
            if not isinstance(code, str) or not code.startswith("b64:"):
                raise ValueError
            data = b64decode(code[4:], validate=True)
            end = 4 + int.from_bytes(data[2:4], "little")
            if data[:1] != b"\x26" or end > len(data):
                raise ValueError
            packet = parse_packet(data[:end])
            if not packet.pulses or min(packet.pulses) <= 0:
                raise ValueError
        except ValueError as err:
            raise vol.Invalid("Expected a Broadlink b64: IR code") from err
        super().__init__(modulation=38000, repeat_count=packet.repeat)
        self.pulses = packet.pulses

    def get_raw_timings(self):
        return [(-pulse if i % 2 else pulse) for i, pulse in enumerate(self.pulses)]


def config_schema(config=None):
    """Validate persisted input as well as browser submissions."""
    actions = vol.All(cv.SCRIPT_SCHEMA, vol.Length(min=1))
    emitter = {}
    if config and "emitter" in config:
        emitter[vol.Required("emitter")] = cv.entity_domain("infrared")
        actions = vol.Coerce(BroadlinkCommand)
    return vol.Schema(
        {
            **emitter,
            vol.Optional("slots"): vol.All(
                {
                    vol.Required(key): cv.entity_domain(["button", "switch"])
                    for key in SLOT_ACTIONS
                },
                unique_slots,
            ),
            vol.Required("name"): vol.All(cv.string, vol.Length(min=1)),
            vol.Required("speed_count", default=10): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=100)
            ),
            vol.Required("remembers_speed", default=True): cv.boolean,
            vol.Required("power_on_percentage", default=10): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=100)
            ),
            vol.Required("command_delay", default=1.0): finite_delay,
            vol.Required("startup_delay", default=1.0): finite_delay,
            vol.Required("wrap_increase", default=False): cv.boolean,
            vol.Required("wrap_decrease", default=False): cv.boolean,
            **{
                vol.Required(key): actions
                for key in ("turn_on", "turn_off", "increase", "decrease")
            },
            vol.Optional("oscillate"): actions,
        }
    )
