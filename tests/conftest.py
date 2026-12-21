"""Run against Home Assistant's real test fixtures."""

from pathlib import Path

import pytest

import custom_components

# Load the standalone learner without adding a second domain to the HACS package.
custom_components.__path__.append(
    str(Path(__file__).parents[1] / "learner/custom_components")
)


@pytest.fixture
def fan_config():
    def action(command):
        return [
            {
                "action": "remote.send_command",
                "data": {"entity_id": "remote.bedroom", "command": command},
            }
        ]

    return {
        "name": "Bedroom Fan",
        "speed_count": 10,
        "command_delay": 0,
        "startup_delay": 0,
        "power_on_percentage": 10,
        "wrap_increase": False,
        "wrap_decrease": False,
        **{key: action(key) for key in ("turn_on", "turn_off", "increase", "decrease")},
    }
