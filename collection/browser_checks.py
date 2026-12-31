"""Opt-in: python manage.py test collection.browser_checks (Node, playwright-core and Chrome)."""
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse

from .models import Artist, CollectionItem, Record


class CatalogBrowserChecks(StaticLiveServerTestCase):
    @patch("collection.views.posthog")
    def test_profile(self, _):
        user = get_user_model().objects.create_user(username="owner", email_verified=True)
        artist = Artist.objects.create(name="Artist", discogs_id="7")
        for index in range(17):
            record = Record.objects.create(artist=artist, title=f"Album {index}", discogs_id=str(index + 100))
            CollectionItem.objects.create(record=record, user=user)
            if index < 3:
                user.shelf.add(record)
        empty = get_user_model().objects.create_user(username="empty", email_verified=True)
        empty.wishlist.add(record)
        wishes = get_user_model().objects.create_user(username="wishes", email_verified=True)
        wishes.wishlist.add(*Record.objects.all())
        cookie = settings.SESSION_COOKIE_NAME
        self.client.force_login(wishes)
        wish_session = self.client.cookies[cookie].value
        self.client.cookies.clear()
        self.client.force_login(user)
        self.enterContext(patch("collection.views.fetch_discogs_master", return_value={
            "title": "Album", "artists": [{"id": 7, "name": "Artist"}],
        }))
        self.enterContext(patch("collection.views.get_spotify_album_id", return_value=(None, "not_found")))
        self.enterContext(patch("collection.views.fetch_discogs_artist", return_value={"name": "Artist"}))
        self.enterContext(patch("collection.views.fetch_discogs_artist_releases", return_value=([], {})))
        subprocess.run(
            ["node", str(Path(__file__).with_suffix(".cjs"))],
            env={
                **os.environ,
                "PROFILE_URL": self.live_server_url + reverse("profile", args=[user.username]),
                "EMPTY_URL": self.live_server_url + reverse("profile", args=[empty.username]),
                "WISH_URL": self.live_server_url + reverse("profile", args=[wishes.username]),
                "WISH_SESSION": wish_session,
                "COOKIE_NAME": cookie,
                "TEST_SESSION": self.client.cookies[cookie].value,
            },
            check=True, timeout=60,
        )
