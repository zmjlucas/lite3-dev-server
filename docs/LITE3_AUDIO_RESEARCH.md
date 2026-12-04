# Lite3 audio research

Research date: 2026-12-04. This note records a review of the local Lite3 SDK, vendor documentation, and selected public code. It does not establish the hardware or software state of a particular robot. The robot was not contacted and no audio was played.

The vendor manuals supplied locally under `docs/Lite3-sdk/` are not tracked by this repository. Their paths below identify the copies reviewed for this note.

## Findings

The vendor documents a robot speaker and a command to switch it on, switch it off, or request its state. The reviewed vendor sources do not specify an interface for sending a sound file or arbitrary audio samples to that speaker. Speaker wiring, the sound card, and the playback device for this robot remain to be confirmed. The local Lite3 Pro user manual, page 15, in `docs/Lite3-sdk/Lite3产品手册/page2.png` describes the app's speaker switch. The [vendor's advanced motion interface](https://developer.deeprobotics.cn/docs/lite3/interfaces/control/advanced/#%E8%AF%AD%E9%9F%B3%E6%8E%A5%E5%8F%A3%E4%B8%8E%E5%96%87%E5%8F%AD%E6%8E%A5%E5%8F%A3) describes the control command.

The vendor's [compute platform page](https://developer.deeprobotics.cn/docs/lite3/guide/software/compute/) describes two onboard computers: an RK3588 motion host and a Jetson Xavier NX perception host. The local perception guide `docs/Lite3-sdk/绝影Lite3感知开发指南.md`, section 1, associates that perception host with the Pro and LiDAR editions. The installed hardware version on this robot remains to be confirmed. These sources do not identify which host has the speaker's audio output connection. A control command handled by the motion host does not by itself establish the audio wiring.

## Vendor speaker command

The local motion host communication interface V1.1.0, `docs/Lite3-sdk/绝影Lite3运动主机通讯接口.md`, sections 1.1.1 and 1.2.10, and the [online advanced motion interface](https://developer.deeprobotics.cn/docs/lite3/interfaces/control/advanced/#%E8%AF%AD%E9%9F%B3%E6%8E%A5%E5%8F%A3%E4%B8%8E%E5%96%87%E5%8F%AD%E6%8E%A5%E5%8F%A3) specify:

| Purpose | Code | Value | Type |
| --- | --- | --- | --- |
| Turn speaker off | `0x2101030D` | `0` | `0` |
| Turn speaker on | `0x2101030D` | `1` | `0` |
| Request speaker state | `0x2101030D` | `2` | `0` |
| Report speaker state | `0x11050F08` | `0` = off, `1` = on | `0` |

The query packet uses the simple command format: three little-endian 32-bit words for code, value, and type. The default motion-control destination for this project is `192.168.1.120:43893` over UDP. The source format and port are specified by the [vendor communication architecture](https://developer.deeprobotics.cn/docs/lite3/guide/communication/architecture/#%E7%AE%80%E5%8D%95%E6%8C%87%E4%BB%A4) and the local interface, section 1.1.1. This offline example produces the query bytes without sending a packet:

```python
import struct

speaker_query = struct.pack('<III', 0x2101030D, 2, 0)
print(speaker_query.hex(' '))
# 0d 03 01 21 02 00 00 00 00 00 00 00
```

The vendor says the motion host reports data to the perception host by default. Receipt of a query response on a separate developer machine therefore depends on the actual feedback configuration. Changing that configuration would affect the existing data path and requires coordination with the active robot work. The documents do not establish the current robot's firmware version or speaker state. [Vendor communication architecture](https://developer.deeprobotics.cn/docs/lite3/guide/communication/architecture/#udp-%E9%80%9A%E4%BF%A1).

The nearby `0x21010C0A` voice command carries recognized motion-command values. The app performs speech recognition and sends those values to control movement; the vendor does not describe this command as an audio playback interface. The local V1.1.0 interface, section 1.2.10, says such movement can continue until a stop-voice command is sent. See the [online advanced interface](https://developer.deeprobotics.cn/docs/lite3/interfaces/control/advanced/#%E8%AF%AD%E9%9F%B3%E6%8E%A5%E5%8F%A3%E4%B8%8E%E5%96%87%E5%8F%AD%E6%8E%A5%E5%8F%A3).

## Audio examples and limits of evidence

The vendor's [Lite3 LLM training case](https://github.com/DeepRoboticsLab/Robot_Training_Cases/tree/main/Case11_New) links to [Lite3_LLM at commit `6af0356`](https://github.com/DeepRoboticsLab/Lite3_LLM/blob/6af0356f294727a1b14ce89cacd3581e86020d4e/llm_demo.py). Its `audio_record` function opens the default PyAudio input at 8 kHz, one channel, 16-bit samples and writes a WAV file. The calls to record and transcribe are commented out in the shown main loop. This is an input example; it does not identify an onboard microphone or provide a speaker output example.

An independent [EMOS Lite3 plugin](https://github.com/automatika-robotics/emos-plugin-lite3#audio-output) says its speaker is connected to the motion host. It describes streaming mono F32LE PCM at 24 kHz over UDP to port `5005`, with a GStreamer receiver started on the audio host and an ALSA sink. This is a third-party deployment design and a lead for investigation. The port, PCM format, rate, ALSA card, receiver availability, and host connection are not established as built-in vendor defaults or as properties of this robot. The receiving process is part of that example and must be running for its stream to play.

The reviewed vendor material does not establish the speaker model, physical wiring, ALSA device name, supported sample formats or rates, local player availability, a file-upload or streaming endpoint, volume controls, or whether other installed services share the device. These remain open questions. Once the active robot work permits inspection, read-only inventory of sound devices and current processes on the relevant hosts can help identify the audio path. Actual playback and coexistence with the running workload require separate validation.

## Current server and meter application

At dev-server commit `d8fa2c2`, the server runs on the perception host, normally `192.168.1.103`. That baseline has no audio playback or speaker-state endpoint. The speaker-switch implementation adds a receiver for `0x11050F08` replies; the code had not been deployed or verified on the robot when this note was written. Audio playback remains a separate open task. See [the server overview](DEV_SERVER.md), [the HTTP adapter](../src/lite3/server/http/server.py), and [the dog feedback decoder](../src/lite3/server/dog/state.py).

The separate `robo-comp` meter application at checkout commit `677f782` maps confirmed readings to three complete Chinese WAV files. Each file is mono, 16-bit PCM at 22,050 Hz and lasts about 3.1–3.2 seconds. Its audio worker can send a WAV over a pre-established SSH connection to `aplay -t wav` on a selected host. Its default target is the perception host. An optional ALSA device name can be supplied. The application's `available` indicator checks for the local SSH executable; it does not confirm that remote `aplay` or a speaker is available. A successful player exit also cannot establish that a person heard the result. See `meter_inspection/audio.py`, `meter_inspection/audio/README.md`, and `meter_inspection/runtime.py` in that checkout.

The meter project's `docs/METER_OFFLINE_VALIDATION.md` records local process-based checks. Robot-side `aplay`, its sound card, SSH playback, audible output, and the effect of cancellation have not been established by those checks. These statements describe the files inspected on 2026-12-04; the other checkout is active and may change.

## Candidate server integration

The recommended first step is to identify the host and ALSA device that can actually drive this robot's speaker. The integration depends on that observation:

| Observed audio path | Candidate implementation | Required evidence |
| --- | --- | --- |
| Speaker output is accessible on the perception host | The dev server can enqueue a known WAV and run a local player against the confirmed ALSA device. | A short WAV is audible from the robot while played under the server's service account. |
| Speaker output is accessible on the motion host | The dev server can forward a known WAV to a player on that host, for example through a pre-established SSH connection available to its service account. A separate audio receiver is another possibility if installed deliberately. | Motion-host access, player and device are available, the chosen transport works from the service context, and the existing workload remains usable. |
| Neither host exposes the built-in speaker for playback | Identify a vendor-supported output path or use a separate confirmed speaker/audio device. | Vendor guidance or an observed playback path on this unit. |

For the existing meter states, start with the three prepared WAV files. A later server API could accept a request such as `POST /api/audio/play` with `{"clip": "meter.normal"}`, queue one playback at a time, and expose queued, playing, completed, or failed states. This is a proposal; these endpoints do not exist today. If arbitrary text is needed, first synthesize it into audio on a chosen host or service, then provide the resulting audio to the playback path. ALSA receives audio samples; it does not turn text into speech.

The dev server runs as the deployment user in a systemd service. Its audio permissions and session environment must be checked in that context; an interactive SSH playback alone does not prove that the service can use the same device. See the [service installer](../src/lite3/tools/remote/install_service.py). Playback should run outside the camera and control handling paths. Keep playback errors visible and distinguish an accepted request, player completion, and human-confirmed audibility.

## Later hardware checks

Perform these checks only when they can be coordinated with the ongoing meter work. This investigation did not connect to either host, play a sound, change a speaker setting, change feedback routing, or restart a service.

1. Connect to each host using the existing network path: `ysc@192.168.1.103` for perception and `ysc@192.168.1.120` for motion. The vendor documents both host addresses and motion-host SSH access. [Network configuration](https://developer.deeprobotics.cn/docs/lite3/guide/software/network/); [Motion SDK connection guide](https://github.com/DeepRoboticsLab/Lite3_MotionSDK/blob/main/README_ZH.md#4-%E7%A1%AE%E5%AE%9A%E8%BF%90%E5%8A%A8%E4%B8%BB%E6%9C%BA%E5%9C%B0%E5%9D%80%E7%94%A8%E6%88%B7%E5%90%8D%E5%92%8C%E5%AF%86%E7%A0%81).
2. On each host, record `hostname`, `command -v aplay`, `cat /proc/asound/cards`, `aplay -l`, `aplay -L`, `ls -l /dev/snd`, and `id`. Commands may be unavailable on a host. These checks list devices and permissions without deliberately playing audio. `aplay -l` lists hardware playback devices; `aplay -L` lists PCM names. [ALSA aplay source](https://github.com/alsa-project/alsa-utils/blob/master/aplay/aplay.c).
3. After a candidate path is identified, play one prepared WAV on that host and have a person confirm where the sound comes from. If the default output fails, select a confirmed PCM using `aplay -D DEVICE FILE.wav`; `plughw` can adapt the file format to the selected hardware. Use the actual device name from the inventory. [ALSA PCM naming](https://alsa.alsa-project.org/alsa-doc/alsa-lib/pcm.html#pcm_names).
4. Check the speaker's documented state through an agreed method if playback needs it. The new dev-server query and response decoder require deployment and hardware validation. Avoid changing the motion host's feedback destination while another task uses it.
5. Repeat playback in the intended server-service context. Check the result status, audibility, overlap, cancellation, and coexistence with other audio users. Record host, device, WAV format, player output, and observed latency. Select the integration path from the measured result.
