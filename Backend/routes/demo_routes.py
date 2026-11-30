import logging
import os
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import text
from sqlalchemy.engine import Connection

from database import get_connection
from routes import texture_routes

router = APIRouter()
logger = logging.getLogger(__name__)
SNAPSHOT_FILE = Path(__file__).resolve().parents[1] / "demo_data" / "snapshot.json"


class DemoTexture(BaseModel):
    id: UUID
    front_face: str
    back_face: str
    spine: str


class DemoDVD(BaseModel):
    title: str
    actors: list[str]
    directors: list[str]
    description: str
    textures: list[DemoTexture]


class DemoSnapshot(BaseModel):
    dvds: list[DemoDVD]


class DemoResponse(BaseModel):
    username: str
    snapshot_dvds: int
    added_to_shelf: int


def load_snapshot() -> DemoSnapshot:
    try:
        snapshot = DemoSnapshot.model_validate_json(SNAPSHOT_FILE.read_bytes())
    except (OSError, ValidationError) as exc:
        logger.error("Cannot load demo snapshot: %s", exc)
        raise HTTPException(status_code=503, detail="Demo snapshot is unavailable or invalid") from exc

    texture_ids = set()
    for dvd in snapshot.dvds:
        if not dvd.title.strip() or not dvd.textures:
            raise HTTPException(status_code=503, detail="Demo snapshot contains an invalid DVD")
        for texture in dvd.textures:
            if texture.id in texture_ids:
                raise HTTPException(status_code=503, detail="Demo snapshot contains duplicate texture IDs")
            texture_ids.add(texture.id)
            for value in (texture.front_face, texture.back_face, texture.spine):
                path = texture_routes.resolve_demo_texture(value)
                if path is None or not path.is_file():
                    logger.error("Demo texture is missing or invalid: %s", value)
                    raise HTTPException(status_code=503, detail="Demo texture is missing or invalid")
    if not snapshot.dvds:
        raise HTTPException(status_code=503, detail="Demo snapshot contains no DVDs")
    return snapshot


@router.post("/seed", response_model=DemoResponse)
def seed_demo(connection: Connection = Depends(get_connection)):
    if os.environ.get("ENABLE_DEMO_SEED") != "1":
        raise HTTPException(status_code=404, detail="Demo seeding is disabled")

    snapshot = load_snapshot()
    added = 0
    with connection.begin():
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('virtual-dvd-shelf-demo-seed'))"))
        connection.execute(text(
            "INSERT INTO accounts (username) VALUES ('demoUser') ON CONFLICT (username) DO NOTHING"
        ))
        user_id = connection.execute(
            text("SELECT user_id FROM accounts WHERE username = 'demoUser'")
        ).scalar_one()

        for dvd in snapshot.dvds:
            values = dvd.model_dump(exclude={"textures"})
            connection.execute(text(
                "INSERT INTO dvds (title, actors, directors, description) "
                "VALUES (:title, :actors, :directors, :description) ON CONFLICT DO NOTHING"
            ), values)
            dvd_id = connection.execute(text(
                "SELECT dvd_id FROM dvds WHERE dvd_normalize_text(title) = dvd_normalize_text(:title) "
                "AND dvd_normalize_names(actors) = dvd_normalize_names(CAST(:actors AS text[])) "
                "AND dvd_normalize_names(directors) = dvd_normalize_names(CAST(:directors AS text[]))"
            ), values).scalar_one()

            selected_texture = None
            for texture in dvd.textures:
                texture_id = uuid5(NAMESPACE_URL, f"virtual-dvd-shelf-demo:{texture.id}")
                paths = texture.model_dump(exclude={"id"})
                connection.execute(text(
                    "INSERT INTO texture_sets (texture_set_id, dvd_id, front_face, back_face, spine) "
                    "VALUES (:texture_id, :dvd_id, :front_face, :back_face, :spine) "
                    "ON CONFLICT (texture_set_id) DO NOTHING"
                ), {"texture_id": texture_id, "dvd_id": dvd_id, **paths})
                stored = connection.execute(text(
                    "SELECT dvd_id, front_face, back_face, spine FROM texture_sets "
                    "WHERE texture_set_id = :texture_id"
                ), {"texture_id": texture_id}).mappings().one()
                if stored["dvd_id"] != dvd_id or any(stored[face] != value for face, value in paths.items()):
                    raise HTTPException(status_code=409, detail="Demo texture ID conflicts with existing data")
                if selected_texture is None:
                    selected_texture = texture_id

            result = connection.execute(text(
                "INSERT INTO account_dvds (user_id, dvd_id, texture_set_id) "
                "VALUES (:user_id, :dvd_id, :texture_id) ON CONFLICT (user_id, dvd_id) DO NOTHING"
            ), {"user_id": user_id, "dvd_id": dvd_id, "texture_id": selected_texture})
            added += result.rowcount

    return DemoResponse(username="demoUser", snapshot_dvds=len(snapshot.dvds), added_to_shelf=added)
