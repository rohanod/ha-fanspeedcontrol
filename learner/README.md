# IR Slot Learner

Teach a blaster four commands, one at a time. Recordings live on the blaster. Each playback uses a switch ON command or a button press, even when the switch already shows ON.

## Install locally

Copy `learner/custom_components/ir_slot_learner` into Home Assistant’s `/config/custom_components/`. For NanoC6 training and fan playback, also copy the updated `custom_components/fan_speed_control` from this checkout. Restart Home Assistant. Manual learning and playback tests work without Fan Speed Control.

## Map the blaster

Open **Settings → Devices & services → Add integration → IR Slot Learner**. Give the profile a name and choose the first playback switch. Review the suggested targets. For Battery IR, use the following mapping.

| Command | Playback | Learning control |
|---|---|---|
| Power toggle | `switch.battery_ir_switch1` | `select.battery_ir_switch1_on` |
| Speed up | `switch.battery_ir_switch2` | `select.battery_ir_switch2_on` |
| Speed down | `switch.battery_ir_switch3` | `select.battery_ir_switch3_on` |
| Oscillation toggle | `switch.battery_ir_switch4` | `select.battery_ir_switch4_on` |

For other models, select a dedicated learn button or a selector supporting `study`. Leave the learning control blank to arm the blaster by hand. A device that only accepts raw IR data needs a separate way to expose each saved command as a switch or button.

Choose **Bedroom Fan** and the **NanoC6** emitter as the optional source pair. This sends the original power-on, up, down or oscillation capture from the fan’s saved Broadlink `b64:` codes. Leave both fields empty for a physical remote. Saving sends nothing. Use **Reconfigure** to change the mapping later.

## Record and verify

1. Open **IR Slot Learner → Configure**. If power already shows **registered**, keep it. Start with **Speed up**.
2. Aim NanoC6 at the blaster, away from the fan. Select **Learn this ON slot** and submit. If the blaster is manual, put it into learning mode yourself.
3. When the selector reports **study**, choose **Send once** or press the matching physical button. Use **Refresh** to check registration. For manual controls, check the blaster itself.
4. Aim the blaster at the fan. **Test playback once** sends a real command. Test speed up twice to check repeated ON presses. If the device suppresses repeats, use a momentary playback button or the original remote.
5. Go back to record the remaining commands. Close the panel when finished. Testing can change the physical fan without changing its tracked state. Restore the starting state or use `fan_speed_control.sync_state` before normal use.

## Use the recordings

Open **Fan Speed Control → Configure → Use learned slots or restore original remote**. Select the tested profile. Both power directions use the same ON slot, as do both oscillation directions. OFF recordings and unused slots stay untouched.

Fan Speed Control copies the targets. Reapply the profile after remapping. Removing the learner leaves playback intact. Choose **Original remote and codes** to undo the switch.
