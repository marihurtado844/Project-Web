# FlixBus timetable (built file)

`flixbus.zip`, `city_stops.json` and `info.json` are built from FlixBus's open GTFS feed by
`scripts/build_flixbus_feed.py`. The app reads only these files (about 1.4 MB), never the full
52 MB feed, so it fits the 512 MB of the free Render instance. Until the three files exist,
the FlixBus provider is left out and coaches come from BlaBlaCar Bus or the demo data.

Refresh them from the repository root:

    python scripts/build_flixbus_feed.py

then commit the three files. `info.json` records the build date and the last day the timetable
covers; a search for a later day gets the status "not published".

- Source: https://transport.data.gouv.fr/datasets/flixbus-horaires-theoriques-du-reseau-europeen
- Licence: Open Database Licence (ODbL). Attribution is required: the data sources page
  (#94) must credit FlixBus and the ODbL.
- What is kept: every trip that calls at a stop within 12 km of a supported city, with all its
  calls (so a change can happen in any city, not only ours), and its calendar: about 8,300
  trips. The app searches direct journeys and journeys with one change at the same stop; a
  journey with two changes is left to FlixBus's own page, which the result links to. There
  are no fares. Loaded, the timetable takes about 35 MB; a test fails above 60 MB.

The feed declares its times in UTC. The file keeps them in UTC and the app shows them in local
time, so a departure keeps its local hour when the clocks change in March.
