# FlixBus timetable (built file)

`flixbus.zip`, `city_stops.json` and `info.json` are built from FlixBus's open GTFS feed by
`scripts/build_flixbus_feed.py`. The app reads only these files (a few MB), never the full
52 MB feed, so it fits the 512 MB of the free Render instance. Until the three files exist,
the FlixBus provider is left out and coaches come from BlaBlaCar Bus or the demo data.

Refresh them from the repository root:

    python scripts/build_flixbus_feed.py

then commit the three files. `info.json` records the build date and the last day the timetable
covers; a search for a later day gets the status "not published".

- Source: https://transport.data.gouv.fr/datasets/flixbus-horaires-theoriques-du-reseau-europeen
- Licence: Open Database Licence (ODbL). Attribution is required: the data sources page
  (#94) must credit FlixBus and the ODbL.
- What is kept: the stops within 12 km of a supported city, the trips that call at two or more
  of them (only those calls) and their calendar. Journeys are direct or with one change at the
  same stop. There are no fares.

The feed declares its times in UTC. The file keeps them in UTC and the app shows them in local
time, so a departure keeps its local hour when the clocks change in March.
