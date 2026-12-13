import asyncio
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import create_engine, text

from database import create_database_engine
from main import app
from test_dvd_routes import request
from test_texture_routes import request as texture_request


@unittest.skipUnless(os.environ.get("RUN_DATABASE_TESTS") == "1", "set RUN_DATABASE_TESTS=1")
class DemoRoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        #create a unique schema for testing and an engine connected to it
        cls.schema = "demo_test_" + uuid4().hex
        cls.admin_engine = create_database_engine()
        #create an empty schema in the database
        with cls.admin_engine.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{cls.schema}"')
        try:
            #create an engine connected to the new schema
            cls.engine = create_engine(
                cls.admin_engine.url,
                connect_args={"options": f"-csearch_path={cls.schema}"},
                #set the search path to the new schema
            )
            #read and execute the schema SQL to set up the database structure/populate schema
            schema = (Path(__file__).resolve().parents[1] / "DB" / "schema.sql").read_text()
            with cls.engine.begin() as connection:
                connection.exec_driver_sql(schema)
        #if any exception occurs, drop the schema and dispose the admin engine
        except Exception:
            cls.tearDownClass()
            raise
        app.state.db_engine = cls.engine

    @classmethod
    def tearDownClass(cls):
        #drop the schema and dispose the engine when the test class is torn down
        #this ensures the database is cleaned up after tests
        cls.engine.dispose()
        with cls.admin_engine.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA "{cls.schema}" CASCADE')
        cls.admin_engine.dispose()

    #create a json snapshot/temp files and texture directories for testing
    def setUp(self):
        #clear the dvds and accounts tables before each test to ensure a clean state
        with self.engine.begin() as connection:
            connection.execute(text("DELETE FROM dvds"))#clear dvds table
            connection.execute(text("DELETE FROM accounts"))#clear accounts table
        #set up temporary directories for snapshot and textures
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)#rm temporary directory after test
        root = Path(directory.name)
        self.snapshot_file = root / "snapshot.json"
        self.texture_root = root / "textures"
        self.texture_ids = [uuid4(), uuid4(), uuid4()]#create test texture set IDS
        textures = []#list to hold texture metadata for the snapshot
        #for each texture ID, create local image files for each face and record their relative paths in the snapshot
        for texture_id in self.texture_ids:
            faces = {}
            for face in ("front_face", "back_face", "spine"):
                relative = f"{texture_id}/{face}.png"
                path = self.texture_root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"demo image " + face.encode())#write dummy image content for the face, NOT actual image data
                faces[face] = "demo-snapshot/" + relative#store the relative path in the snapshot
            textures.append({"id": str(texture_id), **faces})
        #json structure for the snapshot containing DVDs and their associated textures
        #NOTE: first snapshot references the first two textures, second snapshot references the last texture
        self.snapshot = {"dvds": [
            {"title": "First", "actors": ["Actor"], "directors": ["Director"],
             "description": "Snapshot description", "textures": textures[:2]},
            {"title": "Second", "actors": [], "directors": [],
             "description": "", "textures": textures[2:]},
        ]}
        #write the snapshot to the temporary snapshot file
        self.write_snapshot()
        #override the variable values for the demo routes and texture routes to use the temporary files and directories
        for target, value in (
            ("routes.demo_routes.SNAPSHOT_FILE", self.snapshot_file),
            ("routes.texture_routes.DEMO_TEXTURE_DIRECTORY", self.texture_root),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)#ensure the patch is removed after the test
        #patch the environment variable to enable demo seeding
        environment = patch.dict(os.environ, {"ENABLE_DEMO_SEED": "1"})
        environment.start()
        self.addCleanup(environment.stop)

    #helper method to write the current snapshot to the temporary snapshot file
    def write_snapshot(self):
        self.snapshot_file.write_text(json.dumps(self.snapshot))

    #helper method to seed the demo shelf via the API, returns the response tuple (status, body)
    def seed(self):
        return asyncio.run(request("/api/demo/seed", "POST"))

    def test_seed_is_idempotent_and_serves_every_texture(self):
        """Checks the snapshot creates the demo shelf once and all imported texture faces remain servable."""
        #test basic seed api response
        #basic seed api call returns a 200 status and the expected response body
        self.assertEqual(self.seed(), (200, {
            "username": "demoUser", "snapshot_dvds": 2, "added_to_shelf": 2,
        }))
        #subsequent seed should not add any new DVDs to the shelf
        self.assertEqual(self.seed()[1]["added_to_shelf"], 0)
        #fetch the user's shelf and verify the DVDs are present
        #demo user's shelf should contain the expected DVDs
        status, shelf = asyncio.run(request("/api/dvds/user/demoUser"))#fetch the demo user's shelf
        self.assertEqual(status, 200)#ensure the request was successful
        self.assertEqual([dvd["title"] for dvd in shelf], ["First", "Second"])#verify the correct dvds are on the demoUsers shelf
        #fetch all dvds and verify their texture sets
        status, all_dvds = asyncio.run(request("/api/dvds/"))
        #Seeding demo should populate the database with all snapshot DVDs and all of their textures.
        self.assertEqual(status, 200)#ensure the request was successful
        self.assertEqual(sorted(len(dvd["texture_set_ids"]) for dvd in all_dvds), [1, 2])#verify the correct number of texture sets per dvd

        #verify each texture face is servable via the API
        for dvd in all_dvds:
            for texture_id in dvd["texture_set_ids"]:
                for face in ("front_face", "back_face", "spine"):
                    #request the texture face from the API
                    status, _, body = asyncio.run(texture_request(f"/api/textures/{texture_id}/{face}"))
                    #ensure the request was successful and the body contains the expected demo "image" (str converted to binary)
                    self.assertEqual((status, body), (200, b"demo image " + face.encode()))

    def test_existing_dvd_and_shelf_selection_are_preserved(self):
        """Ensures seeding reuses matching catalog DVDs without overwriting details or existing users' selections."""
        existing_texture = uuid4()
        with self.engine.begin() as connection:
            #insert demo users into the accounts table
            connection.execute(text("INSERT INTO accounts (username) VALUES ('demoUser'), ('alice')"))
            #insert a dvd into the dvds table and retrieve its id
            dvd_id = connection.execute(text(
                "INSERT INTO dvds (title, actors, directors, description) "
                "VALUES (' FIRST ', ARRAY['actor'], ARRAY['director'], 'Existing') RETURNING dvd_id"
            )).scalar_one()
            #insert a texture set for the dvd
            connection.execute(text(
                "INSERT INTO texture_sets (texture_set_id, dvd_id, front_face, back_face, spine) "
                "VALUES (:texture, :dvd, 'a', 'b', 'c')"
            ), {"texture": existing_texture, "dvd": dvd_id})
            #associate the texture set with a dvd
            connection.execute(text(
                "INSERT INTO account_dvds (user_id, dvd_id, texture_set_id) "
                "SELECT user_id, :dvd, :texture FROM accounts"
            ), {"texture": existing_texture, "dvd": dvd_id})
        #verify that seeding did not overwrite existing dvds
        #NOTE: This test added a dvd with the title "first", and this test module seeds the database with a dvd with the same title, so we should only see one new dvd
        #Seeding should not duplicate existing DVDs
        self.assertEqual(self.seed()[1]["added_to_shelf"], 1)
        #get test user shelves
        _, demo_shelf = asyncio.run(request("/api/dvds/user/demoUser"))
        _, alice_shelf = asyncio.run(request("/api/dvds/user/alice"))
        #Seeding should not overwrite existing DVDs
        self.assertEqual(demo_shelf[0]["description"], "Existing") #verify that the desc of the "first" dvd has not been changed by seeding
        #verify that the texture set for "first" is unchanged for both users
        self.assertEqual(demo_shelf[0]["texture_set_ids"], [str(existing_texture)]) 
        self.assertEqual(alice_shelf[0]["texture_set_ids"], [str(existing_texture)])

    def test_disabled_missing_and_invalid_snapshots_do_not_write(self):
        """Checks disabled seeding and missing, unsafe, or incomplete snapshots fail without partial database writes."""
        #test for when seeding is disabled
        with patch.dict(os.environ, {"ENABLE_DEMO_SEED": "0"}):
            self.assertEqual(self.seed()[0], 404)
        #test for when the snapshot file is missing
        self.snapshot_file.unlink()
        with self.assertLogs("routes.demo_routes", level="ERROR"):
            self.assertEqual(self.seed()[0], 503)
        #test for when a texture file is missing
        self.write_snapshot()
        (self.texture_root / str(self.texture_ids[0]) / "spine.png").unlink()
        with self.assertLogs("routes.demo_routes", level="ERROR"):
            self.assertEqual(self.seed()[0], 503)
        #test for when a snapshot references a file outside the allowed directory
        self.snapshot["dvds"][0]["textures"][0]["spine"] = "demo-snapshot/../outside.png"
        self.write_snapshot()
        with self.assertLogs("routes.demo_routes", level="ERROR"):
            self.assertEqual(self.seed()[0], 503)
        #test for when a snapshot references a symlink to an outside file
        #create an outside file and a symlink to it within the texture root
        outside = self.snapshot_file.parent / "outside.png"
        outside.write_bytes(b"outside")
        (self.texture_root / "link").symlink_to(outside)
        self.snapshot["dvds"][0]["textures"][0]["spine"] = "demo-snapshot/link"
        self.write_snapshot()
        with self.assertLogs("routes.demo_routes", level="ERROR"):
            self.assertEqual(self.seed()[0], 503)
        #verify that no records were created in the database
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT count(*) FROM accounts")).scalar_one(), 0)
            self.assertEqual(connection.execute(text("SELECT count(*) FROM dvds")).scalar_one(), 0)

    def test_texture_collision_rolls_back(self):
        """Verifies a snapshot texture ID collision returns a conflict and rolls back all seed-created records."""
        texture_id = uuid5(NAMESPACE_URL, f"virtual-dvd-shelf-demo:{self.texture_ids[1]}")#create UUID for the second texture set
        #insert a DVD and a texture set with the colliding texture ID
        with self.engine.begin() as connection:
            dvd_id = connection.execute(text(
                "INSERT INTO dvds (title) VALUES ('Other') RETURNING dvd_id"
            )).scalar_one()
            connection.execute(text(
                "INSERT INTO texture_sets (texture_set_id, dvd_id, front_face, back_face, spine) "
                "VALUES (:texture, :dvd, 'a', 'b', 'c')"
            ), {"texture": texture_id, "dvd": dvd_id})
        #since the texture ID for the second texture set collides with an existing one, seeding should return a conflict
        self.assertEqual(self.seed()[0], 409)
        #verify that seeding did not create any additional records
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT count(*) FROM accounts")).scalar_one(), 0)
            self.assertEqual(connection.execute(text("SELECT count(*) FROM dvds")).scalar_one(), 1)
            self.assertEqual(connection.execute(text("SELECT count(*) FROM texture_sets")).scalar_one(), 1)

    def test_concurrent_seed_requests(self):
        """Ensures simultaneous seed requests both succeed while adding each snapshot DVD only once."""
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: self.seed(), range(2)))
        self.assertEqual([result[0] for result in results], [200, 200])
        #verify that one request added two dvds and the other added none
        self.assertEqual(sorted(result[1]["added_to_shelf"] for result in results), [0, 2])


    @unittest.skipUnless(os.environ.get("RUN_DEMO_SNAPSHOT_TESTS") == "1", "set RUN_DEMO_SNAPSHOT_TESTS=1")
    def test_local_snapshot_populates_and_serves_all_faces(self):
        """Validates the checked-in snapshot's contents, idempotent import, and every served image face."""
        root = Path(__file__).resolve().parents[1] / "demo_data"
        with patch("routes.demo_routes.SNAPSHOT_FILE", root / "snapshot.json"), \
             patch("routes.texture_routes.DEMO_TEXTURE_DIRECTORY", root / "textures"):

            #load the snapshot and verify its structure
            snapshot = json.loads((root / "snapshot.json").read_text())
            expected_titles = {dvd["title"] for dvd in snapshot["dvds"]}
            self.assertEqual(len(expected_titles), 72)
            self.assertTrue({"Example", "Sample Movie"}.isdisjoint(expected_titles))#this line should be removed soon
            placeholders = {
                dvd["title"]: dvd for dvd in snapshot["dvds"]
                if dvd["title"].startswith("demo_title_")
            }
            self.assertEqual(set(placeholders), {f"demo_title_{number}" for number in range(1, 61)})
            #get all source textures that are not duplicates, i.e., those not belonging to placeholder DVDs
            source_textures = [
                texture for dvd in snapshot["dvds"] if dvd["title"] not in placeholders
                for texture in dvd["textures"]
            ]
            #
            combinations = set()
            for number in range(1, 61):
                dvd = placeholders[f"demo_title_{number}"]
                #verify that the placeholder DVD has the expected structure/actors/directors
                self.assertEqual(dvd["actors"], [f"demo actor {number}"])
                self.assertEqual(dvd["directors"], [f"demo director {number}"])
                self.assertEqual(len(dvd["textures"]), 1)
                #verify that the placeholder DVD has exactly one texture set 
                texture = dvd["textures"][0]
                faces = ("front_face", "back_face", "spine")
                combination = tuple(texture[face] for face in faces)
                #verify that each face only has one texture source 
                source_ids = [
                    next(source["id"] for source in source_textures if source[face] == texture[face])
                    for face in faces
                ]
                self.assertEqual(len(set(source_ids)), 3)
                combinations.add(combination)

            self.assertEqual(len(combinations), 60)#verify that there are 60 unique texture combinations for the placeholder DVDs
            self.assertEqual(self.seed()[1]["added_to_shelf"], 72)#verify that 72 DVDs were added to the shelf
            self.assertEqual(self.seed()[1]["added_to_shelf"], 0)#verify that no additional DVDs were added on subsequent seeding
            #verify that the demoUser account has only their expected DVDs in the shelf
            _, shelf = asyncio.run(request("/api/dvds/user/demoUser"))
            self.assertEqual({dvd["title"] for dvd in shelf}, expected_titles)
            #verify that the catalog contains all expected textures for the DVDs
            _, catalog = asyncio.run(request("/api/dvds/"))
            texture_ids = [texture for dvd in catalog for texture in dvd["texture_set_ids"]]
            self.assertEqual(len(texture_ids), 73)

            #build a dictionary of expected textures keyed by their UUIDs
            expected_textures = {
                str(uuid5(NAMESPACE_URL, f"virtual-dvd-shelf-demo:{texture['id']}")): texture
                for dvd in snapshot["dvds"] for texture in dvd["textures"]
            }
            #verify that each texture in the catalog matches the expected texture data from the snapshot
            for texture_id in texture_ids:
                #fetch the texture details from the API and verify the response status is 200
                status, _, body = asyncio.run(texture_request(f"/api/textures/{texture_id}"))
                self.assertEqual(status, 200)
                urls = json.loads(body)
                for face in ("front_face", "back_face", "spine"):
                    status, headers, body = asyncio.run(texture_request(f"/api/textures/{texture_id}/{face}"))
                    self.assertEqual(status, 200)
                    self.assertTrue(headers[b"content-type"].startswith(b"image/"))#verify that an image is returned
                    relative = expected_textures[texture_id][face].removeprefix("demo-snapshot/")
                    self.assertEqual(body, (root / "textures" / relative).read_bytes())#verify that the API returned the correct image
                    self.assertTrue(urls[face].endswith(f"/{texture_id}/{face}"))#verify that the URL for the texture face is correctly formed
