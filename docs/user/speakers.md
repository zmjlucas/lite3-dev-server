# Speakers

Use `DevClient` to turn the speaker on or off and check the last reported setting. The switch controls whether the speaker is enabled. To play a sound or speech, your application needs a separate audio player.

The service must be in `hardware` mode to send a switch command or request a new reading. Both calls leave the dog and arm control lease available.

## Turn the speaker on or off

Run this example to enable the speaker. To disable it, change `True` to `False`.

```python
from lite3.sdk import DevClient

with DevClient("http://192.168.1.103:8080") as robot:
    robot.set_speaker(True)
```

When the call returns, the service has sent the request. [Read the speaker state](#read-the-speaker-state) to check the reported setting. Check the speaker on the robot if you need to confirm that sound is audible.

## Read the speaker state

Send one query, then check for a reply. A reply can arrive after `query_speaker()` returns. This example checks up to ten times with a short delay between reads.

```python
import time
from lite3.sdk import DevClient

with DevClient("http://192.168.1.103:8080") as robot:
    robot.query_speaker()
    for _ in range(10):
        state = robot.speaker_status()
        if state.enabled is not None:
            print("Speaker enabled:", state.enabled)
            print("Feedback age (s):", state.age_s)
            break
        time.sleep(0.1)
    else:
        print("No speaker reply received.")
```

`True` means the last reply reported the switch on. `False` means it reported the switch off. Until a reply arrives, `enabled` and `age_s` are both `None`.

!!! tip "Wait for the reply"
    Each successful switch or query clears the previous reading. Repeating `query_speaker()` in the loop can clear the reply you want to read. Call `speaker_status()` for each check.

Replies carry no request ID. If several programs change the switch, the latest reply can belong to a different request. Check `age_s` and coordinate with the other operator.

## Connection faults

| Symptom | What to check |
| --- | --- |
| `enabled` stays `None` | Check [dog feedback](browser-console.md#dog-feedback). Speaker replies use the same receiver. Verify the destination `192.168.1.103` and UDP port `43897`. See [Connection faults](troubleshooting.md#connection-faults) if ROS uses the port. |
| `Speaker control is unavailable` | Check the [service mode](index.md#check-the-connection). The service needs `hardware` mode to send requests. |
| Incompatible control protocol | [Update the SDK and service together](sdk-cli.md#upgrade-to-0140). |

For the HTTP endpoints and reply format, see [Speaker switch](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#speaker-switch).
