# VirtualDVDShelf
This is for my class Software Practicum 52520. This is a web based app that allows users to view a 3D version of  physical DVD's. It functions as a personal collection database. 

## Run with Docker Compose

Install Docker and Docker Compose, then create a `.env` file in the `Docker`
folder. Their is a `Template.env` that you can simply re-name to `.env` for 
a quick start up.

Some of the environment variables:

```text
POSTGRES_PASSWORD=your-local-password
VITE_API_BASE_URL=http://127.0.0.1:8000
ENABLE_DEMO_SEED=1
```
POSTGRES_PASSWORD is the password used for the database.
VITE_API_BASE_URL is where the API is served.
ENABLE_DEMO_SEED=1 allows the API to seed the database with demo data on user request. 

```bash
docker compose up --build -d
```
Once you have the docker containers running, open http://localhost:8080 in a browser.
This will open up the 3D shelf, if this is the first time that you have run the container 
or if you have not seeded Demo data, then you will see an error about an account not existing
at the top of the screen. This is by design since in later implementations you won't be able 
to get to this screen without signing in. To move forward you need to either create an account 
or seed the database with demo data.

To seed with demo data: Click on the account bubble menu in the top right corner. Then you will 
see a **Populate demo data** button, click it. This will populate the database with DVDs and a demoUser 
account (this will also automatically switch to said account).

To create your own account: Click on the account bubble menu and enter a username! After this use
the "+" bubble menu to add dvds to the database manually.

Once finished run `docker compose down` to shut down the containers.

## Run Backend Tests

To run the tests from `Backend/`, first create and source a venv using the requirements.txt 
in `Backend/`.
On Windows:
```bash
python -m venv .venv &&
.venv\Scripts\activate.bat &&
pip install -r requirements.txt
```
On Linux:
```bash
python3 -m venv .venv &&
source .venv/bin/activate &&
pip install -r requirements.txt
```

Then run `python -m unittest discover -s tests`. To include the database integration 
tests, start PostgreSQL and run `RUN_DATABASE_TESTS=1 RUN_DEMO_SNAPSHOT_TESTS=1 python -m unittest discover -s tests`. 
The configured database user must have permission to create schemas. The tests create and
remove an isolated schema and do not modify application data.

## Backend Notes

Open http://localhost:8080. The frontend proxies `/api/` requests to the API;
the API is also available locally at http://localhost:8000/docs. A fresh
database has no accounts: use the account menu to create `testuser` or another
account. Account selection is not authentication; do not expose this setup to
untrusted networks.

Optional values in `.env` are `FRONTEND_PORT` (default 8080), `API_PORT`
(default 8000), and `POSTGRES_PORT` (default 5432). The API and database ports
are bound to localhost. Database data persists in the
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

The `Backend/demo_data/` snapshot contains 12 DVDs from the
current database and 60 placeholder DVDs (73 texture sets in total).
The placeholders reuse randomly mixed front, back, and spine images from the
existing snapshot. It contains no account records. 

To enable the endpoint with Docker Compose, add `ENABLE_DEMO_SEED=1` to
`Docker/.env` and run `docker compose up --build -d` from `Docker/`. Open the
account menu and click **Populate demo data**. This selects `demoUser` and
loads its shelf; clicking again restores any missing snapshot DVDs. The menu
reports errors if the endpoint is disabled or the snapshot is unavailable.
Alternatively, call the API directly:

```bash
curl -X POST http://localhost:8000/api/demo/seed
```