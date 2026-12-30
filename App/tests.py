from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, TestCase
from spotipy.exceptions import SpotifyException

from App.models.song import Song
from App.views import spotify_views


class SpotifyRateLimitTests(TestCase):
    def test_retry_helper_retries_429_with_retry_after(self):
        exc = SpotifyException(429, -1, "Too Many Requests", headers={"Retry-After": "2"})
        func = MagicMock(side_effect=[exc, {"ok": True}])

        with patch.object(spotify_views.time, "sleep") as mock_sleep:
            result = spotify_views._call_with_rate_limit_retry(func, max_retries=2)

        self.assertEqual(result, {"ok": True})
        self.assertEqual(func.call_count, 2)
        mock_sleep.assert_called_once_with(2.0)

    def test_retry_helper_aborts_when_wait_exceeds_cap(self):
        exc = SpotifyException(429, -1, "Too Many Requests", headers={"Retry-After": "120"})
        func = MagicMock(side_effect=exc)

        with patch.object(spotify_views.time, "sleep") as mock_sleep:
            with self.assertRaises(SpotifyException):
                spotify_views._call_with_rate_limit_retry(func, max_retries=3, max_wait=60)

        mock_sleep.assert_not_called()
        self.assertEqual(func.call_count, 1)

    def test_retry_helper_does_not_retry_non_429(self):
        exc = SpotifyException(404, -1, "Not Found")
        func = MagicMock(side_effect=exc)

        with patch.object(spotify_views.time, "sleep") as mock_sleep:
            with self.assertRaises(SpotifyException):
                spotify_views._call_with_rate_limit_retry(func, max_retries=3)

        mock_sleep.assert_not_called()
        self.assertEqual(func.call_count, 1)

    def test_search_include_bpm_false_skips_audio_features(self):
        api = object.__new__(spotify_views.Spotify_Api)
        api.spotify = MagicMock()
        api.spotify.search.return_value = {
            "tracks": {
                "items": [
                    {
                        "id": "track123",
                        "name": "Waltz Song",
                        "explicit": False,
                        "artists": [{"name": "Artist"}],
                        "album": {"name": "Album", "images": [{"url": "https://img"}]},
                        "duration_ms": 180000,
                    }
                ],
                "offset": 0,
                "total": 1,
            }
        }

        res = api.search("Waltz Song", "track", limit=1, verbose=False, include_bpm=False)
        self.assertEqual(res["total"], 1)
        self.assertEqual(res["track_list"][0]["tempo"], -1)
        api.spotify.audio_features.assert_not_called()

    def test_track_bpm_handles_missing_audio_features(self):
        api = object.__new__(spotify_views.Spotify_Api)
        api.spotify = MagicMock()
        api.spotify.audio_features.return_value = [None]
        self.assertEqual(api.track_bpm("track123"), -1)

    def test_match_local_tracks_skips_bpm_for_existing_and_stops_on_429(self):
        Song.objects.create(
            title="Already Matched", artist="Artist A", dance_type="Waltz", spotify_track_id="existing_id"
        )
        Song.objects.create(
            title="Local Existing", artist="Artist A", dance_type="Waltz", spotify_track_id=None
        )
        Song.objects.create(
            title="Local Rate Limited", artist="Artist B", dance_type="Tango", spotify_track_id=None
        )
        Song.objects.create(
            title="Should Not Reach", artist="Artist C", dance_type="Foxtrot", spotify_track_id=None
        )

        mock_api = MagicMock()
        mock_api.search.side_effect = [
            {
                "total": 1,
                "track_list": [
                    {
                        "id": "existing_id",
                        "name": "Already Matched",
                        "artist_name": "Artist A",
                        "cover_art": "https://img",
                    }
                ],
            },
            SpotifyException(429, -1, "Too Many Requests", headers={"Retry-After": "120"}),
        ]

        request = RequestFactory().get("/spotify_match_local_tracks/")
        request.user = SimpleNamespace(username="admin", is_authenticated=True)

        old_api = spotify_views.this.spotify_api
        spotify_views.this.spotify_api = mock_api
        try:
            with (
                patch("App.views.song_crud.authorized", return_value=True),
                patch.object(spotify_views.time, "sleep"),
            ):
                response = spotify_views.spotify_match_local_tracks(request)
        finally:
            spotify_views.this.spotify_api = old_api

        self.assertEqual(response.status_code, 302)
        self.assertEqual(mock_api.search.call_count, 2)
        mock_api.track_bpm.assert_not_called()
        for call in mock_api.search.call_args_list:
            self.assertIs(call.kwargs.get("include_bpm"), False)

    def test_match_local_tracks_fetches_bpm_only_for_new_track(self):
        Song.objects.create(
            title="New Waltz", artist="Artist N", dance_type="Waltz", spotify_track_id=None
        )
        mock_api = MagicMock()
        mock_api.search.return_value = {
            "total": 1,
            "track_list": [
                {
                    "id": "new_id_123",
                    "name": "New Waltz",
                    "artist_name": "Artist N",
                    "cover_art": "https://img",
                }
            ],
        }
        mock_api.track_bpm.return_value = 92

        request = RequestFactory().get("/spotify_match_local_tracks/")
        request.user = SimpleNamespace(username="admin", is_authenticated=True)

        old_api = spotify_views.this.spotify_api
        spotify_views.this.spotify_api = mock_api
        try:
            with (
                patch("App.views.song_crud.authorized", return_value=True),
                patch.object(spotify_views.time, "sleep"),
            ):
                response = spotify_views.spotify_match_local_tracks(request)
        finally:
            spotify_views.this.spotify_api = old_api

        self.assertEqual(response.status_code, 302)
        mock_api.track_bpm.assert_called_once_with("new_id_123")
        created = Song.objects.get(spotify_track_id="new_id_123")
        self.assertEqual(created.bpm, 92)
        self.assertEqual(created.dance_type, "Waltz")
