# RecordShelf

RecordShelf lets vinyl collectors catalog their records, put six favorites on a public shelf, and see what other collectors are spinning.

When a friend asks what I collect, I pull a few records off the shelf. I built RecordShelf so I could do the same thing online.

**[Browse my shelf](https://record-shelf.com/accounts/andrew/)** | [Explore the activity feed](https://record-shelf.com/accounts/feed/) | [Visit RecordShelf](https://record-shelf.com/)

You can browse without an account. Select a cover to see the pressing and rating, or open **Wishlist** to see what I’m looking for.

![Andrew’s signed-in profile with six records on display, Nurture currently spinning, and the first row of a 48-record collection](docs/profile.png)

## Building a shelf

- **Catalog a copy.** Search Discogs, add an album, and save pressing notes and a rating. Keep a wishlist of records you’re still hunting for.
- **Pick six.** Arrange the covers by dragging them or using the keyboard. Share your profile or export the shelf as a PNG.
- **Explore an album.** Open a record to see its tracklist, collector ratings, and a Spotify preview when available.
- **Follow collectors.** See what friends add to their collections and wishlists. Set *Currently spinning* to share what’s on your turntable.

## Screenshots

<details>
<summary>Inspect a pressing and open the album page</summary>

My copy of *Worlds* is the 10th Anniversary pressing. I can edit those details from the sleeve, then open the album page to see the tracklist and listen to a preview.

![Worlds by Porter Robinson with the vinyl partly out of the sleeve, a 5/5 rating, and controls for managing my copy](docs/modal.png)

![Worlds album page showing the artwork, release year, collector rating, Spotify preview, and start of Side A](docs/album.png)

</details>

<details>
<summary>See what other collectors are playing and saving</summary>

The signed-in feed brings together updates from me and the collectors I follow. Here I’m playing *Nurture*, another collector has added four records, and a third has saved an album to their wishlist.

![RecordShelf activity feed showing a current spin, four collection additions grouped together, and a wishlist update from three example accounts](docs/feed.png)

</details>

<details>
<summary>Compare the mobile profile and the share card</summary>

The mobile profile keeps the collection searchable. The share card pairs my six picks with the record I’m playing.

<p align="center">
  <img src="docs/mobile.png" width="28%" alt="Mobile profile with six covers in two rows above the searchable collection">
  <img src="docs/share.png" width="62%" alt="Share Shelf card with album titles, artists, and the currently spinning record">
</p>

</details>

<details>
<summary>View the homepage</summary>

![RecordShelf homepage with Blonde, The Dark Side of the Moon, and Rumours on display](docs/landing.png)

</details>

## Tech stack

- **Application** — Python, Django 6, PostgreSQL
- **Interface** — Django templates, Tailwind CSS 4, JavaScript, SortableJS
- **Media and metadata** — Pillow, Discogs API, Spotify embeds for matched albums

[Run locally, test, or deploy RecordShelf](docs/setup.md)
