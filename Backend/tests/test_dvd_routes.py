import asyncio
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import create_engine, text

from database import create_database_engine
from main import app
from test_texture_routes import request as texture_request

#make API request function for testing the DVD routes
async def request(path, method="GET", body=b"", headers=None):
    messages = []
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": headers or [],
        "server": ("localhost", 8000),
        "client": ("localhost", 12345),
        "root_path": "",
    }

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    status = next(message["status"] for message in messages if message["type"] == "http.response.start")
    body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
    return status, json.loads(body) if body else None


def multipart_request(path, method, fields, images):
    boundary = "dvd-test-boundary"
    parts = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
            f'{value}\r\n'.encode()
        )
    for name, (filename, content) in images.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
            f'filename="{filename}"\r\nContent-Type: image/png\r\n\r\n'.encode()
            + content + b"\r\n"
        )
    body = b"".join(parts) + f"--{boundary}--\r\n".encode()
    return asyncio.run(request(
        path, method, body,
        [(b"content-type", f"multipart/form-data; boundary={boundary}".encode())],
    ))


def add_request(fields, images):
    return multipart_request("/api/dvds/addDVD", "POST", fields, images)


@unittest.skipUnless(os.environ.get("RUN_DATABASE_TESTS") == "1", "set RUN_DATABASE_TESTS=1")
class DVDRoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = "dvd_test_" + uuid4().hex
        cls.admin_engine = create_database_engine()
        with cls.admin_engine.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{cls.schema}"')
        try:
            cls.engine = create_engine(
                cls.admin_engine.url,
                connect_args={"options": f"-csearch_path={cls.schema}"},
            )
            schema = (Path(__file__).resolve().parents[1] / "DB" / "schema.sql").read_text()
            with cls.engine.begin() as connection:
                connection.exec_driver_sql(schema)
        except Exception:
            with cls.admin_engine.begin() as connection:
                connection.exec_driver_sql(f'DROP SCHEMA "{cls.schema}" CASCADE')
            cls.admin_engine.dispose()
            raise
        app.state.db_engine = cls.engine

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()
        with cls.admin_engine.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA "{cls.schema}" CASCADE')
        cls.admin_engine.dispose()

    def setUp(self):
        with self.engine.begin() as connection:
            connection.execute(text("DELETE FROM dvds"))
            connection.execute(text("DELETE FROM accounts"))

    def setup_upload(self):
        #set up a temporary directory for texture uploads and patch the texture routes to use it
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch("routes.texture_routes.TEXTURE_DIRECTORY", Path(directory.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        #insert a test account into the database for use in the upload tests
        with self.engine.begin() as connection:
            connection.execute(text("INSERT INTO accounts (username) VALUES ('alice')"))
        #read the test image for texture uploads
        image = (Path(__file__).resolve().parents[1] / "textures" / "TestDBTexture.png").read_bytes()
        fields = {
            "username": "alice", "title": "Example", "actors": '["Actor B", "Actor A"]',
            "directors": '["Director"]', "description": "Description",
        }
        images = {face: (f"{face}.png", image) for face in ("front_face", "back_face", "spine")}
        return Path(directory.name), fields, images

    def test_account_creation_listing_and_validation(self):
        """Checks username validation, trimming, duplicate rejection, listing, and empty shelves."""
        def create(username):
            body = json.dumps({"username": username}).encode()
            return asyncio.run(request("/api/accounts/", "POST", body,
                                       [(b"content-type", b"application/json")]))
        #verify that the account listing is initially empty
        self.assertEqual(asyncio.run(request("/api/accounts/")), (200, []))
        #verify that invalid usernames are rejected
        for username in ("", "   ", "a/b", "a b", "a" * 65):
            with self.subTest(username=username):
                self.assertEqual(create(username)[0], 422)
        #verify that valid usernames are accepted and duplicates are rejected
        self.assertEqual(create(" Alice_1 "), (201, {"username": "Alice_1"}))
        self.assertEqual(create("bob-2"), (201, {"username": "bob-2"}))
        self.assertEqual(create("Alice_1"), (409, {"detail": "Username already exists"}))
        #verify that the account listing reflects the created accounts
        self.assertEqual(asyncio.run(request("/api/accounts/")),
                         (200, [{"username": "Alice_1"}, {"username": "bob-2"}]))
        #verify that the newly created account has an empty DVD shelf
        self.assertEqual(asyncio.run(request("/api/dvds/user/Alice_1")), (200, []))

    def test_concurrent_account_creation(self):
        """Ensures simultaneous requests for one username create exactly one account."""
        body = json.dumps({"username": "alice"}).encode()
        def post(_):
            return asyncio.run(request("/api/accounts/", "POST", body,
                                       [(b"content-type", b"application/json")]))[0]
        #verify that only one account is created and the other request receives a conflict response
        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sorted(executor.map(post, range(2))), [201, 409])

    #test adding an existing DVD with various validation scenarios
    def test_add_existing_dvd_validates_and_selects_texture(self):
        """Checks account, DVD, and texture validation, then verifies per-user selection and duplicate handling."""
        ##EXAMPLE OF WEIRD CODE 
        #Get 4 UUID4s for two dvds, and three texture sets (two for the first DVD, one unrelated)
        dvd_id, other_id, first, second, unrelated = (str(uuid4()) for _ in range(5))
        #set up db for tests
        with self.engine.begin() as connection:
            #insert two new accounts, alice and bob
            connection.execute(text("INSERT INTO accounts (username) VALUES ('alice'), ('bob')"))
            #insert two DVDs
            connection.execute(text(
                "INSERT INTO dvds (dvd_id, title, actors, directors) VALUES "
                "(:dvd, 'Example', ARRAY['Actor'], ARRAY['Director']), (:other, 'Other', '{}', '{}')"
            ), {"dvd": dvd_id, "other": other_id})
            #insert texture sets for the DVDs, two for "dvd_id" and one for "other_id"
            connection.execute(text(
                "INSERT INTO texture_sets (texture_set_id, dvd_id, front_face, back_face, spine) VALUES "
                "(:first, :dvd, 'a', 'b', 'c'), (:second, :dvd, 'd', 'e', 'f'), "
                "(:unrelated, :other, 'g', 'h', 'i')"
            ), {"dvd": dvd_id, "other": other_id, "first": first, "second": second, "unrelated": unrelated})

        def post(username, dvd, texture):
            body = json.dumps({"username": username, "dvd_id": dvd, "texture_set_id": texture}).encode()
            return asyncio.run(request("/api/dvds/addExistingDVD", "POST", body,
                                       [(b"content-type", b"application/json")]))
        
        #adding dvd to non-existent user fails
        self.assertEqual(post("missing", dvd_id, first)[0], 404)
        #adding dvd with unrelated texture fails
        self.assertEqual(post("alice", dvd_id, unrelated)[0], 404)
        #adding non-existent DVD fails
        self.assertEqual(post("alice", str(uuid4()), first)[0], 404)
        #adding dvd with invalid ID format fails
        self.assertEqual(post("alice", "not a uuid", first)[0], 422)
        
        status, dvd = post("alice", dvd_id, second)
        #adding a new existing dvd to a user succeeds.
        self.assertEqual(status, 201) #
        self.assertEqual(dvd["texture_set_ids"], [second])#user "alice" now has the second texture set for this DVD
        #retrieving alice's shelf shows the updated texture set
        self.assertEqual(asyncio.run(request("/api/dvds/user/alice")), (200, [dvd]))

        #same dvd cannot be added to an account twice
        self.assertEqual(post("alice", dvd_id, first), (409, {"detail": "DVD is already on this shelf"}))
        #attempting to add a dvd to a user twice does not change the user's shelf
        self.assertEqual(asyncio.run(request("/api/dvds/user/alice")), (200, [dvd]))

        #adding the same dvd to two different user's shelf succeeds
        self.assertEqual(post("bob", dvd_id, first)[0], 201)
        self.assertEqual(asyncio.run(request("/api/dvds/user/bob"))[1][0]["texture_set_ids"], [first])

    #adding an existing DVD twice concurrently to a user only results in one insert and otherwise conflicts
    def test_concurrent_add_existing_dvd_only_inserts_once(self):
        """Ensures racing requests to add the same DVD to one shelf yield one insert and one conflict."""
        dvd_id, texture_id = str(uuid4()), str(uuid4())
        #insert a user, dvd, and texture set into the database
        with self.engine.begin() as connection:
            connection.execute(text("INSERT INTO accounts (username) VALUES ('alice')"))
            connection.execute(text("INSERT INTO dvds (dvd_id, title) VALUES (:id, 'Example')"), {"id": dvd_id})
            connection.execute(text(
                "INSERT INTO texture_sets (texture_set_id, dvd_id, front_face, back_face, spine) "
                "VALUES (:texture, :dvd, 'a', 'b', 'c')"
            ), {"texture": texture_id, "dvd": dvd_id})
        body = json.dumps({"username": "alice", "dvd_id": dvd_id, "texture_set_id": texture_id}).encode()
        def post(_):
            return asyncio.run(request("/api/dvds/addExistingDVD", "POST", body,
                                       [(b"content-type", b"application/json")]))[0]
        #simulate two concurrent requests to add the same DVD to the user's shelf
        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sorted(executor.map(post, range(2))), [201, 409])

    def test_remove_dvd_only_from_requested_account(self):
        """Verifies deletion removes only the chosen user's shelf row, preserving the DVD and other users' entries."""
        dvd_id, texture_id = str(uuid4()), str(uuid4())
        #insert two users, a dvd, and a texture set into the database and add the dvd to both users' shelves
        with self.engine.begin() as connection:
            connection.execute(text("INSERT INTO accounts (username) VALUES ('alice'), ('bob')"))
            connection.execute(text("INSERT INTO dvds (dvd_id, title) VALUES (:id, 'Example')"), {"id": dvd_id})
            connection.execute(text(
                "INSERT INTO texture_sets (texture_set_id, dvd_id, front_face, back_face, spine) "
                "VALUES (:texture, :dvd, 'a', 'b', 'c')"
            ), {"texture": texture_id, "dvd": dvd_id})
            connection.execute(text(
                "INSERT INTO account_dvds (user_id, dvd_id, texture_set_id) "
                "SELECT user_id, :dvd, :texture FROM accounts"
            ), {"texture": texture_id, "dvd": dvd_id})
        #removing dvd from a non-existent user's shelf fails
        self.assertEqual(asyncio.run(request(f"/api/dvds/user/missing/{dvd_id}", "DELETE"))[0], 404)
        #removing dvd with invalid ID format fails
        self.assertEqual(asyncio.run(request("/api/dvds/user/alice/not-a-uuid", "DELETE"))[0], 422)
        #removing a valid dvd from a user's shelf succeeds
        self.assertEqual(asyncio.run(request(f"/api/dvds/user/alice/{dvd_id}", "DELETE")), (204, None))
        #attempting to remove a dvd twice from a user fails
        self.assertEqual(asyncio.run(request(f"/api/dvds/user/alice/{dvd_id}", "DELETE"))[0], 404)
        #removing dvd from user removes dvd from user in the database
        self.assertEqual(asyncio.run(request("/api/dvds/user/alice")), (200, []))
        #removing dvd from user does not affect other users
        self.assertEqual(asyncio.run(request("/api/dvds/user/bob"))[1][0]["texture_set_ids"], [texture_id])
        self.assertEqual(asyncio.run(request(f"/api/dvds/{dvd_id}"))[1]["texture_set_ids"], [texture_id])
        #removing dvd from user does not change the textures available for that dvd
        with self.engine.begin() as connection:
            self.assertEqual(connection.execute(text(
                "SELECT COUNT(*) FROM texture_sets WHERE texture_set_id = :texture"
            ), {"texture": texture_id}).scalar_one(), 1)

    def test_add_dvd_uploads_and_assigns_to_user(self):
        """Checks new DVD creation, generated UUIDs, shelf assignment, uploaded files, and texture serving."""
        #simulate an upload
        directory, fields, images = self.setup_upload()
        status, dvd = add_request(fields, images) #add the DVD via the API
        #adding new dvd via the api is successful
        self.assertEqual(status, 201)
        UUID(dvd["dvd_id"])
        texture_id = dvd["texture_set_ids"][0]
        UUID(texture_id)
        #dvd added via the api returns the correct dvd details
        self.assertEqual(dvd["title"], fields["title"])
        self.assertEqual(dvd["actors"], ["Actor B", "Actor A"])
        self.assertEqual(dvd["directors"], ["Director"])
        self.assertEqual(dvd["description"], "Description")

        #dvd can be retrieved via the API
        self.assertEqual(asyncio.run(request(f"/api/dvds/{dvd['dvd_id']}")), (200, dvd))
        #dvd appears in the users shelf listing
        self.assertEqual(asyncio.run(request("/api/dvds/user/alice")), (200, [dvd]))
        #uploaded textures are saved and served correctly
        for face, (_, image) in images.items():
            self.assertEqual((directory / "uploads" / texture_id / f"{face}.png").read_bytes(), image)
            status, headers, body = asyncio.run(texture_request(f"/api/textures/{texture_id}/{face}"))
            #verify that api returns 200, correct content-type, and the image body
            self.assertEqual((status, headers[b"content-type"], body), (200, b"image/png", image))

    def test_duplicate_identity_is_normalized_and_rolls_back(self):
        """Checks duplicate matching ignores case, surrounding whitespace, and name order, without saving duplicate uploads."""
        directory, fields, images = self.setup_upload() #simulate an upload
        #add the initial DVD
        self.assertEqual(add_request(fields, images)[0], 201)
        fields.update(title="  EXAMPLE\t", actors='[" actor a ", "ACTOR B"]',
                      directors='["director"]', description="Different")
        #adding a new dvd with a duplicate name + white space fails
        self.assertEqual(add_request(fields, images), (409, {"detail": "DVD already exists"}))

        #failed upload/duplicate attempts do not leave extra files in the uploads directory
        self.assertEqual(len(list((directory / "uploads").iterdir())), 1)
        #adding a DVD with the same title and actors but different directors succeeds
        fields["directors"] = '["Another director"]'
        self.assertEqual(add_request(fields, images)[0], 201)
        #adding a DVD with the same title and directors but different actors succeeds
        fields["directors"] = '["director"]'
        fields["actors"] = '["Another actor"]'
        self.assertEqual(add_request(fields, images)[0], 201)

    def test_edit_shared_details_and_personal_texture_selection(self):
        """Verifies DVD details are shared while replacement texture selection remains account-specific."""
        directory, fields, images = self.setup_upload()
        _, dvd = add_request(fields, images)
        dvd_id = dvd["dvd_id"]
        original = dvd["texture_set_ids"][0] #store the original texture set ID for later comparison
        #insert a second user with the same DVD but original texture
        with self.engine.begin() as connection:
            connection.execute(text("INSERT INTO accounts (username) VALUES ('bob')"))
            connection.execute(text(
                "INSERT INTO account_dvds (user_id, dvd_id, texture_set_id) "
                "SELECT user_id, :dvd, :texture FROM accounts WHERE username = 'bob'"
            ), {"dvd": dvd_id, "texture": original})

        #prepare the new texture set to add to the dvd
        path = f"/api/dvds/user/alice/{dvd_id}"
        edit = {**fields, "title": "Changed", "actors": '["New actor"]',
                "texture_set_id": original}
        edit.pop("username")
        replacement = images["spine"][1] + b"replacement" #add some bytes to the original spine image to create a new texture

        #create a new texture set for the DVD. NOTE:In this API a PATCH request on an existing DVD texture creates a new
        #texture set. Any faces not provided in the patch are copied from the original texture set.
        status, updated = multipart_request(path, "PATCH", edit, {"spine": ("spine.png", replacement)})
        #existing dvd texture set PATCH requests returns 200
        #PATCH request available for updating DVD textures
        self.assertEqual(status, 200)

        #store the new texture set ID for comparison with the original
        new_texture = updated["texture_set_ids"][0]
        #editing a texture set results in a new texture set ID
        self.assertNotEqual(original, new_texture)
        #edited texture is stored correctly
        self.assertEqual((directory / "uploads" / new_texture / "spine.png").read_bytes(), replacement)

        #there should be a upload folder per texture set (directory added for the edited texture set)
        self.assertEqual(len(list((directory / "uploads").iterdir())), 2)

        #verify that all faces of the new texture set are correctly stored and retrievable
        #each face of the new texture set is retrievable
        for face in ("front_face", "back_face", "spine"):
            expected = replacement if face == "spine" else images[face][1]
            self.assertEqual(asyncio.run(texture_request(f"/api/textures/{new_texture}/{face}"))[2], expected)

        #verify that the original user's texture remains unchanged and the new texture is used for the updated DVD
        alice = asyncio.run(request("/api/dvds/user/alice"))[1][0]
        bob = asyncio.run(request("/api/dvds/user/bob"))[1][0]
        #user with updated DVD texture reflects changes in DB
        self.assertEqual(alice, updated)
        #edits to the dvd details are present for all users
        self.assertEqual(bob["title"], "Changed")
        self.assertEqual(bob["actors"], ["New actor"])
        #user with unchanged DVD texture remains the same in DB
        self.assertEqual(bob["texture_set_ids"], [original])
        #change the dvd title
        edit["title"] = "Changed again"
        status, updated = multipart_request(path, "PATCH", edit, {})
        #changing the title of the a dvd keeps the texture sets intact (note: title must be unique in DB)
        self.assertEqual(status, 200)
        self.assertEqual(updated["texture_set_ids"], [original])

    def test_edit_rejects_invalid_changes_and_rolls_back(self):
        """Checks invalid edits, mismatched textures, and duplicate identities fail without partial database or file changes."""
        #simulate upload 
        directory, fields, images = self.setup_upload()
        _, dvd = add_request(fields, images)
        #get fields
        dvd_id, texture_id = dvd["dvd_id"], dvd["texture_set_ids"][0]
        path = f"/api/dvds/user/alice/{dvd_id}"
        #prepare edit payload with existing texture set
        edit = {**fields, "texture_set_id": texture_id}
        edit.pop("username")
        #DVD edit by an unknown user should fail
        self.assertEqual(multipart_request(f"/api/dvds/user/missing/{dvd_id}", "PATCH", edit, {})[0], 404)
        #editing an account dvd texture with a non-existent texture set should fail
        self.assertEqual(multipart_request(path, "PATCH", {**edit, "texture_set_id": str(uuid4())}, {})[0], 404)
        #editing dvd with invalid actors should fail, NOTE: actors must be a valid JSON array of strings
        self.assertEqual(multipart_request(path, "PATCH", {**edit, "actors": "bad"}, {})[0], 422)
        #editing dvd to have an empty title should fail
        self.assertEqual(multipart_request(path, "PATCH", {**edit, "title": " "}, {})[0], 422)
        #editing/creating new dvd texture set with invalid file types should fail
        self.assertEqual(multipart_request(path, "PATCH", edit, {"spine": ("bad.txt", b"bad")})[0], 422)
        #editing dvd texture set with empty files should fail
        self.assertEqual(multipart_request(path, "PATCH", edit, {"spine": ("bad.png", b"")})[0], 422)
        #failed edit should not alter database
        self.assertEqual(asyncio.run(request("/api/dvds/user/alice"))[1], [dvd])
        #failed edit should not create new uploads
        self.assertEqual(len(list((directory / "uploads").iterdir())), 1)

        other = {**fields, "title": "Other"}
        #add another DVD to create a potential duplicate scenario
        self.assertEqual(add_request(other, images)[0], 201)
        #editing a dvd to have another dvd's title should fail with a conflict
        self.assertEqual(multipart_request(path, "PATCH", {**edit, "title": "other"}, {"spine": images["spine"]})[0], 409)
        #uploads and the original DVD should remain unchanged after failed duplicate edit
        self.assertEqual(len(list((directory / "uploads").iterdir())), 2)
        self.assertEqual(asyncio.run(request(f"/api/dvds/{dvd_id}"))[1], dvd)

    def test_concurrent_duplicates_only_create_one_dvd(self):
        """Ensures concurrent equivalent DVD submissions create one catalog entry and one upload set."""
        directory, fields, images = self.setup_upload()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: add_request(fields, images), range(2)))
        #Adding two duplicate DVDs concurrently should result in one success and one conflict
        self.assertEqual(sorted(status for status, _ in results), [201, 409])
        #Only one set of uploads should exist after concurrent duplicate attempts
        self.assertEqual(len(list((directory / "uploads").iterdir())), 1)
        #Only one DVD should be listed for the user after concurrent duplicate attempts
        self.assertEqual(len(asyncio.run(request("/api/dvds/user/alice"))[1]), 1)

    def test_invalid_uploads_and_missing_user_leave_no_data(self):
        """Checks missing users, malformed metadata, empty files, and disallowed extensions leave no records or uploads."""
        directory, fields, images = self.setup_upload()
        #submitting with an unknown user should fail
        fields["username"] = "missing"
        self.assertEqual(add_request(fields, images)[0], 404)
        #submitting with malformed actors JSON should fail
        fields["username"] = "alice"
        fields["actors"] = "not json"
        self.assertEqual(add_request(fields, images)[0], 422)
        fields["actors"] = '["Actor"]'
        #submitting with an empty back face file should fail
        images["back_face"] = ("back.png", b"")
        self.assertEqual(add_request(fields, images)[0], 422)
        #submitting with a non image face file type should fail
        images["back_face"] = ("back.txt", b"not an image")
        self.assertEqual(add_request(fields, images)[0], 422)
        #failed create dvd request should leave no uploads
        self.assertEqual(list((directory / "uploads").iterdir()), [])
        #failed create dvd request should leave no changes in the db
        self.assertEqual(asyncio.run(request("/api/dvds/")), (200, []))
        self.assertEqual(asyncio.run(request("/api/dvds/user/alice")), (200, []))

    def test_file_write_error_rolls_back_database_and_files(self):
        """Simulates a disk failure during upload and verifies the database transaction and saved files are rolled back."""
        directory, fields, images = self.setup_upload()
        with patch("routes.dvd_routes.shutil.copyfileobj", side_effect=OSError("disk error")):
            with self.assertRaisesRegex(OSError, "disk error"):
                add_request(fields, images)
        #no upload paths were created
        self.assertEqual(list((directory / "uploads").iterdir()), [])
        #no changes should be present in the database after the failed upload
        self.assertEqual(asyncio.run(request("/api/dvds/")), (200, []))
        self.assertEqual(asyncio.run(request("/api/dvds/user/alice")), (200, []))

    def test_empty_and_missing(self):
        """Checks empty catalog responses and distinguishes unknown UUIDs from malformed UUID input."""
        #empty db should return an empty catalog
        self.assertEqual(asyncio.run(request("/api/dvds/")), (200, []))
        #retrieving unknown DVD should fail
        self.assertEqual(asyncio.run(request(f"/api/dvds/{uuid4()}"))[0], 404)
        #retrieving malformed UUID should fail
        self.assertEqual(asyncio.run(request("/api/dvds/not-a-uuid"))[0], 422)

    def test_dvds_and_texture_ids(self):
        """Verifies DVD detail and catalog responses include generated fields and links for every available texture set."""
        dvd_id, empty_id, first, second = (str(uuid4()) for _ in range(4))
        #create a dvd and two texture sets
        with self.engine.begin() as connection:
            connection.execute(
                text("INSERT INTO dvds (dvd_id, title, actors, directors, description) "
                     "VALUES (:id, 'Example', ARRAY['Actor'], ARRAY['Director'], 'Description'), "
                     "(:empty_id, 'No textures', ARRAY[]::text[], ARRAY[]::text[], '')"),
                {"id": dvd_id, "empty_id": empty_id},
            )
            connection.execute(
                text("INSERT INTO texture_sets (texture_set_id, dvd_id, front_face, back_face, spine) "
                     "VALUES (:first, :id, 'front', 'back', 'spine'), "
                     "(:second, :id, 'front2', 'back2', 'spine2')"),
                {"first": first, "second": second, "id": dvd_id},
            )
        status, dvd = asyncio.run(request(f"/api/dvds/{dvd_id}"))
        self.assertEqual(status, 200)
        #DVD texture set was correctly associated
        self.assertEqual(dvd, {
            "dvd_id": dvd_id, "title": "Example", "actors": ["Actor"],
            "directors": ["Director"], "description": "Description",
            "texture_set_ids": sorted([first, second]),
        })
        #DVD without texture sets should return an empty list
        status, dvds = asyncio.run(request("/api/dvds/"))
        self.assertEqual(status, 200)
        self.assertEqual(dvds[0], dvd)
        self.assertEqual(dvds[1]["texture_set_ids"], [])
        #
        status, texture = asyncio.run(request(f"/api/textures/{first}"))
        #Retrieving a texture set returns the correct texture face URLS
        self.assertEqual(status, 200)
        self.assertEqual(texture, {
            "texture_set_id": first,
            "front_face": f"http://localhost:8000/api/textures/{first}/front_face",
            "back_face": f"http://localhost:8000/api/textures/{first}/back_face",
            "spine": f"http://localhost:8000/api/textures/{first}/spine",
        })

    def test_user_dvds_include_only_each_users_selected_texture(self):
        """Checks each shelf exposes only its user's selected texture while catalog detail exposes all textures."""
        dvd_id, other_dvd, first, second, other_texture, alice, bob = (
            str(uuid4()) for _ in range(7)
        )

        #insert test data, two dvds, three texture sets, and three users
        with self.engine.begin() as connection:
            connection.execute(
                text("INSERT INTO dvds (dvd_id, title) VALUES (:id, 'Example'), "
                     "(:other, 'Other')"),
                {"id": dvd_id, "other": other_dvd},
            )
            connection.execute(
                text("INSERT INTO texture_sets (texture_set_id, dvd_id, front_face, back_face, spine) "
                     "VALUES (:first, :id, 'front', 'back', 'spine'), "
                     "(:second, :id, 'front', 'back', 'spine'), "
                     "(:other_texture, :other, 'front', 'back', 'spine')"),
                {"first": first, "second": second, "id": dvd_id,
                 "other_texture": other_texture, "other": other_dvd},
            )
            connection.execute(
                text("INSERT INTO accounts (user_id, username) VALUES "
                     "(:alice, 'alice'), (:bob, 'bob'), (:empty, 'empty')"),
                {"alice": alice, "bob": bob, "empty": str(uuid4())},
            )
            connection.execute(
                text("INSERT INTO account_dvds (user_id, dvd_id, texture_set_id) VALUES "
                     "(:alice, :id, :first), (:bob, :id, :second), "
                     "(:bob, :other, :other_texture)"),
                {"alice": alice, "bob": bob, "id": dvd_id, "first": first,
                 "second": second, "other": other_dvd, "other_texture": other_texture},
            )

        status, alice_dvds = asyncio.run(request("/api/dvds/user/alice"))
        #retrieving DVDs for a specific user should only return that user's DVDs
        self.assertEqual(status, 200)
        self.assertEqual(alice_dvds, [{
            "dvd_id": dvd_id, "title": "Example", "actors": [], "directors": [],
            "description": "", "texture_set_ids": [first],
        }])
        status, bob_dvds = asyncio.run(request("/api/dvds/user/bob"))
        self.assertEqual(status, 200)
        self.assertEqual([dvd["dvd_id"] for dvd in bob_dvds], [dvd_id, other_dvd])
        self.assertEqual([dvd["texture_set_ids"] for dvd in bob_dvds],
                         [[second], [other_texture]])
        #user with empty dvd list should return an empty list
        self.assertEqual(asyncio.run(request("/api/dvds/user/empty")), (200, []))
        #retrieving DVDs for a missing user should fail
        self.assertEqual(asyncio.run(request("/api/dvds/user/missing")), (404, {"detail": "User not found"}))
        #retrieving a specific DVD should return all associated texture sets
        self.assertEqual(
            asyncio.run(request(f"/api/dvds/{dvd_id}"))[1]["texture_set_ids"],
            sorted([first, second]),
        )


if __name__ == "__main__":
    unittest.main()
