# hass-elgordo

[![Static Badge](https://img.shields.io/badge/HACS-Custom-41BDF5?style=for-the-badge&logo=homeassistantcommunitystore&logoColor=white)](https://github.com/hacs/integration)
![GitHub Downloads (all assets, all releases)](https://img.shields.io/github/downloads/miggi92/hass-elgordo/total?style=for-the-badge)
![GitHub Release](https://img.shields.io/github/v/release/miggi92/hass-elgordo?style=for-the-badge)
![GitHub License](https://img.shields.io/github/license/miggi92/hass-elgordo?style=for-the-badge)
![GitHub Repo stars](https://img.shields.io/github/stars/miggi92/hass-elgordo?style=for-the-badge)

El Gordo Home Assistant Component

During setup, enter one or more five-digit ticket numbers and select whether
they are décimos or full billetes. The selected ticket type applies to every
configured number. The El Pais API reports prizes per billete; décimo sensors
therefore display one tenth of that amount. Existing configurations default to
the commonly used décimo.

Add an optional name to each number after a colon to track the tickets of your
family, for example `12345:Mum, 23456:Dad, 34567`. The name is shown in the
sensor name and in the `owner` attribute.

On draw day (22 December, 08:00 to 16:00 Spanish time) results are polled every
two minutes, otherwise every 30 minutes. Main prizes appear as soon as they are
drawn. During the draw, a ticket prize of `0 EUR` is provisional.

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

The integration normally displays the current draw reported by the El Pais
lottery endpoint. Outside the draw period, the endpoint may respond without any
results. Every complete draw summary is stored by Home Assistant. In that case,
the five drawn main prize number sensors continue to display the most recently
stored draw and expose `data_source: stored_results` and its `draw_year` as state
attributes. The verified 2025 results are used only until the integration has
stored its first complete API response.

Ticket prize sensors are generally unavailable while the fallback is active.
The built-in 2025 fallback includes the verified result for ticket `27133`, so
that sensor reports `0 EUR`. Other tickets remain unavailable because reporting
`0 EUR` without checking the complete prize list would be misleading.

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