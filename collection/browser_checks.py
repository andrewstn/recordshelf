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
        self.client.force_login(user)
        cookie = settings.SESSION_COOKIE_NAME
        subprocess.run(
            ["node", str(Path(__file__).with_suffix(".cjs"))],
            env={
                **os.environ,
                "PROFILE_URL": self.live_server_url + reverse("profile", args=[user.username]),
                "EMPTY_URL": self.live_server_url + reverse("profile", args=[empty.username]),
                "COOKIE_NAME": cookie,
                "TEST_SESSION": self.client.cookies[cookie].value,
            },
            check=True, timeout=60,
        )
