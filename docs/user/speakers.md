# Speakers

The SDK can turn the robot's speaker on or off and request its switch state. The service must use hardware control mode. These commands do not take a control lease.

!!! note "Audio playback"
    The speaker switch controls the robot's speaker setting. Custom speech and audio files need a separate playback path.

## Turn the speaker on or off

Use `DevClient` to turn the speaker on:

```python
from lite3.sdk import DevClient

robot = DevClient("http://192.168.1.103:8080")
robot.set_speaker(True)
```

Use `robot.set_speaker(False)` to turn it off. Replace the example URL with your service address. For an SSH tunnel, see [Set up an SSH tunnel](index.md#set-up-an-ssh-tunnel).

!!! note "Command and feedback"
    A successful call means that the local UDP socket accepted the command. Check the speaker state and the robot to confirm the result. The switch and its feedback require validation on your robot.

## Read the speaker state

Request a state update, then read the latest response:

```python
from lite3.sdk import DevClient

robot = DevClient("http://192.168.1.103:8080")
robot.query_speaker()
state = robot.speaker_status()
print("Speaker enabled:", state.enabled)
print("Feedback age in seconds:", state.age_s)
```

The query returns after the service sends the request. A response can arrive later. If `state.enabled` is `None`, call `robot.speaker_status()` again after a short delay.

| Value | Meaning |
| --- | --- |
| `True` | The last speaker response reported that the switch was on. |
| `False` | The last speaker response reported that the switch was off. |
| `None` | The service has no speaker response to report. |

`state.age_s` is `None` until a response arrives. Its value includes time that the response may have spent in the receive queue. A successful switch or query command clears the previous response. The robot's protocol does not identify which request caused a response.

## Connection faults

The service receives speaker responses through the dog feedback receiver. The robot must send its feedback to the service host on the configured UDP port. The default port is `43897`. If ROS uses that port, configure passive capture on the receiving interface. See [Dog feedback](browser-console.md#dog-feedback) and [Connection faults](troubleshooting.md#connection-faults).

| Symptom | Action |
| --- | --- |
| `enabled` stays `None` | Check the feedback destination and receiver configuration. Then request the state again. |
| A switch or query call reports that control is unavailable | Check that the service uses hardware control mode. |
| The SDK reports an incompatible control protocol | [Update the SDK and service together](sdk-cli.md#upgrade-to-0130). |

For the HTTP endpoints and command details, see [Speaker switch](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#speaker-switch).
