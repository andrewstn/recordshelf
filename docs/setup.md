# RecordShelf setup and deployment

[Project overview](../README.md) · [Settings](../config/settings.py) · [CI/CD workflow](../.github/workflows/ci-cd.yml)

## Run locally

Use Python 3.13 and Node.js 22 with npm to match CI. The commands below use a macOS or Linux shell. SQLite, local uploads, and console email are enough to start the app.

```bash
git clone https://github.com/andrewstn/recordshelf.git
cd recordshelf
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
npm ci
npm run build:css
```

On a fresh checkout, copy the [local example](../.env.example) to `.env`. If you already have a local file, compare the settings before replacing anything. Check that `DATABASE_URL` points to your development database.

```bash
cp .env.example .env
python manage.py migrate
python manage.py runserver
```

Open [127.0.0.1:8000](http://127.0.0.1:8000). Sign up and open the verification link printed in the server terminal. For live catalog search, set `DISCOGS_API_TOKEN` in `.env` and restart the server. Spotify credentials are optional.

- **Local PostgreSQL** — Create a database and set `DATABASE_URL=postgres://USER:PASSWORD@localhost:5432/record_shelf`. Adjust SSL for your server and run migrations again.
- **Sample records** — On a disposable local database only, create a user through signup or `python manage.py createsuperuser`, then run `python manage.py seed`. The [seed command](../collection/management/commands/seed.py) uses placeholder Discogs IDs and adds four records to the first user’s collection and shelf. Keep it away from real collections.
- **CSS changes** — Rerun `npm run build:css` after editing [the Tailwind entry point](../assets/css/tailwind.css) or adding utility classes to templates.

## Check changes

Run these checks from the repository root with the Python environment active.

```bash
npm run build:css
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py collectstatic --noinput
python manage.py test
```

If you changed a model, generate and review its migration with `python manage.py makemigrations`, then apply it locally with `python manage.py migrate`.

The [catalog browser checks](../collection/browser_checks.cjs) run separately from the default test suite. Install Google Chrome, then run the following from the project root.

```bash
npm install --no-save --package-lock=false playwright-core
python manage.py test collection.browser_checks
```

## Production architecture

Cloudflare manages DNS for [record-shelf.com](https://record-shelf.com/). Railway runs Django through Gunicorn. Django renders the pages and stores profiles, collection entries, wishlists, shelf order, and social activity in PostgreSQL.

| Component | Responsibility |
| --- | --- |
| Tailwind and WhiteNoise | The Tailwind CLI builds the stylesheet. Django collects static files and WhiteNoise serves compressed, versioned assets in production. |
| Cloudflare R2 | Django stores user uploads through the S3 backend in django-storages and boto3. Development uses the local `media/` directory. |
| Discogs and Spotify | Discogs supplies album metadata. Spotify IDs enable embedded players for matched albums. |
| Resend | The [email backend](../users/email_backend.py) sends account verification and password reset messages. |
| PostHog and Sentry | Optional product analytics and error reporting. |

## CI/CD

[GitHub Actions](../.github/workflows/ci-cd.yml) runs on pull requests targeting `main`, pushes to `main`, and manual dispatches. CI installs Python and Node dependencies, builds CSS, runs the Django checks, verifies static collection, and tests against SQLite.

Only a successful **push to main** triggers the Railway job. This includes documentation-only pushes. The job runs `railway up --ci` from a fresh checkout. Configure these GitHub Actions secrets separately from the app’s runtime variables.

| Secret | Purpose |
| --- | --- |
| `RAILWAY_TOKEN` | A project token scoped to the deployment environment. Without it the deploy step logs a skip and exits successfully. |
| `RAILWAY_SERVICE` | Optional service name passed to the CLI when the project has multiple services. |

## Deploy on Railway

1. Configure the production environment below. Use a private `SECRET_KEY`, set `DEBUG=False`, and connect the production database and R2 bucket. Keep secrets in the service configuration.
2. Ensure the service builds or receives the current stylesheet. CI’s build output stays in the CI job. For a source build, install the Python requirements and Node dependencies, run `npm run build:css`, then run `python manage.py collectstatic --noinput` with production settings.
3. Run `python manage.py check --deploy` with production settings and review the output. Run `python manage.py migrate --noinput` once per release before serving the new version.
4. Start the web process with `gunicorn config.wsgi:application`. Check the Railway deployment logs and open a public profile to verify the stylesheet, cover art, and uploaded avatar.

## Environment reference

The [settings module](../config/settings.py) loads `.env` for local work. Keep it out of version control. Use the literal values `True` and `False`. Omit unused settings to keep their defaults. A blank value can override a default or break integer parsing.

### Application, database, and cache

| Variable | Use |
| --- | --- |
| `DEBUG`, `SECRET_KEY` | The local example enables the development key. Production requires a separate secret with debug off. |
| `ALLOWED_HOSTS` | Comma-separated hostnames, e.g. `record-shelf.com,www.record-shelf.com`. |
| `CSRF_TRUSTED_ORIGINS` | Include the scheme, e.g. `https://record-shelf.com,https://www.record-shelf.com`. |
| `DATABASE_URL`, `DATABASE_SSL_REQUIRE` | Database connection URL and SSL requirement. Use SSL in production. |
| `DJANGO_CACHE_BACKEND`, `DJANGO_CACHE_LOCATION` | Defaults to Django’s process-local memory cache with location `recordshelf-cache`. |
| `SECURE_HSTS_SECONDS`, `SECURE_HSTS_INCLUDE_SUBDOMAINS`, `SECURE_HSTS_PRELOAD` | HSTS duration in seconds and optional flags. Defaults are `0`, `False`, and `False`. |
| `SECURE_REFERRER_POLICY` | Defaults to `same-origin`. |

### Storage and external services

- **R2** — Set `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET_NAME`, `R2_ENDPOINT_URL`, and `R2_PUBLIC_DOMAIN` in production. The public domain is a bare hostname. Django supplies the HTTPS scheme. In development, `MEDIA_URL` defaults to `/media/`.
- **Discogs** — Set `DISCOGS_API_TOKEN` to search and retrieve metadata.
- **Spotify** — Set `SPOTIFY_CLIENT_ID` and `SPOTIFY_CLIENT_SECRET` for API matching. `SPOTIFY_LIVE_LOOKUP_ON_ALBUM_DETAIL` defaults to `False` so public album pages use cached or manually assigned IDs.
- **Email** — `EMAIL_BACKEND` defaults to `users.email_backend.ResendEmailBackend`. Configure `RESEND_API_KEY`, `RESEND_FROM_EMAIL`, and `DEFAULT_FROM_EMAIL`. Optional settings include `RESEND_API_URL`, `SUPPORT_EMAIL`, `HELLO_EMAIL`, and `EMAIL_TIMEOUT` (10 seconds by default).
- **SMTP alternative** — Set `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend` and configure `EMAIL_HOST`, `EMAIL_PORT` (default 587), `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, and `EMAIL_HOST_PASSWORD`.
- **Analytics and errors** — Configure `POSTHOG_PROJECT_TOKEN` and optionally `POSTHOG_HOST` (default `https://us.i.posthog.com`). Set `POSTHOG_DISABLED=True` to disable analytics. Set `SENTRY_DSN` to enable Sentry.
