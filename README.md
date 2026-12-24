# hass-elgordo

<img src="custom_components/elgordo/brand/icon%402x.png" alt="Golden lottery ball with a Santa hat" width="160">

[![Static Badge](https://img.shields.io/badge/HACS-Custom-41BDF5?style=for-the-badge&logo=homeassistantcommunitystore&logoColor=white)](https://github.com/hacs/integration)
![GitHub Downloads (all assets, all releases)](https://img.shields.io/github/downloads/miggi92/hass-elgordo/total?style=for-the-badge)
![GitHub Release](https://img.shields.io/github/v/release/miggi92/hass-elgordo?style=for-the-badge)
![GitHub License](https://img.shields.io/github/license/miggi92/hass-elgordo?style=for-the-badge)
![GitHub Repo stars](https://img.shields.io/github/stars/miggi92/hass-elgordo?style=for-the-badge)

Home Assistant integration for the Spanish Christmas Lottery "El Gordo". It
tracks your tickets and those of your family, shows the drawn main prizes and
fires events you can turn into notifications.

- One prize sensor per ticket, optionally with the owner's name
- Sensors for all 13 main prizes (first to fifth prize), updated during the draw
- Sensors for the total prize, the draw status, the number of drawn main prizes, the
  main prize reported last and the last successful update
- Events for every drawn main prize and every winning ticket

On draw day the main prizes come from the
[lottery page of RTVE](https://www.rtve.es/loterias/loteria-navidad/). Otherwise the
integration uses the El Pais lottery API and, if that has no results for the current
draw, the community-run
[backup API by pclemente](https://github.com/pclemente/NumerosLoteriaNavidad), which
also provides the ticket prizes.
Always check a win against the official list of Loterias y Apuestas del Estado.

## Installation

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=miggi92&repository=hass-elgordo&category=Integration)

### HACS (recommended)

1. Open HACS
2. add this repository as a custom repository
3. search for "El Gordo" in the HACS store
4. install the integration
5. restart Home Assistant

### Manual

Copy the `custom_components/elgordo` folder to your Home Assistant `custom_components` folder. Then restart Home Assistant.

## Configuration

1. Go to **Settings > Devices & services > Add integration** and search for
   "El Gordo".
2. Enter your five-digit ticket numbers separated by commas. Add an optional
   name after a colon, for example `12345:Mum, 23456:Dad, 34567`.
3. Select the ticket type. It applies to every configured number:
   - **Décimo**: one tenth of a ticket (20 EUR), the most common format
   - **Billete**: a full ticket (200 EUR)

Use **Configure** on the integration to change the tickets later.

The El Pais API is expected to report prizes per billete, so décimo sensors
display one tenth of that amount.

## Updates

On draw day (22 December, 08:00 to 16:00 Spanish time) results are polled every
two minutes, and every 30 minutes during the rest of that day. On all other days there is
one poll per day, or one per hour after a failed request. While RTVE reports the running draw, its
page is read every 30 seconds until all main prizes are drawn. Main prizes appear shortly after RTVE
publishes them. Ticket prizes can take longer: the backup API caches results for up to 10 minutes, and its complete prize
list is downloaded, so your ticket numbers are not sent to it. The `data_source`
attribute of the main prize sensors shows the source: `rtve`, `live_api`,
`backup_api` or `stored_results`. During the draw, a ticket prize of `0 EUR` is provisional.

The draw status is `not_started`, `running` or `finished`. It changes to `finished`
when the backup API reports the end of the draw, at the latest on the next day. The
main prize reported last is only known for prizes the integration announced itself
since version 0.0.19.

The progress, the current table (tabla) and the expected end are calculated, because
no source publishes them. The integration counts the drawn prize balls in the list of
the backup API, which lags about 10 minutes behind the draw. The expected end is an
estimate based on the average pace so far.

## Notifications

The integration fires these events once per result, also across restarts:

| Event | Fired when | Data |
| --- | --- | --- |
| `elgordo_main_prize_drawn` | A first to fifth prize is drawn | `rank`, `number`, `prize`, `ticket_type`, `own_ticket`, `owner`, `draw_year` |
| `elgordo_ticket_won` | A configured ticket wins, or its prize increases | `ticket`, `owner`, `prize` (total), `ticket_type`, `draw_year` |

`prize` is the amount in euros for one ticket of the configured type.

Example automation. Replace `notify.notify` with your own notify action, for
example `notify.mobile_app_<device>`:

```yaml
alias: El Gordo notifications
mode: queued
max: 50
triggers:
  - trigger: event
    event_type: elgordo_ticket_won
    id: won
  - trigger: event
    event_type: elgordo_main_prize_drawn
    id: main
actions:
  - choose:
      - conditions:
          - condition: trigger
            id: won
        sequence:
          - action: notify.notify
            data:
              title: "🎉 El Gordo: Gewinn!"
              message: >-
                {{ trigger.event.data.owner or 'Dein Los' }}
                ({{ trigger.event.data.ticket }}) gewinnt
                {{ trigger.event.data.prize }} €
    default:
      - action: notify.notify
        data:
          title: "🎄 El Gordo: {{ trigger.event.data.rank }}. Preis gezogen"
          message: >-
            {{ trigger.event.data.number }}
            ({{ trigger.event.data.prize }} €)
            {{ '– das ist euer Los!' if trigger.event.data.own_ticket else '' }}
```

## Result fallback

The integration normally displays the current draw reported by one of its
sources. Outside the draw period, they may respond without current results. Every complete draw summary is stored by Home Assistant. In that case,
the main prize sensors continue to display the most recently
stored draw and expose `data_source: stored_results` and its `draw_year` as state
attributes. The verified 2025 results are used only until the integration has
stored its first complete API response.

Ticket prize sensors are generally unavailable while the fallback is active.
The built-in 2025 fallback includes the verified result for ticket `27133`, so
that sensor reports `0 EUR`. Other tickets remain unavailable because reporting
`0 EUR` without checking the complete prize list would be misleading.
