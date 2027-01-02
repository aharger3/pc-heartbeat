pc-heartbeat: the PC pushes heartbeat.txt every 10 min. watch.yml runs watch.py, which sends one ntfy alert when a run finds 2 h or more of silence and one "back" message on return. state.json remembers what was sent.

Planned outage: set the repo secret `PLANNED_OFF` to `start/end` (ISO times with a zone, max 7 days, comma separated for more than one). No alert inside that time; a PC still dark afterwards alerts normally.

Tests (send nothing): `python -m pytest test_watch.py`
