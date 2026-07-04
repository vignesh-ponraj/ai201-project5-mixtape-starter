# Project 5: Mixtape Bug Hunt — Submission

All **five** open issues were fixed, each as its own commit on the `bugfix/mixtape`
branch. Regression tests were added for two of the fixes (Issues #2 and #4).

```
88d3474 fix: remove tag join that duplicates songs in search results     (Issue #3)
fce4d8d fix: scope 'Friends Listening Now' to a real-time window          (Issue #2)
8b9bf53 fix: notify song sharer when their song is rated                  (Issue #4)
16d3c4c fix: return every song in a playlist, not all but the last        (Issue #5)
878fd56 fix: increment listening streak on Sundays instead of resetting   (Issue #1)
```

Full test suite: `17 passed`.

---

## AI Usage

I used Claude (Claude Code) throughout, but kept the "read → hypothesize → verify by
running the code → fix" discipline so the AI never got to declare a root cause I hadn't
confirmed myself.

**Where AI helped:**

- **Orientation.** I had the AI summarize each `services/*.py` file's responsibility and
  trace the route → service call chains (e.g. `POST /songs/<id>/rate` → `rate_song`). This
  is what the codebase map below is built from.
- **Explaining a surprising result.** For Issue #3, the existing duplicate test
  (`test_search_no_duplicates_multi_tag_song`) *passed* even though the query outer-joins a
  one-to-many table. The AI explained that SQLAlchemy 2.0's **legacy `Query.all()` uniquifies
  ORM entities by identity**, which masks the duplicate rows. That pointed me at the right
  mental model, but I did **not** take it on faith —
- **Where I verified / overrode it.** I confirmed the Issue #3 nuance empirically before
  changing anything: I ran the raw join (`query(Song.id, song_tags.c.tag_id)`) and saw **3
  rows** for a 3-tag song, versus **1** from `query(Song).all()`. That proved the duplication
  is real at the SQL layer and only hidden by ORM uniquing — so the honest fix is to remove
  the pointless join, not to "add `.distinct()` to fix a duplicate you can see," which the AI
  first suggested. I also independently reproduced Issues #2 and #4 by calling the services
  against seeded data (see each RCA entry) rather than trusting a described symptom.
- **Datetime sanity check.** For Issue #1 I confirmed with the AI that Python's
  `datetime.weekday()` returns `6` for Sunday (Mon=0 … Sun=6), then read the branch myself to
  see the guard was excluding exactly that day.

The one place AI was actively misleading was Issue #3: because the test passed, an
"AI-finds-the-bug-first" approach would have called it already-fixed or bolted on a
`.distinct()`. Reproducing at the SQL layer myself is what revealed the latent duplication
and the cleaner fix.

---

## Codebase Map

Written before touching any bug. Mixtape is a Flask app using the application-factory
pattern with a thin-routes / fat-services split.

### Main files and their roles

- **`app.py`** — App factory `create_app()`. Instantiates the shared `db = SQLAlchemy()`,
  registers four blueprints under URL prefixes (`/songs`, `/playlists`, `/users`, `/feed`),
  and calls `db.create_all()`. Must be started with `FLASK_APP=app:create_app flask run`;
  `python app.py` triggers a double-import of the models.
- **`models.py`** — Six SQLAlchemy models plus three association tables:
  - `User`, `Song`, `Tag`, `ListeningEvent`, `Rating`, `Playlist`, `Notification`.
  - `friendships` — symmetric many-to-many join on `User` (both directions inserted
    explicitly in the seed).
  - `song_tags` — many-to-many between `Song` and `Tag`.
  - `playlist_entries` — many-to-many between `Playlist` and `Song`, **with extra columns**
    `position` (explicit ordering, not insertion order), `added_by`, and `added_at`.
  - Ratings are their own model (`Rating`, score 1–5) with a `UniqueConstraint(user_id,
    song_id)` — a user has at most one rating per song.
- **`routes/`** — One blueprint per area. Every route does only request parsing and JSON
  formatting, then delegates to a service. `routes/songs.py` handles search, rating, and
  recording listens; `routes/feed.py` exposes listening-now and activity feeds;
  `routes/playlists.py` and `routes/users.py` cover the rest.
- **`services/`** — All business logic. This is where every bug lived.
  - `streak_service.py` — `record_listening_event()` + `update_listening_streak()`.
  - `feed_service.py` — `get_friends_listening_now()` (recency-filtered) and
    `get_activity_feed()` (last-N, unfiltered).
  - `search_service.py` — `search_songs()` title/artist ILIKE search.
  - `notification_service.py` — `create_notification()`, `add_to_playlist()`, `rate_song()`,
    `get_notifications()`, `mark_as_read()`.
  - `playlist_service.py` — `get_playlist_songs()` (ordered by `position`) and metadata
    getters.
- **`seed_data.py`** — Drops and recreates the DB with 5 users, 13 songs (deliberately with
  0/1/3-tag variants to expose the search bug), 3 playlists, listening events both "recent"
  (~10 min ago) and "older" (2 h – 14 days ago), and one *working* playlist-add notification
  so the missing rating notification stands out by comparison.
- **`tests/`** — `test_streaks.py`, `test_search.py`, `test_playlists.py` ship with the repo
  and encode the correct expected behavior (several fail against the buggy code). I added
  `test_feed.py` and `test_notifications.py`.

### Data flow — rating a song (and the notification it should trigger)

`POST /songs/<song_id>/rate` (`routes/songs.py`) parses `user_id` and `score` from the JSON
body and calls `rate_song(user_id, song_id, int(score))` in `notification_service.py`. That
function validates the score range, loads the `Song` and rating `User`, then upserts a
`Rating` row (updates the score if one already exists thanks to the unique constraint, else
inserts) and commits. It should then create a `Notification` of type `song_rated` addressed
to `song.shared_by` — mirroring `add_to_playlist()`, which fires a `song_added_to_playlist`
notification to the same recipient. `get_notifications(user_id)` later reads them back newest
-first via `desc(Notification.created_at)`. (Issue #4 was that the notification step was
entirely missing from `rate_song`.)

### Patterns I noticed

- **Thin routes, fat services.** Every route immediately delegates; all logic and all bugs
  live in `services/`. Trace symptoms backward from route to service.
- **Explicit ordering via join-table columns.** Playlist order comes from
  `playlist_entries.position`, not insertion order — so ordering bugs surface in the query's
  `order_by`/slicing, not the append order.
- **Parallel notification flows.** `add_to_playlist` and `rate_song` are meant to be
  structurally identical "do the action, then notify `song.shared_by` unless it's the actor."
  Comparing the two line-by-line is what exposes Issue #4.
- **Timezone-aware `datetime.now(timezone.utc)` everywhere**, but SQLite stores naive
  datetimes — the code defensively re-attaches `tzinfo=utc` when reading `last_listened_at`.

---

## Root Cause Analysis

### Issue #1 — My listening streak keeps resetting

**How I reproduced it.** The shipped test `test_streak_increments_on_sunday` failed: it calls
`update_listening_streak` with a Saturday then a Sunday and asserts the streak becomes `2`,
but it stayed at `1`. I also confirmed by reasoning about the seed — any user listening on a
Sunday after a Saturday listen would drop to 1.

**How I found the root cause.** `routes/songs.py` `POST /songs/<id>/listen` →
`record_listening_event` → `update_listening_streak` in `streak_service.py`. Reading the
branch conditions, the consecutive-day case was line 73:
`elif days_since_last == 1 and today.weekday() != 6:`. The moment of certainty was checking
what `weekday()` returns: Python's `datetime.weekday()` is Monday=0 … **Sunday=6**. So when
"today" is Sunday, `today.weekday() != 6` is `False`, the increment branch is skipped, and
control falls through to the `else` that resets the streak to 1.

**The root cause.** The increment for a legitimately consecutive day was gated on
`today.weekday() != 6`. That extra guard has no basis in the streak rules — it simply
excludes Sundays. Every Sunday listen (with a Saturday listen the day before) was treated as
if a day had been skipped, resetting the streak to 1 instead of incrementing it.

**The fix and side-effect check.** Removed the ` and today.weekday() != 6` clause so line 73
is just `elif days_since_last == 1:`. I re-ran the whole streak suite (5 tests): new-user
starts at 1, same-day doesn't double count, consecutive weekday increments, skipped day
resets, and the Sunday case now increments — all pass. No other code reads `weekday()`.

---

### Issue #2 — Friends Listening Now shows people from yesterday

**How I reproduced it.** I seeded the DB and called
`get_friends_listening_now(<simone's id>)`. It returned **nova**, whose only qualifying event
was a listen ~2 hours old, alongside darius who had listened ~10 minutes ago. "Listening
now" was surfacing someone who stopped listening two hours earlier. The seed comments confirm
intent: recent events are "within the past 30 minutes — should appear," older events are
"1–14 days ago — should NOT appear in listening now after fix."

**How I found the root cause.** `routes/feed.py` `GET /<user_id>/listening-now` →
`get_friends_listening_now` in `feed_service.py`. The filter is
`ListeningEvent.listened_at >= cutoff` where `cutoff = now - RECENT_THRESHOLD`. The only knob
is the module constant `RECENT_THRESHOLD = timedelta(hours=24)`.

**The root cause.** The recency window for a *real-time* "who is listening now" feed was set
to a full **24 hours**. Any friend who listened at any point in the last day — hours ago,
"yesterday" — passed the `>= cutoff` filter and appeared as if currently listening. The
boundary was simply too wide for the feature's meaning.

**The fix and side-effect check.** Narrowed `RECENT_THRESHOLD` to `timedelta(minutes=30)`,
matching the seed's "recent within the past 30 minutes" contract. I verified both sides of
the boundary: friends who listened ~5–20 min ago still appear; friends whose most recent
listen is hours ago no longer do. `get_activity_feed` is unaffected — it deliberately does
not use `RECENT_THRESHOLD` (it returns the last N events regardless of age). Added
`tests/test_feed.py` (`test_listening_now_excludes_stale_friends`,
`test_recent_threshold_is_a_now_window`).

---

### Issue #3 — The same song keeps showing up twice in search

**How I reproduced it.** This one is subtle. The shipped test
`test_search_no_duplicates_multi_tag_song` *passes* against the buggy code, and calling
`search_songs("Crown Heights")` returns exactly one result. So the visible symptom does
**not** reproduce in this environment. I dug at the SQL layer instead:

```python
# 3-tag song "Crown Heights Anthem"
query(Song).outerjoin(song_tags, ...).filter(title ilike ...).all()   -> 1 row
query(Song.id, song_tags.c.tag_id).outerjoin(...).filter(...).all()   -> 3 rows
```

The join genuinely emits **three** rows for a three-tag song.

**How I found the root cause.** `routes/songs.py` `/search` → `search_songs` in
`search_service.py`. The query outer-joins `song_tags` but the join column appears **nowhere**
in the filter or the projection — the filter is purely on `Song.title`/`Song.artist`, and
tags are loaded separately via the `Song.tags` relationship in `to_dict()`. The moment of
certainty was the raw-column query above: the join multiplies rows by tag count. The reason
the final output isn't duplicated today is that SQLAlchemy 2.0's **legacy `Query.all()`
uniquifies ORM entities by primary-key identity**, collapsing the 3 rows back to 1. That
uniquing is the only thing hiding the bug.

**The root cause.** An unnecessary `outerjoin(song_tags)` on a one-to-many relationship
produces one result row per tag (the "second code path" the hint alludes to — songs with 2+
tags). The duplication is real in the result set the SQL returns; it is currently masked by
ORM identity-uniquing, so it's a latent bug that would resurface the instant the code moved
to `select().scalars().all()` or selected any tag column.

**The fix and side-effect check.** Removed the dead `outerjoin` entirely (and the now-unused
`Tag`/`song_tags` imports), leaving a plain filter on title/artist. Results are now
one-row-per-song by construction, independent of ORM uniquing. All five search tests pass:
matching by title and artist still works, no-tag / one-tag / multi-tag songs each appear
once, and a no-match query returns `[]`. Tags still render correctly in each result because
they come from the `Song.tags` relationship, which the join never fed.

---

### Issue #4 — Notified when a friend added my song to a playlist, but not when they rated it

**How I reproduced it.** I recorded the sharer's notification count, called
`rate_song(nova_id, crown_heights_id, 5)` (a song shared by someone else), and re-counted:
`before = 0, after = 0`. Rating produced **no** notification, whereas the seed contains a
working `song_added_to_playlist` notification and `add_to_playlist` demonstrably creates one.

**How I found the root cause.** `routes/songs.py` `POST /songs/<id>/rate` → `rate_song` in
`notification_service.py`. Reading `rate_song` end to end: it validates the score, loads the
song and rater, upserts the `Rating`, and commits — then **returns**. Comparing it
line-by-line against its sibling `add_to_playlist` in the same file, the difference is stark:
`add_to_playlist` ends with `if song.shared_by != added_by_user_id: create_notification(...)`,
and `rate_song` has no equivalent block at all. The notification step is simply absent.

**The root cause.** Architecturally the two interaction flows are supposed to mirror each
other — perform the action, then notify the song's original sharer unless the actor *is* the
sharer. `rate_song` implemented the action half but was missing the notification half
entirely. Not a typo — a whole missing step.

**The fix and side-effect check.** After the commit in `rate_song`, added the mirror block:

```python
if song.shared_by != user_id:
    create_notification(
        user_id=song.shared_by,
        notification_type="song_rated",
        body=f"{rater.username} rated your song '{song.title}' {score}/5.",
    )
```

I placed it *after* `db.session.commit()` so the rating persists even if notification
creation were to fail, matching `add_to_playlist`'s ordering. I checked the self-rating guard
(`song.shared_by != user_id`) so a user rating their own song gets no notification, and
verified `get_notifications` reads the new `song_rated` type back fine (it filters by
`user_id` only). Added `tests/test_notifications.py` covering both the notify and
don't-notify-yourself cases. The re-rating (upsert) path still works — it commits the score
change and notifies as well.

---

### Issue #5 — The last song in a playlist never shows up

**How I reproduced it.** The shipped tests `test_playlist_returns_all_songs` (expects 5, got
4) and `test_playlist_returns_songs_in_order` (expects `Track 1..5`) both failed. The last
element was consistently missing.

**How I found the root cause.** `routes/playlists.py` → `get_playlist_songs` in
`playlist_service.py`. The query correctly orders songs by `playlist_entries.position`, but
the return statement is `return [song.to_dict() for song in songs[:-1]]`. The `[:-1]` slice
drops the final element of the ordered list.

**The root cause.** The list comprehension sliced the fully-ordered song list with `[:-1]`,
which excludes the last item. Because the list is ordered by playlist position, the item
dropped is always the last song in the playlist — so an N-song playlist reported N-1 songs
and the final track never appeared.

**The fix and side-effect check.** Changed the return to iterate the full list:
`return [song.to_dict() for song in songs]`. Boundary check on both ends: a populated
playlist now returns all 5 songs in correct position order, and the empty-playlist case
(`test_empty_playlist_returns_empty_list`) still returns `[]` without error (`[][:-1]` was
already `[]`, so removing the slice didn't change that path). All three playlist tests pass.

---

## Regression Tests

- **`tests/test_feed.py`** — would have caught Issue #2: asserts a friend who listened hours
  ago is excluded from "listening now," and that the recency window is ≤ 1 hour.
- **`tests/test_notifications.py`** — would have caught Issue #4: asserts rating another
  user's song creates one `song_rated` notification for the sharer, and rating your own song
  creates none.

Run with `pytest tests/` — **17 passed**.
