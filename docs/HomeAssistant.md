# Home Assistant

Minabox can announce itself to Home Assistant over MQTT discovery. The box then
appears there as one device with its own entities, and a bedtime routine can
dim the light and start the sleep timer in the same step.

It is **off by default**. Switch it on under *Settings → Network → Home
Assistant*.

## What you need first

Home Assistant has to talk to the MQTT broker **the box runs**, because that is
where the box publishes. Two ways:

- **Point Home Assistant at the box** — if Home Assistant has no MQTT
  integration yet. Add it with the box's address and port 1883, no username or
  password. Simplest, and enough if you have no other MQTT devices.
- **Bridge the two brokers** — if Home Assistant already runs MQTT for other
  devices. See below.

The backend itself never connects to a second broker, deliberately: that would
mean storing another set of credentials inside the service. Bridging is
Mosquitto's own job and it does it better.

### "single_instance_allowed"

Home Assistant allows exactly **one** MQTT integration. If adding it answers
`single_instance_allowed`, you already have one — and if other devices hang off
it (Zigbee2MQTT, Tasmota, …), do **not** repoint it at the box: that would cut
every one of them off. Bridge instead.

### Bridging the box into your broker

The box connects outwards, so nothing has to be opened towards it, and your
Home Assistant side stays untouched. On the box:

```bash
cd infrastructure/mosquitto/config/conf.d
cp bridge.conf.example bridge.conf
```

Fill in the four values marked `CHANGE` in `bridge.conf` — the other broker's
address and port, and an account on it. For the Mosquitto add-on that account
is a Home Assistant user; make one for the box rather than reusing your own.
Then:

```bash
docker compose restart mqtt
```

`bridge.conf` is git-ignored, because it carries that password.

What crosses over is only the discovery message, the four state topics and the
commands coming back — the rest of the box's traffic stays on the box. A wrong
address is a warning, not a fatal error: the broker keeps running and retries,
and the box's own services never notice, because they talk to their local
broker either way.

Check that it took:

```bash
docker logs minabox-mqtt | grep -i bridge
```

`Connecting bridge` followed by no error means it is up. `Name does not
resolve` means the address is wrong; a `Connection Refused` means the port or
the credentials are.

## Switching it on

*Settings → Network → Home Assistant → Announce the box to Home Assistant.*

The **discovery prefix** below it only matters if you changed the prefix in
Home Assistant; the default is `homeassistant` on both sides. The box picks the
setting up within half a minute — no restart.

The device appears in Home Assistant under *Settings → Devices & services →
MQTT*. Turning the switch off again removes it.

## What you get

| Entity | Type | What it is |
| --- | --- | --- |
| Playback | sensor | `playing`, `paused`, `stopped` or `error` |
| Title, Artist | sensor | what is running right now; empty when nothing is |
| Volume | number | the slider, within the limits set under *Sound* |
| Mute | switch | |
| Play / pause, Stop, Next, Previous | button | |
| Temperature | sensor | the board temperature, same reading the diagnostics page shows |
| Listening time today | sensor | minutes, including the track currently running |
| Daily limit | switch | the parental daily limit, on or off |
| Usage windows | switch | the allowed-times rule, on or off |

**Why not one media player card?** Home Assistant's MQTT integration has no
`media_player` platform — the platforms it supports are sensor, number, switch,
button and the like. The box publishes what it can, and the entities above are
the honest result. If you want a player card, you can build a
[template media player](https://www.home-assistant.io/integrations/template/)
in Home Assistant on top of these entities; the box cannot publish one for you.

## What Home Assistant cannot do

**It cannot start content.** There is no "play this playlist" command. The
buttons carry on with what a card has already started, and that is the whole
point: anything able to reach the broker could otherwise play whatever it liked
at three in the morning, past the usage windows.

The two switches that *do* change something — the daily limit and the usage
windows — are the ones a parent would want on their phone anyway. They write
the same settings the web interface writes.

## Security, plainly

MQTT on the box is not authenticated. While the announcement is on, anything on
your network that can reach the broker can change the volume, pause playback
and **switch the daily limit off**. That is a trade you may be entirely happy
with on a home network; it is worth making knowingly, which is why the setting
is off until you turn it on.

## When nothing shows up

| Symptom | Look at |
| --- | --- |
| No device in Home Assistant | Is Home Assistant's MQTT integration pointed at the box's broker, or is the bridge up (`docker logs minabox-mqtt \| grep -i bridge`)? Is the discovery prefix the same on both sides? |
| The device is there but greyed out | The availability topic says `offline` — the backend is down or cannot reach the broker. *Settings → Technical details → Diagnostics* shows its state. |
| Temperature says "unknown" | The box has no host-helper key, so no temperature is being sampled at all. The diagnostics page shows the same gap. |
| Everything is stale | The backend refreshes every 30 seconds; playback state is immediate. If nothing moves at all, check the broker. |

A copy of what the box published is in the diagnostics package
([DebugExport.md](DebugExport.md)), under the recorded MQTT traffic.
