# VirtualDVDShelf
This is for my class Software Practicum 52520. This is a web based app that allows users to view a 3D version of  physical DVD's. It functions as both a personal collection database and a way to view older media without needing to own it. 

## Run with Docker Compose

Install Docker and Docker Compose, then create a `.env` file in the `Docker`
folder containing a strong PostgreSQL password:

```text
POSTGRES_PASSWORD=your-local-password
```

The file is ignored by Git. If you already used the database-only Compose setup,
copy `Backend/DB/.env` to `Docker/.env` so the existing password is retained.
From the `Docker` folder, run:

```bash
docker compose up --build -d
```

Open http://localhost:8080. The frontend proxies `/api/` requests to the API;
the API is also available locally at http://localhost:8000/docs. A fresh
database has no accounts: use the account menu to create `testuser` or another
account. Account selection is not authentication; do not expose this setup to
untrusted networks.

Optional values in `.env` are `FRONTEND_PORT` (default 8080), `API_PORT`
(default 8000), and `POSTGRES_PORT` (default 5432). The API and database ports
are bound to localhost. The database uses the same Compose project and volume
as the previous database-only configuration. Database data persists in the
`postgres_data` volume, while texture files and uploads persist in
`Backend/textures/`. Back up both together. The schema is applied only when
the database volume is first initialized; changing the password later does not
change the existing PostgreSQL user's password.

Use `docker compose down` to stop the stack without deleting data. Avoid
`docker compose down -v` unless you intend to delete the database volume.
For local frontend development without Docker, the API defaults to
`http://127.0.0.1:8000`; set `VITE_API_BASE_URL` when a different API origin
is needed.

## Demo database

The local, Git-ignored `Backend/demo_data/` snapshot contains 12 DVDs from the
current database and 60 placeholder DVDs (73 texture sets in total), excluding
the `Example` and `Sample Movie` test entries. The placeholders reuse randomly
mixed front, back, and spine images from the existing snapshot. It contains no
account records. Keep this directory
and its images together: it is not included in Git or the container image. To
use the demo on another machine, copy the directory there separately, provided
you have the rights to share its contents.

To enable the endpoint with Docker Compose, add `ENABLE_DEMO_SEED=1` to
`Docker/.env` and run `docker compose up --build -d` from `Docker/`. Open the
account menu and click **Populate demo data**. This selects `demoUser` and
loads its shelf; clicking again restores any missing snapshot DVDs. The menu
reports errors if the endpoint is disabled or the snapshot is unavailable.
Alternatively, call the API directly:

```bash
curl -X POST http://localhost:8000/api/demo/seed
```

When calling the API directly, select `demoUser` in the account menu. The response reports the snapshot DVD
count and how many were added to its shelf. Repeating the request is safe: it
adds missing snapshot DVDs and texture sets, preserves existing DVD details and
existing shelf selections, and does not change other accounts. DVDs added
outside the snapshot are not automatically added to `demoUser`. Missing or
invalid snapshot files cause an error rather than a partial import.

The endpoint is disabled by default (404); set `ENABLE_DEMO_SEED=0` and
recreate the API container after seeding. The API has no authentication, so
only enable it in a trusted environment. The snapshot remains necessary for
serving the demo textures after seeding. If running the API directly, set
`ENABLE_DEMO_SEED=1` in its environment before starting it.

## Editing DVDs

Click a DVD on the shelf, open the `+` menu, and choose **Edit a DVD**.
You can change its title, actors, directors, and description, choose an
existing texture set, or upload replacement front, back, and spine images.
Details are shared by all accounts using that DVD. The selected textures
change only for the current account; uploading any replacements creates a new
texture set and keeps the selected set's other sides.
