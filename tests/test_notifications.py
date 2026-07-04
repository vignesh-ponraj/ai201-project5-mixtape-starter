"""
tests/test_notifications.py — Mixtape

Tests for notification generation on song interactions.

Regression coverage for Issue #4: rating a song must notify the song's
original sharer, mirroring the existing "added to playlist" notification.
"""

import pytest
from app import create_app, db
from models import User, Song
from services.notification_service import rate_song, get_notifications


@pytest.fixture
def app():
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    with app.app_context():
        db.create_all()
        yield app
        db.drop_all()


@pytest.fixture
def seed(app):
    with app.app_context():
        sharer = User(username="sharer", email="sharer@example.com")
        rater = User(username="rater", email="rater@example.com")
        db.session.add_all([sharer, rater])
        db.session.flush()

        song = Song(title="Neon City", artist="Synth Co", shared_by=sharer.id)
        db.session.add(song)
        db.session.commit()
        yield {"sharer": sharer, "rater": rater, "song": song}


def test_rating_a_song_notifies_the_sharer(app, seed):
    """Rating someone else's song creates a 'song_rated' notification for them."""
    with app.app_context():
        sharer_id, rater_id, song_id = seed["sharer"].id, seed["rater"].id, seed["song"].id

        assert get_notifications(sharer_id) == []

        rate_song(rater_id, song_id, 4)

        notes = get_notifications(sharer_id)
        assert len(notes) == 1  # Bug caused this to be 0
        assert notes[0]["type"] == "song_rated"
        assert "rater" in notes[0]["body"]


def test_rating_your_own_song_does_not_notify(app, seed):
    """Rating a song you shared yourself does not create a notification."""
    with app.app_context():
        sharer_id, song_id = seed["sharer"].id, seed["song"].id

        rate_song(sharer_id, song_id, 5)

        assert get_notifications(sharer_id) == []
