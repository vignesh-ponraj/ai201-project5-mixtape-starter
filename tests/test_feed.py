"""
tests/test_feed.py — Mixtape

Tests for the "Friends Listening Now" feed.

Regression coverage for Issue #2: the feed must only surface friends who
listened within the recent "now" window, not everyone from the last day.
"""

import pytest
from datetime import datetime, timedelta, timezone
from app import create_app, db
from models import User, Song, ListeningEvent, friendships
from services.feed_service import get_friends_listening_now, RECENT_THRESHOLD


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
        me = User(username="me", email="me@example.com")
        active_friend = User(username="active", email="active@example.com")
        stale_friend = User(username="stale", email="stale@example.com")
        db.session.add_all([me, active_friend, stale_friend])
        db.session.flush()

        for other in (active_friend, stale_friend):
            db.session.execute(friendships.insert().values(user_id=me.id, friend_id=other.id))
            db.session.execute(friendships.insert().values(user_id=other.id, friend_id=me.id))

        song = Song(title="Now Playing", artist="Various", shared_by=me.id)
        db.session.add(song)
        db.session.flush()

        now = datetime.now(timezone.utc)
        # active_friend listened just now; stale_friend listened 3 hours ago
        db.session.add(ListeningEvent(
            user_id=active_friend.id, song_id=song.id,
            listened_at=now - timedelta(minutes=5),
        ))
        db.session.add(ListeningEvent(
            user_id=stale_friend.id, song_id=song.id,
            listened_at=now - timedelta(hours=3),
        ))
        db.session.commit()
        yield {"me": me}


def test_listening_now_excludes_stale_friends(app, seed):
    """A friend who listened hours ago must not appear in 'listening now'."""
    with app.app_context():
        feed = get_friends_listening_now(seed["me"].id)
        usernames = [entry["friend"]["username"] for entry in feed]
        assert "active" in usernames
        assert "stale" not in usernames  # Bug (24h window) wrongly included them


def test_recent_threshold_is_a_now_window():
    """The recency window represents 'now', not a full day."""
    assert RECENT_THRESHOLD <= timedelta(hours=1)
