# TODO

## Synoptic station layer

The code is in place (`skireport/sources/synoptic.py`, the "Synoptic stations" option in the Snow depth section) but
has never run against the real API.

- [ ] Get a Synoptic token and save it to `~/.synoptic_token` for local runs, then as the `SYNOPTIC_TOKEN` repository
      secret.
- [ ] Test what a free account returns: how many stations in the box report snow depth, which networks, whether any
      come back restricted, and how current the readings are.
- [ ] Check Synoptic's terms allow showing the readings on a public site.
- [ ] Look at the layer on the map and in the +48h view (observations only, labeled "no forecast").

## Monitoring and visibility into broken data sources and parsing

Today a failed source only shows as a name in "Unavailable this week" (email) or "Unavailable in this update" (site),
and a page that changes shape can parse to wrong values without failing at all (the Summit Pass parking lot read as an
open lift).

- [ ] Get notified when a scheduled build fails or a source drops out, instead of noticing it on the site.
- [ ] Catch parsers that succeed but return nonsense: empty results, sudden drops in station or lift counts, values out
      of range.
- [ ] Show each source's freshness (when it last returned good data), not only whether it failed this run.
- [ ] Watch the scraped pages most likely to change: resort and grooming pages, NWAC station pages, WSDOT and TripCheck.

## Testing to catch data failures

The Dec 11 build lost the SNOWPACK layer because NOMADS had deleted the HRRR hours it asked for (it keeps only
today and yesterday, UTC), and SNOTEL scoring timed out on one oversized request. Nothing in the code was wrong in a
way a unit test could see; it depended on the time of day and another service's limits.

- [ ] Edge-case tests for time windows and service limits, like the midnight-UTC HRRR window test: the +48h forecast
      window, the SNOTEL reading dates scores are compared against, request sizes.
- [ ] A full-build test against saved inputs: record one build's responses from every source and replay them through
      the whole build, to catch wiring breaks (a changed signature, a missing field, a layer silently dropping out).
- [ ] A daily live check of every source: call each one the way a build does, check the response looks sane, and
      alert on failure (ties into the monitoring section above).
- [ ] Treat a vanished layer as a failure: if a layer worked last build and is missing now, mark the run failed or
      notify, instead of publishing without it and listing it under "Unavailable".

## Is the base of the app good infrastructure to build on?

Review the foundation before adding much more.

- [ ] GitHub Actions and Pages as the whole platform: build time (SNOWPACK now takes about 2 hours per run), the
      SNOWPACK state in the Actions cache, Pages size and limits.
- [ ] Code structure: how `report.py` and `dashboard.py` have grown, and whether the email, the dashboard and the
      model layers should be separate jobs.
- [ ] Site: one large `app.js` with no build step, and reliance on Leaflet internals (the layers menu overrides the
      private `_update`).
- [ ] Dependencies and reproducibility: unpinned Python requirements; SNOWPACK and MeteoIO compiled from source.
- [ ] Testing: unit tests cover rules and parsers, but nothing runs a whole build against saved inputs.

## SNOWPACK layer

- [ ] Check SNOWPACK against SNOTEL before trusting it. Watch the scores in the depth legend for a few weeks (Now and
      +48h), then decide whether HRRR's precipitation needs scaling, as Avalanche Canada's work with HRDPS found.
- [ ] Plan for cache eviction. GitHub drops a cache that goes unused for 7 days, so if builds stop for a week
      mid-season (failures, or the snow gate skipping builds), every cell quietly restarts from SNODAS: depth
      jumps to SNODAS's, the season's layering (crusts, facets) is lost, and SNOWPACK's scores look unusually
      good for a few days. Detect a restart and say so on the site (the click popup's "Modeled since" date is
      the only sign today); leave the first days after a restart out of the scores. Between seasons this is
      expected and harmless.
- [ ] Watch the saved snowpack's size (`snowpack-state.json.gz`): 54 MB after two days, and it grows as layers
      build up through the winter.
- [ ] Show SNOTEL scores per station: markers with each layer's predicted depth against the measured depth.
- [ ] Backfill the season. SNOWPACK's layering only starts Dec 9; running it from October needs archived HRRR
      weather (NOMADS keeps two days; the archive has whole-country files only).

## Places and data

- [ ] Methow Trails: decide whether to keep the point at the Mazama trailhead (2,111 ft, often modeled thin) or
      move it to where the grooming is (Rendezvous or Sun Mountain).
- [ ] Friday evening summit check. The Thursday 6 AM email judges Saturday and Sunday summit windows from
      forecasts two to three days out. A Friday evening run (around 5 PM) would recheck the weekend's summit
      weather and avalanche forecasts with the newer runs, and send a short email only when something changed:
      a good window appeared, disappeared, or moved between days. Same fixed template and rules as the Thursday
      email, nothing generated; no email when nothing changed.
- [ ] Email parity: the email's summit strips leave out the freezing level and the nearest station's reading that
      the site's summit pages show.

## Housekeeping

- [ ] Keep an eye on request volume to NOAA: each build now makes about 170 HRRR requests to NOMADS, which rate
      limits heavy users.
- [ ] Email on phones: the zone tables are wider than a phone screen.
