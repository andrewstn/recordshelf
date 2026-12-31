from datetime import timedelta
from html import unescape
import re
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from users.models import Activity
from .models import Artist, CollectionItem, Record


def links(response):
    return [unescape(url) for url in re.findall('href="([^"]+)"', response.content.decode())]


class CatalogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.host = users.create_user(username="andrew", email_verified=True)
        cls.visitor = users.create_user(
            username="guest", password="test-login", email_verified=True,
            onboarding_started_at=timezone.now(),
        )
        cls.artist = Artist.objects.create(name="Porter Robinson", discogs_id="123")
        cls.record = Record.objects.create(title="Worlds", artist=cls.artist, discogs_id="912")
        cls.copy = CollectionItem.objects.create(user=cls.host, record=cls.record, rating=4)
        cls.profile = reverse("profile", args=[cls.host.username])
        cls.album = reverse("album_detail", args=[912])

    def setUp(self):
        self.enterContext(patch("collection.views.posthog"))
        self.enterContext(patch("posthog.capture_exception"))

    def test_empty_shelf_still_has_owner_dialog_and_edit_fallback(self):
        self.client.force_login(self.host)
        response = self.client.get(self.profile)
        self.assertNotContains(response, 'id="shelf-container"')
        self.assertContains(response, 'id="shelf-modal"', count=1)
        self.assertContains(response, 'data-is-owner="true"')
        self.assertContains(response, 'Edit Variant / Rate', count=1)
        self.assertContains(response, 'data-shelved="false"')
        self.assertContains(response, reverse("edit_item", args=[self.copy.id]))
        self.assertContains(response, "★ 4/5")
        self.assertContains(response, "card-img paper")
        self.assertNotContains(response, "shelf-action")

    def test_visitor_cannot_manage_host_copy(self):
        self.client.force_login(self.visitor)
        response = self.client.get(self.profile)
        self.assertContains(response, 'id="modal-add"')
        self.assertNotContains(response, 'Edit Variant / Rate')
        for name in ("edit_item", "remove_item", "toggle_shelf", "toggle_favorite"):
            url = reverse(name, args=[self.copy.id])
            self.assertNotContains(response, url)
            self.assertEqual(self.client.post(url).status_code, 404)
        self.assertEqual(self.client.post(reverse("add_record"), {"discogs_id": "912"}).status_code, 302)
        self.assertTrue(self.visitor.collection.filter(record=self.record).exists())
        self.assertTrue(self.host.collection.filter(pk=self.copy.pk).exists())

    @patch("collection.views.get_spotify_album_id", return_value=(None, "lookup_disabled"))
    @patch("collection.views.fetch_discogs_master", return_value={"title": "Worlds"})
    def test_guest_login_returns_to_album_on_first_and_later_login(self, *_):
        self.host.shelf.add(self.record)
        response = self.client.get(self.profile)
        self.assertNotContains(response, 'id="modal-add"')
        self.assertContains(response, "Log in to save")
        login = unescape(re.search('data-login="([^"]+)"', response.content.decode())[1])
        target = parse_qs(urlsplit(login).query)["next"][0]
        self.assertEqual(urlsplit(target).path, self.album)
        self.assertNotContains(self.client.get(reverse("login")), 'name="next"')
        for _ in range(2):
            redirect = self.client.post(login, {"username": "guest", "password": "test-login", "next": target})
            self.assertRedirects(redirect, target)
            self.assertFalse(self.visitor.collection.exists())
            self.assertFalse(self.visitor.wishlist.exists())
            self.client.logout()

    @patch("collection.services.fetch_discogs_master")
    def test_failed_lookup_retry_without_art_and_duplicate(self, fetch):
        self.client.force_login(self.host)
        self.host.wishlist.add(self.record)
        data = {"discogs_id": "913", "next": "/collection/search/?q=something&page=2"}
        fetch.side_effect = [None, {"title": "Something", "images": []}]
        response = self.client.post(reverse("add_record"), data)
        self.assertEqual(response.url, data["next"])
        self.assertIn("We couldn’t load this record from Discogs. Try again.",
                      [str(m) for m in get_messages(response.wsgi_request)])
        self.assertFalse(Activity.objects.exists())
        self.assertTrue(self.host.wishlist.filter(pk=self.record.pk).exists())
        for _ in range(2):
            self.client.post(reverse("add_record"), data)
        self.assertEqual(Activity.objects.filter(activity_type="ADD").count(), 1)
        self.assertEqual(self.host.collection.get(record__discogs_id="913").record.cover_art_url, "")

    def test_copy_actions_return_to_owner_only_and_cleanup(self):
        self.client.force_login(self.host)
        target = self.profile + "?tab=collection&q=Worlds&page=2&view=list"
        for name in ("edit_item", "toggle_shelf", "toggle_favorite", "remove_item"):
            response = self.client.post(reverse(name, args=[self.copy.pk]), {"next": target, "rating": 5})
            self.assertEqual(response.url, target)
        self.host.refresh_from_db()
        self.assertFalse(self.host.shelf.exists())
        self.assertIsNone(self.host.favorite_record_id)
        self.assertFalse(self.host.collection.exists())

    def test_invalid_return_and_missing_csrf(self):
        self.client.force_login(self.host)
        url = reverse("edit_item", args=[self.copy.pk])
        for target in ("//example.org", "/accounts/guest/", "/collection/add/"):
            self.assertEqual(self.client.get(url, {"next": target}).context["next"], self.profile)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.host)
        self.assertEqual(client.post(reverse("remove_item", args=[self.copy.pk])).status_code, 403)

    def test_wishlist_distinguishes_owned_and_unowned_records(self):
        self.client.force_login(self.host)
        other = Record.objects.create(title="Nurture", artist=self.artist, discogs_id="913")
        self.host.wishlist.add(self.record, other)
        self.host.shelf.add(self.record)
        for view in ("grid", "list"):
            for headers in ({}, {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}):
                with self.subTest(view=view, headers=headers):
                    params = {"tab": "wishlist", "view": view}
                    response = self.client.get(self.profile, params, **headers)
                    self.assertContains(response, "In your collection", count=1)
                    self.assertContains(response, ">Add to collection</button>", count=1)
                    self.assertContains(response, ">Remove from wishlist</button>", count=2)
                    response = self.client.get(self.profile, dict(params, q="Worlds"), **headers)
                    self.assertNotContains(response, f'action="{reverse("add_record")}"')
                    self.assertContains(response, "In your collection")
                    self.assertContains(response, f'action="{reverse("toggle_wishlist")}"')
        self.client.post(reverse("toggle_wishlist"), {"discogs_id": "912"})
        self.assertFalse(self.host.wishlist.filter(pk=self.record.pk).exists())
        self.assertTrue(self.host.shelf.filter(pk=self.record.pk).exists())
        self.assertEqual(self.host.collection.get(record=self.record).rating, 4)

    def test_ownership_label_and_wishlist_controls_are_private_to_owner(self):
        self.host.wishlist.add(self.record)
        for user in (None, self.visitor):
            if user:
                self.client.force_login(user)
            response = self.client.get(self.profile, {"tab": "wishlist"},
                                       HTTP_X_REQUESTED_WITH="XMLHttpRequest")
            self.assertContains(response, "Worlds")
            self.assertNotContains(response, "In your collection")
            self.assertNotContains(response, "Remove from wishlist")
            self.assertNotContains(response, "Add to collection")

    def test_wishlist_uses_explicit_return_and_clamps_last_page(self):
        self.client.force_login(self.host)
        self.host.wishlist.add(self.record)
        target = self.profile + "?tab=wishlist&q=Worlds&page=2&view=list"
        response = self.client.post(reverse("toggle_wishlist"), {"next": target, "discogs_id": "912"},
                                    HTTP_REFERER="/wrong/")
        self.assertEqual(response.url, target)
        self.assertFalse(self.host.wishlist.exists())
        self.assertEqual(self.client.get(target).url, target.replace("page=2", "page=1"))

    def test_wishlist_to_collection_only_creates_one_activity(self):
        self.client.force_login(self.visitor)
        self.visitor.wishlist.add(self.record)
        target = reverse("profile", args=["guest"]) + "?tab=wishlist&view=list"
        response = self.client.post(reverse("add_record"), {"next": target, "discogs_id": "912"})
        self.assertEqual(response.url, target)
        self.assertFalse(self.visitor.wishlist.exists())
        self.assertTrue(self.visitor.collection.filter(record=self.record).exists())
        self.assertEqual(self.visitor.activities.get().activity_type, "ADD")

    def test_enhanced_save_requires_available_record_and_room_on_shelf(self):
        self.client.force_login(self.host)
        headers = {"X-Requested-With": "XMLHttpRequest"}
        with patch("collection.services.fetch_discogs_master", return_value=None):
            response = self.client.post(reverse("add_record"), {"discogs_id": "988"}, headers=headers)
        self.assertEqual(response.status_code, 503)
        self.assertIn("Try again.", response.json()["message"])
        for index in range(6):
            record = Record.objects.create(title=f"Record {index}", artist=self.artist, discogs_id=str(index))
            self.host.shelf.add(record)
        url = reverse("toggle_shelf", args=[self.copy.pk])
        self.assertEqual(self.client.post(url, headers=headers).status_code, 409)
        self.assertEqual(self.host.shelf.count(), 6)
        self.assertFalse(Activity.objects.exists())
        self.host.shelf.remove(record)
        self.assertEqual(self.client.post(url, headers=headers).json()["status"], "success")
        self.assertTrue(self.host.shelf.filter(pk=self.record.pk).exists())

    def test_reorder_must_match_current_shelf(self):
        self.client.force_login(self.host)
        second = Record.objects.create(title="Nurture", artist=self.artist, discogs_id="999")
        self.host.shelf.add(self.record, second)
        url = reverse("update_shelf_order")
        order = [second.pk, self.record.pk]
        self.assertEqual(self.client.post(url, {"order": order}, content_type="application/json").status_code, 200)
        for invalid in ([second.pk], [second.pk, second.pk], [self.record.pk, 99999]):
            response = self.client.post(url, {"order": invalid}, content_type="application/json")
            self.assertEqual(response.status_code, 409)
        self.host.refresh_from_db()
        self.assertEqual(self.host.shelf_order, order)

    def test_catalog_fragments_and_full_pages_vary_separately(self):
        self.client.force_login(self.host)
        for tab in ("collection", "wishlist"):
            params = {"tab": tab, "view": "list"}
            full = self.client.get(self.profile, params)
            partial = self.client.get(self.profile, params, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
            for response in (full, partial):
                self.assertIn("X-Requested-With", response["Vary"])
                if tab == "collection":
                    self.assertContains(response, 'class="record-card flex flex-row"')
                else:
                    self.assertContains(response, "Your wishlist is empty.")
            self.assertContains(full, f'data-catalog-tab="{tab}"')
            self.assertContains(full, 'name="view" value="list"')
            self.assertNotContains(partial, 'id="profile-page"')
            self.assertNotContains(partial, 'data-catalog-tab')

    def test_directory_and_filter_messages(self):
        get_user_model().objects.create_user(username="@andrew")
        for q in ("andrew", " @andrew "):
            response = self.client.get(reverse("user_directory"), {"q": q})
            self.assertEqual({u.username for u in response.context["users"]}, {"andrew", "@andrew"})
        for tab in ("collection", "wishlist"):
            response = self.client.get(self.profile, {"tab": tab, "q": "missing", "view": "list"})
            self.assertContains(response, f"No matches in @andrew’s {tab}")
            self.assertContains(response, "Clear search")
            self.assertContains(response, "view=list")
        self.client.force_login(self.host)
        self.assertContains(self.client.get(self.profile, {"q": "missing"}), "No matches in your collection")
        self.assertContains(self.client.get(self.profile, {"tab": "wishlist"}), "Your wishlist is empty")

    @patch("collection.views.search_discogs")
    def test_pagination_round_trip_and_record_specific_login(self, search):
        search.return_value = ([{"id": 912, "title": "Worlds", "year": 2014}], {"page": 2, "pages": 3})
        query = "Earth, Wind & Fire + #é"
        response = self.client.get(reverse("search"), {"q": query, "page": 2, "sort": "popularity"})
        pages = [parse_qs(urlsplit(url).query) for url in links(response) if url.startswith("?")]
        self.assertEqual(pages, [{"q": [query], "sort": ["popularity"], "page": [n]} for n in ("1", "3")])
        self.assertContains(response, "2014")
        self.assertContains(response, f'?next={self.album}')

    @patch("collection.views.fetch_discogs_artist", return_value={"name": "Porter Robinson"})
    @patch("collection.views.fetch_discogs_artist_releases")
    def test_artist_non_main_page_empty_and_failure(self, releases, _):
        url = reverse("artist_detail", args=[123])
        releases.return_value = ([{"type": "release"}], {"page": 3, "pages": 5})
        response = self.client.get(url, {"page": 3})
        self.assertContains(response, "No main releases on this page.")
        self.assertIn("?page=2", links(response))
        self.assertIn("?page=4", links(response))
        releases.return_value = (None, {})
        self.assertContains(self.client.get(url), "Couldn’t load releases")
        releases.return_value = ([], {})
        self.assertContains(self.client.get(url), "No releases found")

    @patch("collection.views.get_spotify_album_id", return_value=(None, "lookup_disabled"))
    @patch("collection.views.fetch_discogs_master")
    def test_side_labels_and_nonrecursive_same_site_navigation(self, master, _):
        master.return_value = {
            "title": "Worlds", "artists": [{"id": 123, "name": "Porter Robinson"}],
            "tracklist": [{"position": p, "title": p} for p in ["A1", "A2", "B1"]],
        }
        response = self.client.get(self.album, {"from": self.profile + "?view=list"})
        self.assertContains(response, "Worlds · Porter Robinson — recordshelf")
        self.assertContains(response, "Side A", count=1)
        self.assertContains(response, "Side B", count=1)
        self.assertContains(response, "Back to @andrew")
        artist_url = next(link for link in links(response) if "/artist/" in link)
        self.assertEqual(parse_qs(urlsplit(artist_url).query)["from"], [self.album])
        master.return_value["tracklist"] = [{"position": "1", "title": "Intro"}]
        for origin in ("", "//other.example/", "/collection/add/"):
            response = self.client.get(self.album, {"from": origin})
            self.assertNotContains(response, "Side A")
            self.assertContains(response, "Browse records")

    def test_feed_only_groups_consecutive_same_day_rows(self):
        for collector in (self.host, self.host, self.visitor, self.host, self.host):
            Activity.objects.create(user=collector, record=self.record, activity_type="ADD")
        Activity.objects.filter(pk=Activity.objects.last().pk).update(created_at=timezone.now() - timedelta(days=1))
        response = self.client.get(reverse("feed"))
        self.assertContains(response, 'class="activity-group"', count=4)
        self.assertContains(response, 'class="spin-title', count=5)

    @patch("collection.views.fetch_discogs_master")
    @patch("collection.views.get_spotify_album_id", return_value=(None, "lookup_disabled"))
    @patch("collection.views.fetch_discogs_artist", return_value={"name": "Porter Robinson"})
    @patch("collection.views.fetch_discogs_artist_releases", return_value=([], {}))
    def test_detail_chain_preserves_one_validated_catalog_origin(self, releases, artist, spotify, master):
        master.return_value = {"title": "Worlds", "artists": [{"id": 123, "name": "Porter Robinson"}]}
        start = reverse("profile", args=["andrew"], query={
            "tab": "wishlist", "page": 2, "view": "list", "q": "Earth + Wind & Fire #é",
        })
        album = self.client.get(self.album, {"from": start})
        artist_link = next(link for link in links(album) if "/artist/" in link)
        self.assertEqual(parse_qs(urlsplit(artist_link).query), {"from": [self.album], "catalog": [start]})
        back = next(link for link in links(self.client.get(artist_link)) if link.startswith(self.album))
        self.assertEqual(parse_qs(urlsplit(back).query), {"from": [start]})
        restored = self.client.get(back)
        self.assertIn(start, links(restored))
        self.assertIn(artist_link, links(restored))
        artist_url = reverse("artist_detail", args=[123])
        for bad in ("//evil.example/", "/collection/add/", "/%2Fexample/", self.album, "https://example.com"):
            response = self.client.get(artist_url, {"from": self.album, "catalog": bad})
            self.assertIn(self.album, links(response))
            self.assertFalse(any(link.startswith(self.album + "?from=") for link in links(response)))

    def test_fragment_uses_only_displayed_memberships_and_keeps_inspector_flags(self):
        self.host.shelf.add(self.record)
        self.host.favorite_record = self.record
        self.host.save(update_fields=["favorite_record"])
        self.client.force_login(self.host)
        with self.assertNumQueries(5):
            fragment = self.client.get(self.profile, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertContains(fragment, 'data-shelved="true"')
        self.assertContains(fragment, 'data-spinning="true"')
        self.assertNotIn("shelf_items", fragment.context)
        self.client.force_login(self.visitor)
        CollectionItem.objects.create(user=self.visitor, record=self.record)
        extra = Record.objects.create(title="Elsewhere", artist=self.artist, discogs_id="913")
        self.visitor.wishlist.add(self.record, extra)
        page = self.client.get(self.profile, {"q": "missing"})
        self.assertContains(page, 'data-owned="true"')
        self.assertContains(page, 'data-wanted="true"')
        self.assertEqual(page.context["user_wishlist_discogs_ids"], {"912"})
        fragment = self.client.get(self.profile, {"q": "missing"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertFalse(fragment.context["user_wishlist_discogs_ids"])

    def test_feed_respects_action_order_and_five_minute_window(self):
        now = timezone.now().replace(hour=12)
        for minutes, action in [(0, "ADD"), (5, "ADD"), (6, "ADD"), (7, "SHELF"), (8, "ADD")]:
            entry = Activity.objects.create(user=self.host, record=self.record, activity_type=action)
            Activity.objects.filter(pk=entry.pk).update(created_at=now - timedelta(minutes=minutes))
        feed = self.client.get(reverse("feed"))
        self.assertContains(feed, 'class="activity-group"', count=4)
        self.assertContains(feed, "added 2 records to their collection", count=1)
        self.assertContains(feed, '<time class="sr-only"', count=5)
        self.assertEqual([a.pk for group in feed.context["groups"] for a in group],
                         list(Activity.objects.values_list("pk", flat=True)))

    @patch("collection.views.search_discogs")
    def test_ranking_help_and_viewer_status(self, search):
        self.client.force_login(self.host)
        for sort, pages in [("relevance", 3), ("popularity", 1), ("popularity", 2)]:
            search.return_value = ([{"id": 912, "title": "Worlds"}], {"page": 1, "pages": pages})
            response = self.client.get(reverse("search"), {"q": "Worlds", "sort": sort})
            self.assertContains(response, "In your collection")
            self.assertContains(response, "Most Collected ranks", count=int(sort == "popularity" and pages > 1))
