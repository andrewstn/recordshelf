from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.http import HttpResponse
from django.core.cache import cache
from django.test import SimpleTestCase
from django.test import TestCase
from django.test import override_settings
from django.urls import reverse

from .discogs import fetch_discogs_master, search_discogs
from .spotify import RATE_LIMIT_CACHE_KEY, _album_cache_key, get_spotify_album_id
from .models import Artist, CollectionItem, Record
from .services import get_or_create_record
from .utils import clean_artist_name


class CleanArtistNameTests(SimpleTestCase):
    def test_removes_discogs_numeric_suffix(self):
        self.assertEqual(clean_artist_name("Clairo (2)"), "Clairo")
        self.assertEqual(clean_artist_name("Dijon (7)"), "Dijon")

    def test_leaves_non_discogs_suffixes_unchanged(self):
        self.assertEqual(clean_artist_name("The Band (Live)"), "The Band (Live)")
        self.assertEqual(clean_artist_name("!!!"), "!!!")

    def test_handles_blank_values(self):
        self.assertEqual(clean_artist_name(""), "")
        self.assertIsNone(clean_artist_name(None))


class GetOrCreateRecordArtistCleanupTests(TestCase):
    @patch("collection.services.fetch_discogs_master")
    def test_existing_artist_is_cleaned_by_discogs_id(self, mock_fetch_discogs_master):
        artist = Artist.objects.create(name="Clairo (2)", discogs_id="123")
        mock_fetch_discogs_master.return_value = {
            "title": "Charm",
            "year": 2024,
            "artists": [{"id": "123", "name": "Clairo (2)"}],
            "images": [{"resource_url": "https://example.com/charm.jpg"}],
        }

        record = get_or_create_record("456")

        artist.refresh_from_db()
        self.assertEqual(artist.name, "Clairo")
        self.assertEqual(record.artist, artist)


class ArtistDetailCleanupTests(TestCase):
    @patch("collection.views.fetch_discogs_artist_releases")
    @patch("collection.views.fetch_discogs_artist")
    def test_existing_artist_detail_cleans_database_name(self, mock_fetch_artist, mock_fetch_releases):
        artist = Artist.objects.create(name="EDEN (86)", discogs_id="86")
        mock_fetch_artist.return_value = {"name": "EDEN (86)", "profile": "", "images": []}
        mock_fetch_releases.return_value = ([], {"pages": 1, "page": 1})

        response = self.client.get(reverse("artist_detail", args=[86]))

        self.assertEqual(response.status_code, 200)
        artist.refresh_from_db()
        self.assertEqual(artist.name, "EDEN")
        self.assertContains(response, "EDEN")
        self.assertNotContains(response, "EDEN (86)")


class AlbumDetailCleanupTests(TestCase):
    @patch("collection.views.get_spotify_album_id", return_value=(None, "not_found"))
    @patch("collection.views.fetch_discogs_master")
    @patch("collection.views.posthog")
    def test_album_detail_cleans_discogs_artist_suffixes(
        self,
        mock_posthog,
        mock_fetch_discogs_master,
        mock_get_spotify_album_id,
    ):
        mock_fetch_discogs_master.return_value = {
            "title": "Charm",
            "year": 2024,
            "artists": [{"id": "123", "name": "Clairo (2)"}],
            "images": [],
        }

        response = self.client.get(reverse("album_detail", args=[456]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Clairo")
        self.assertNotContains(response, "Clairo (2)")
        mock_get_spotify_album_id.assert_called_once_with(
            "Charm",
            "Clairo",
            include_status=True,
            allow_live_lookup=False,
        )

    @patch("collection.views.get_spotify_album_id")
    @patch("collection.views.fetch_discogs_master")
    @patch("collection.views.posthog")
    def test_album_detail_can_use_known_spotify_album_override(
        self,
        mock_posthog,
        mock_fetch_discogs_master,
        mock_get_spotify_album_id,
    ):
        mock_fetch_discogs_master.return_value = {
            "title": "Blonde",
            "year": 2016,
            "artists": [{"id": "123", "name": "Frank Ocean"}],
            "images": [],
        }

        response = self.client.get(reverse("album_detail", args=[1046042]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "open.spotify.com/embed/album/3mH6qwIy9crq0I9YQbOuDf")
        self.assertContains(response, 'title="Listen to Blonde on Spotify"')
        mock_get_spotify_album_id.assert_not_called()

    @patch("collection.views.get_spotify_album_id")
    @patch("collection.views.fetch_discogs_master")
    @patch("collection.views.posthog")
    def test_album_detail_can_use_manual_spotify_album_id(
        self,
        mock_posthog,
        mock_fetch_discogs_master,
        mock_get_spotify_album_id,
    ):
        mock_fetch_discogs_master.return_value = {
            "title": "Charm",
            "year": 2024,
            "artists": [{"id": "123", "name": "Clairo"}],
            "images": [],
        }

        response = self.client.get(
            reverse("album_detail", args=[456]),
            {"spotify_id": "1KNUCVXgIxKUGiuEB8eG0i"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "open.spotify.com/embed/album/1KNUCVXgIxKUGiuEB8eG0i")
        mock_get_spotify_album_id.assert_not_called()

    @patch("collection.views.get_spotify_album_id", return_value=(None, "lookup_disabled"))
    @patch("collection.views.fetch_discogs_master")
    @patch("collection.views.posthog")
    def test_album_detail_hides_cache_internals_from_public(
        self,
        mock_posthog,
        mock_fetch_discogs_master,
        mock_get_spotify_album_id,
    ):
        mock_fetch_discogs_master.return_value = {
            "title": "Charm",
            "year": 2024,
            "artists": [{"id": "123", "name": "Clairo"}],
            "images": [],
        }

        response = self.client.get(reverse("album_detail", args=[456]))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Stream Not Cached Yet")
        self.assertNotContains(response, "Find Spotify Embed")

    @patch("collection.views.get_spotify_album_id", return_value=(None, "lookup_disabled"))
    @patch("collection.views.fetch_discogs_master")
    @patch("collection.views.posthog")
    def test_staff_album_detail_can_show_spotify_refresh_button(
        self,
        mock_posthog,
        mock_fetch_discogs_master,
        mock_get_spotify_album_id,
    ):
        staff = get_user_model().objects.create_user(
            username="staff",
            email="staff@example.com",
            password="password123",
            is_staff=True,
        )
        self.client.force_login(staff)
        mock_fetch_discogs_master.return_value = {
            "title": "Charm",
            "year": 2024,
            "artists": [{"id": "123", "name": "Clairo"}],
            "images": [],
        }

        response = self.client.get(reverse("album_detail", args=[456]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Stream Not Cached Yet")
        self.assertContains(response, reverse("refresh_spotify_album", args=[456]))
        self.assertContains(response, "Find Spotify Embed")


class RefreshSpotifyAlbumTests(TestCase):
    album_data = {
        "title": "Charm",
        "year": 2024,
        "artists": [{"id": "123", "name": "Clairo"}],
        "images": [],
    }

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="collector",
            email="collector@example.com",
            password="password123",
        )
        self.staff = get_user_model().objects.create_user(
            username="staff",
            email="staff@example.com",
            password="password123",
            is_staff=True,
        )

    @patch("collection.views.fetch_discogs_master", return_value=album_data)
    @patch("collection.views.get_spotify_album_id", return_value=("spotify-id", "matched"))
    def test_refresh_spotify_album_requires_staff(self, mock_get_spotify_album_id, mock_fetch_discogs_master):
        self.client.force_login(self.user)

        response = self.client.post(reverse("refresh_spotify_album", args=[456]))

        self.assertEqual(response.status_code, 403)
        mock_fetch_discogs_master.assert_not_called()
        mock_get_spotify_album_id.assert_not_called()

    @patch("collection.views.fetch_discogs_master", return_value=album_data)
    @patch("collection.views.get_spotify_album_id", return_value=("spotify-id", "matched"))
    def test_staff_refresh_spotify_album_runs_live_lookup(self, mock_get_spotify_album_id, mock_fetch_discogs_master):
        self.client.force_login(self.staff)

        response = self.client.post(reverse("refresh_spotify_album", args=[456]))

        self.assertRedirects(response, reverse("album_detail", args=[456]), fetch_redirect_response=False)
        mock_get_spotify_album_id.assert_called_once_with(
            "Charm",
            "Clairo",
            include_status=True,
            allow_live_lookup=True,
        )
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn("Spotify embed found and cached.", messages)

    @patch("collection.views.fetch_discogs_master", return_value=album_data)
    @patch("collection.views.get_spotify_album_id", return_value=(None, "rate_limited"))
    def test_staff_refresh_spotify_album_handles_rate_limit(self, mock_get_spotify_album_id, mock_fetch_discogs_master):
        self.client.force_login(self.staff)

        response = self.client.post(reverse("refresh_spotify_album", args=[456]))

        self.assertRedirects(response, reverse("album_detail", args=[456]), fetch_redirect_response=False)
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn("Spotify is rate-limiting lookups right now. Please try again later.", messages)


class SpotifyAlbumLookupTests(TestCase):
    class Response:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self.payload = payload or {}

        def json(self):
            return self.payload

    def setUp(self):
        cache.clear()

    @override_settings(SPOTIFY_CLIENT_ID="client", SPOTIFY_CLIENT_SECRET="secret")
    @patch("collection.spotify.requests.get")
    @patch("collection.spotify.requests.post")
    def test_refreshes_cached_token_after_unauthorized_search(self, mock_post, mock_get):
        cache.set("spotify:client_credentials_token", "stale-token")
        mock_post.return_value = self.Response(200, {
            "access_token": "fresh-token",
            "expires_in": 3600,
        })
        mock_get.side_effect = [
            self.Response(401),
            self.Response(200, {"albums": {"items": [{"id": "spotify-album-id"}]}}),
        ]

        album_id = get_spotify_album_id("Charm", "Clairo")

        self.assertEqual(album_id, "spotify-album-id")
        self.assertEqual(mock_post.call_count, 1)
        self.assertEqual(mock_get.call_count, 2)
        self.assertEqual(mock_get.call_args.kwargs["headers"]["Authorization"], "Bearer fresh-token")

    @override_settings(SPOTIFY_CLIENT_ID="client", SPOTIFY_CLIENT_SECRET="secret")
    @patch("collection.spotify.requests.get")
    @patch("collection.spotify.requests.post")
    def test_search_api_errors_are_not_cached_as_missing_albums(self, mock_post, mock_get):
        mock_post.return_value = self.Response(200, {
            "access_token": "token",
            "expires_in": 3600,
        })
        mock_get.side_effect = [
            self.Response(500),
            self.Response(500),
        ]

        self.assertIsNone(get_spotify_album_id("Charm", "Clairo"))
        self.assertIsNone(get_spotify_album_id("Charm", "Clairo"))

        self.assertEqual(mock_get.call_count, 2)

    @override_settings(SPOTIFY_CLIENT_ID="client", SPOTIFY_CLIENT_SECRET="secret")
    @patch("collection.spotify.requests.get")
    @patch("collection.spotify.requests.post")
    def test_rate_limit_status_is_cached_from_retry_after(self, mock_post, mock_get):
        mock_post.return_value = self.Response(200, {
            "access_token": "token",
            "expires_in": 3600,
        })
        response = self.Response(429)
        response.headers = {"Retry-After": "3600"}
        mock_get.return_value = response

        self.assertEqual(get_spotify_album_id("Charm", "Clairo", include_status=True), (None, "rate_limited"))
        self.assertEqual(get_spotify_album_id("Blonde", "Frank Ocean", include_status=True), (None, "rate_limited"))

        self.assertEqual(mock_get.call_count, 1)

    @override_settings(SPOTIFY_CLIENT_ID="client", SPOTIFY_CLIENT_SECRET="secret")
    @patch("collection.spotify.requests.get")
    @patch("collection.spotify.requests.post")
    def test_cached_album_id_is_returned_even_when_search_is_rate_limited(self, mock_post, mock_get):
        cache_key = _album_cache_key("Frank Ocean", "Blonde")
        cache.set(cache_key, "3mH6qwIy9crq0I9YQbOuDf")
        cache.set(RATE_LIMIT_CACHE_KEY, True, 3600)

        self.assertEqual(
            get_spotify_album_id("Blonde", "Frank Ocean", include_status=True),
            ("3mH6qwIy9crq0I9YQbOuDf", "matched"),
        )
        mock_post.assert_not_called()
        mock_get.assert_not_called()

    @override_settings(SPOTIFY_CLIENT_ID="client", SPOTIFY_CLIENT_SECRET="secret")
    @patch("collection.spotify.requests.get")
    @patch("collection.spotify.requests.post")
    def test_cache_only_lookup_does_not_call_spotify_search(self, mock_post, mock_get):
        self.assertEqual(
            get_spotify_album_id("Charm", "Clairo", include_status=True, allow_live_lookup=False),
            (None, "lookup_disabled"),
        )
        mock_post.assert_not_called()
        mock_get.assert_not_called()


class DiscogsCachingTests(TestCase):
    class Response:
        status_code = 200

        def __init__(self, payload):
            self.payload = payload

        def json(self):
            return self.payload

    def setUp(self):
        cache.clear()

    @patch("collection.discogs.requests.get")
    def test_search_discogs_caches_normalized_query_page_and_sort(self, mock_get):
        mock_get.return_value = self.Response({
            "results": [{"id": 123, "title": "Frank Ocean - Blonde"}],
            "pagination": {"page": 1, "pages": 1},
        })

        first_results, first_pagination = search_discogs("  Blonde  ", page=1, sort_by="relevance")
        second_results, second_pagination = search_discogs("blonde", page=1, sort_by="relevance")

        self.assertEqual(first_results, second_results)
        self.assertEqual(first_pagination, second_pagination)
        self.assertEqual(mock_get.call_count, 1)

    @patch("collection.discogs.requests.get")
    def test_fetch_discogs_master_caches_release_details(self, mock_get):
        mock_get.return_value = self.Response({
            "id": 1046042,
            "title": "Blonde",
            "artists": [{"name": "Frank Ocean"}],
        })

        self.assertEqual(fetch_discogs_master(1046042)["title"], "Blonde")
        self.assertEqual(fetch_discogs_master(1046042)["title"], "Blonde")

        self.assertEqual(mock_get.call_count, 1)


class ApiRateLimitTests(TestCase):
    def setUp(self):
        cache.clear()

    @patch("collection.views.posthog")
    @patch("collection.views.prepare_discogs_search_results", return_value=[])
    @patch("collection.views.search_discogs", return_value=([], {}))
    def test_anonymous_search_is_rate_limited(self, mock_search, mock_prepare, mock_posthog):
        for _ in range(20):
            response = self.client.get(reverse("search"), {"q": "blonde"})
            self.assertEqual(response.status_code, 200)

        response = self.client.get(reverse("search"), {"q": "blonde"})

        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "You’re browsing a little fast.", status_code=429)

    @patch("collection.views.get_spotify_album_id", return_value=(None, "not_found"))
    @patch("collection.views.fetch_discogs_master")
    @patch("collection.views.posthog")
    def test_anonymous_album_detail_is_rate_limited(
        self,
        mock_posthog,
        mock_fetch_discogs_master,
        mock_get_spotify_album_id,
    ):
        mock_fetch_discogs_master.return_value = {
            "title": "Charm",
            "artists": [{"id": "123", "name": "Clairo"}],
            "images": [],
        }

        for _ in range(30):
            response = self.client.get(reverse("album_detail", args=[456]))
            self.assertEqual(response.status_code, 200)

        response = self.client.get(reverse("album_detail", args=[456]))

        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "Please wait a moment and try again.", status_code=429)

    @patch("collection.views.posthog")
    @patch("collection.views.prepare_discogs_search_results", return_value=[])
    @patch("collection.views.search_discogs", return_value=([], {}))
    def test_authenticated_search_gets_higher_rate_limit(self, mock_search, mock_prepare, mock_posthog):
        user = get_user_model().objects.create_user(
            username="collector",
            email="collector@example.com",
            password="password123",
        )
        self.client.force_login(user)

        for _ in range(20):
            response = self.client.get(reverse("search"), {"q": "blonde"})
            self.assertEqual(response.status_code, 200)


class RobotsTxtTests(TestCase):
    def test_robots_txt_discourages_expensive_routes(self):
        response = self.client.get(reverse("robots_txt"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/plain")
        self.assertContains(response, "Disallow: /collection/search/")
        self.assertContains(response, "Disallow: /collection/album/")
        self.assertContains(response, "Disallow: /admin/")


class AddRecordRedirectTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="collector",
            email="collector@example.com",
            password="password123",
        )
        self.artist = Artist.objects.create(name="Dijon", discogs_id="7")
        self.record = Record.objects.create(
            title="Absolutely",
            artist=self.artist,
            year=2021,
            discogs_id="123",
        )
        self.item = CollectionItem.objects.create(user=self.user, record=self.record)
        self.client.force_login(self.user)

    @patch("collection.views.posthog")
    @patch("collection.views.add_record_to_collection")
    def test_add_record_returns_to_safe_next_url(self, mock_add_record_to_collection, mock_posthog):
        mock_add_record_to_collection.return_value = (self.item, True)

        response = self.client.post(reverse("add_record"), {
            "discogs_id": "123",
            "next": "/collection/search/?q=dijon&sort=popularity",
        })

        self.assertRedirects(
            response,
            "/collection/search/?q=dijon&sort=popularity",
            fetch_redirect_response=False,
        )
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn("Added Absolutely to your collection!", messages)


class SearchPageQueryTests(TestCase):
    def test_popular_records_load_artists_in_the_initial_query(self):
        for index in range(3):
            artist = Artist.objects.create(name=f"Artist {index}", discogs_id=str(index))
            Record.objects.create(
                title=f"Album {index}",
                artist=artist,
                discogs_id=str(index),
            )

        with self.assertNumQueries(1):
            response = self.client.get(reverse("search"))

        self.assertEqual(response.status_code, 200)


class AlbumDetailAnalyticsTests(TestCase):
    album_data = {
        "title": "Absolutely",
        "artists": [{"name": "Dijon"}],
        "images": [],
    }

    @patch("collection.views.render", return_value=HttpResponse("ok"))
    @patch("collection.views.get_spotify_album_id", return_value=(None, "not_found"))
    @patch("collection.views.fetch_discogs_master")
    @patch("collection.views.posthog")
    def test_anonymous_album_view_uses_session_distinct_id(
        self,
        mock_posthog,
        mock_fetch_discogs_master,
        mock_get_spotify_album_id,
        mock_render,
    ):
        mock_fetch_discogs_master.return_value = self.album_data

        response = self.client.get(reverse("album_detail", args=[123]))

        self.assertEqual(response.status_code, 200)
        distinct_id = mock_posthog.identify_context.call_args.args[0]
        self.assertTrue(distinct_id.startswith("anon:"))
        self.assertNotEqual(distinct_id, "anonymous")
        self.assertEqual(distinct_id, f"anon:{self.client.session.session_key}")
        mock_posthog.capture.assert_called_once_with("album_viewed", properties={
            "discogs_id": 123,
            "in_collection": False,
            "in_wishlist": False,
        })

    @patch("collection.views.render", return_value=HttpResponse("ok"))
    @patch("collection.views.get_spotify_album_id", return_value=(None, "not_found"))
    @patch("collection.views.fetch_discogs_master")
    @patch("collection.views.posthog")
    def test_authenticated_album_view_uses_user_distinct_id(
        self,
        mock_posthog,
        mock_fetch_discogs_master,
        mock_get_spotify_album_id,
        mock_render,
    ):
        user = get_user_model().objects.create_user(
            username="collector",
            email="collector@example.com",
            password="password123",
        )
        self.client.force_login(user)
        mock_fetch_discogs_master.return_value = self.album_data

        response = self.client.get(reverse("album_detail", args=[123]))

        self.assertEqual(response.status_code, 200)
        mock_posthog.identify_context.assert_called_once_with(str(user.id))
