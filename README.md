# Informant

A trading informant and co-pilot for leveraged exchange-traded products. It watches, proposes and records. It never places an order and never enforces a position size.

The scope lives in the Claude doc "Informant scope". This repository is a new project and takes nothing from the Boardroom.

## Layout

| Folder | What it holds |
| --- | --- |
| `engine/` | The Python service that will run on Fly.io: collectors, the bar store and the journal data model |
| `web/` | The web app for Vercel. Empty until roadmap step 5 |

## What is here so far (roadmap step 1)

| File | Purpose |
| --- | --- |
| `engine/informant/tracked.yaml` | The tracked products agreed on 25 December 2026: 94 symbols across commodities, indices, single stocks, futures and underlyings |
| `engine/informant/registry.py` | Loads the list and refuses malformed or duplicate rows |
| `engine/informant/store.py` | Minute-bar store: one Parquet file per symbol per UTC day, safe to write twice |
| `engine/informant/collect.py` | The nightly collector, with a run log |
| `engine/informant/import_csv.py` | Loads the Colab backfill files into the store |
| `engine/informant/models.py` | The journal data model: cards, prompts, replies, fills, outcomes, headlines and events |
| `engine/informant/scheduler.py` | Keeps the machine alive and runs the collector daily at 22:30 UTC, catching up at start-up if a run was missed |
| `engine/Dockerfile`, `engine/fly.toml` | The Fly.io deployment: one small machine, no public address, a volume at `/data` |
| `engine/tests/` | 23 tests covering all of the above |

## Running it

```
cd engine
pip install -r requirements-dev.txt
python -m pytest                      # run the tests
python -m informant.collect           # collect minute bars for every tracked symbol
python -m informant.collect --report  # show the last seven runs and how many were clean
python -m informant.import_csv <folder with the Colab CSV files>
```

Bars are written under `data/` unless `INFORMANT_DATA_DIR` points elsewhere. That folder is not committed.

A run is clean when no symbol failed and every required symbol returned bars. Lines marked `on_request` in `tracked.yaml` are not required, because they can go a week without a trade. Roadmap step 1 is proved by seven clean nightly runs.

## Deploying to Fly.io

Run these once, from the `engine` folder, after `fly auth login`:

```
fly apps create informant-rajr013
fly volumes create informant_data --app informant-rajr013 --region lhr --size 3
fly deploy --ha=false
```

Then check it:

```
fly logs
fly ssh console -C "python -m informant.collect --report"
```

The first start runs the collector straight away and backfills up to 28 days. After that it runs daily at 22:30 UTC. To deploy a later change, run `fly deploy --ha=false` again; the volume and its data stay.

If the app name is taken, pick another and change `app` in `engine/fly.toml` to match.

## Known limits

- The collector's call to Yahoo is the same call that worked in Colab on 25 December 2026, but it has not been run from Fly.io. Yahoo publishes no rate limits and may throttle a cloud address. The first `fly logs` after deploying will show whether it does.
- The Docker image has not been built outside Fly.io.
- Yahoo's terms describe its data as informational. Whether they allow this personal use is on the scope's list to confirm.
- Dated futures contracts in `tracked.yaml` (for example `CLH27.NYM`) must be replaced by hand as they roll, until the registry in step 2 tracks contracts itself.
- The journal data model is defined and tested on SQLite. No Postgres database exists yet.

## Rules

- No keys, tokens or passwords in this repository. They go into Fly.io's secret store.
- Every timestamp is stored in UTC and shown in the reader's own time zone.
- The journal is append-only. A correction is a new row that names the row it supersedes.
