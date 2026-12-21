"""IR Slot Learner uses existing entities for learning and replay."""

DOMAIN = "ir_slot_learner"
COMMANDS = ("power", "increase", "decrease", "oscillate")


async def async_setup_entry(hass, entry):
    """The profile needs no background listeners."""
    return True


async def async_unload_entry(hass, entry):
    """Leave all recorded commands intact."""
    return True
