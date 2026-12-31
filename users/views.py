import hashlib
import mimetypes
from datetime import timedelta
from io import BytesIO
from urllib.parse import urlparse

import posthog
import requests
from collection.services import owned_discogs_ids
from config.analytics import posthog_distinct_id
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError
from django.conf import settings
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView
from django.views.decorators.vary import vary_on_headers
from django.contrib.auth.views import LoginView, PasswordResetView
from .forms import CustomUserCreationForm, DeleteAccountForm, ResendVerificationForm, SupportContactForm, User, VerifiedAuthenticationForm
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from .forms import ProfileEditForm
from django.contrib.auth import logout
from .models import Activity
from .onboarding import capture_onboarding_event, get_onboarding_checklist, onboarding_step_destination
from django.db.models import Count, Q
from django.core.paginator import Paginator
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth import update_session_auth_hash
from django.core.mail import EmailMessage
from django.utils import timezone
from django.core.cache import cache
from django.http import HttpResponse, HttpResponseBadRequest
from django.utils.encoding import force_bytes, force_str
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.http import require_GET, require_POST
from .tokens import account_deletion_token, email_verification_token

SHARE_IMAGE_TIMEOUT = 8
SHARE_IMAGE_CACHE_TIMEOUT = 60 * 60 * 24
SHARE_IMAGE_MAX_BYTES = 6 * 1024 * 1024
SHARE_IMAGE_ALLOWED_HOST_SUFFIXES = (
    "discogs.com",
    "scdn.co",
)


def safe_redirect(request, target_url, fallback, **fallback_kwargs):
    if target_url and url_has_allowed_host_and_scheme(
        target_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(target_url)
    return redirect(fallback, **fallback_kwargs)


SHARE_IMAGE_ALLOWED_CONTENT_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
}
RECORDSHELF_USERNAME = "recordshelf"


def establish_recordshelf_mutual_follow(user):
    if not user or not user.is_active or not user.email_verified:
        return False

    recordshelf_user = User.objects.filter(username__iexact=RECORDSHELF_USERNAME).first()
    if not recordshelf_user or recordshelf_user.pk == user.pk:
        return False

    user.following.add(recordshelf_user)
    recordshelf_user.following.add(user)
    return True


class VerifiedLoginView(LoginView):
    template_name = 'registration/login.html'
    authentication_form = VerifiedAuthenticationForm

    def form_valid(self, form):
        user = form.get_user()
        is_first_login = user.last_login is None
        self.redirect_to_getting_started = (
            is_first_login
            and user.onboarding_started_at
            and not user.onboarding_dismissed_at
            and not user.onboarding_completed_at
        )
        response = super().form_valid(form)
        if is_first_login and establish_recordshelf_mutual_follow(user):
            messages.info(
                self.request,
                "You're now following @recordshelf. To begin, check out the Getting Started page.",
            )
        return response

    def get_success_url(self):
        redirect_url = self.get_redirect_url()
        if redirect_url:
            return redirect_url
        if getattr(self, 'redirect_to_getting_started', False):
            return reverse('getting_started')
        return super().get_success_url()

class SignUpView(CreateView):
    form_class = CustomUserCreationForm
    template_name = 'registration/signup.html'

    def form_valid(self, form):
        user = form.save(commit=False)
        user.is_active = False
        user.email_verified = False
        user.email_verified_at = None
        user.onboarding_started_at = timezone.now()
        user.save()
        try:
            send_email_verification(self.request, user)
        except Exception:
            messages.error(self.request, "Your account was created, but the verification email could not be sent. Please try resending it.")
            return redirect('resend_verification')

        with posthog.new_context():
            posthog.identify_context(str(user.id))
            posthog.capture('user_signed_up')

        messages.success(self.request, "Account created. Check your email to verify your account before logging in.")
        return redirect('email_verification_sent')

User = get_user_model()


def home(request):
    return render(request, 'home.html')

class ResendPasswordResetView(PasswordResetView):
    template_name = 'registration/password_reset_form.html'
    email_template_name = 'registration/password_reset_email.txt'
    subject_template_name = 'registration/password_reset_subject.txt'
    success_url = reverse_lazy('password_reset_done')

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except (requests.RequestException, ValueError):
            messages.error(self.request, "Password reset email is not configured yet. Please try again later.")
            return self.form_invalid(form)

def throttle_key(prefix, *parts):
    raw_value = ":".join(str(part or "") for part in parts)
    digest = hashlib.sha256(raw_value.encode("utf-8")).hexdigest()
    return f"{prefix}:{digest}"

def user_from_uid(uidb64):
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        return User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        return None

def send_email_verification(request, user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = email_verification_token.make_token(user)
    verification_url = request.build_absolute_uri(
        reverse('verify_email_short', kwargs={'uidb64': uid, 'token': token})
    )
    body = "\n".join([
        f"Hi {user.username},",
        "",
        "Welcome to recordshelf. Please verify your email address before logging in:",
        verification_url,
        "",
        "If you did not create this account, you can ignore this email.",
    ])
    EmailMessage(
        subject="Verify your recordshelf email",
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user.email],
    ).send(fail_silently=False)

def send_account_deletion_email(request, user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = account_deletion_token.make_token(user)
    deletion_url = request.build_absolute_uri(
        reverse('confirm_delete_account_short', kwargs={'uidb64': uid, 'token': token})
    )
    body = "\n".join([
        f"Hi {user.username},",
        "",
        "A request was made to permanently delete your recordshelf account.",
        "Open the link below, then use the confirmation button to delete your account:",
        deletion_url,
        "",
        "This will permanently remove your profile, collection, shelf, wishlist, follows, and activity.",
        "If you did not request this, you can ignore this email and your account will remain active.",
    ])
    EmailMessage(
        subject="Confirm recordshelf account deletion",
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user.email],
    ).send(fail_silently=False)

def send_support_email_via_resend(subject, body, reply_to):
    return EmailMessage(
        subject=subject,
        body=body,
        from_email=settings.RESEND_FROM_EMAIL,
        to=[settings.SUPPORT_EMAIL],
        reply_to=[reply_to],
    ).send(fail_silently=False)

def delete_user_account(user):
    username = user.username
    profile_picture = user.profile_picture
    profile_picture_name = profile_picture.name if profile_picture else ''
    profile_picture_storage = profile_picture.storage if profile_picture else None

    user.delete()
    try:
        if profile_picture_name and profile_picture_storage.exists(profile_picture_name):
            profile_picture_storage.delete(profile_picture_name)
    except Exception:
        pass

    return username

def email_verification_sent(request):
    return render(request, 'registration/email_verification_sent.html')

def verify_email(request, uidb64, token):
    user = user_from_uid(uidb64)
    if user and user.email_verified and user.is_active:
        messages.success(request, "Email already verified. You can log in.")
    elif user and email_verification_token.check_token(user, token):
        user.mark_email_verified()
        messages.success(request, "Email verified. You can log in now.")
        return redirect(f"{reverse('login')}?next={reverse('getting_started')}")
    else:
        messages.error(request, "That verification link is invalid or expired. Please request a new one.")
    return redirect('login')

def resend_verification(request):
    form = ResendVerificationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email'].strip().lower()
        user = User.objects.filter(email__iexact=email).first()
        if user and not user.email_verified and cache.add(throttle_key("verify-resend", email), True, 60):
            try:
                send_email_verification(request, user)
            except Exception:
                messages.error(request, "The verification email could not be sent. Please try again later.")
                return redirect('resend_verification')

        messages.success(request, "If a pending account exists for that email, a verification link has been sent.")
        return redirect('login')

    return render(request, 'registration/resend_verification.html', {'form': form})

def confirm_delete_account(request, uidb64, token):
    user = user_from_uid(uidb64)
    if not user or not account_deletion_token.check_token(user, token):
        messages.error(request, "That account deletion link is invalid or expired.")
        return redirect('login')

    if request.method != 'POST':
        return render(request, 'registration/confirm_delete_account.html', {
            'delete_user': user,
            'uidb64': uidb64,
            'token': token,
        })

    username = delete_user_account(user)
    if request.user.is_authenticated and request.user.username == username:
        logout(request)
    messages.success(request, f"Account @{username} has been deleted.")
    return redirect('home')

def support_contact(request):
    initial = {}
    if request.user.is_authenticated:
        initial = {
            "name": request.user.get_username(),
            "email": request.user.email,
        }

    form = SupportContactForm(request.POST or None, initial=initial)

    if request.method == "POST" and form.is_valid():
        if not settings.SUPPORT_EMAIL:
            messages.error(request, "Support email is not configured yet. Please try again soon.")
        elif not settings.RESEND_API_KEY:
            messages.error(request, "Support email API is not configured yet. Please try again soon.")
        elif not cache.add(
            throttle_key("support-contact", request.META.get("REMOTE_ADDR"), form.cleaned_data["email"]),
            True,
            60,
        ):
            messages.error(request, "Please wait a minute before sending another support message.")
        else:
            topic_label = dict(SupportContactForm.TOPIC_CHOICES).get(form.cleaned_data["topic"], "Support")
            user_line = "Anonymous user"
            if request.user.is_authenticated:
                user_line = f"{request.user.username} (id: {request.user.id})"

            body = "\n".join([
                f"Topic: {topic_label}",
                f"Name: {form.cleaned_data['name']}",
                f"Email: {form.cleaned_data['email']}",
                f"Account: {user_line}",
                "",
                form.cleaned_data["message"],
            ])

            try:
                send_support_email_via_resend(
                    subject=f"[recordshelf support] {form.cleaned_data['subject']}",
                    body=body,
                    reply_to=form.cleaned_data["email"],
                )
            except (requests.RequestException, ValueError):
                messages.error(request, "Your message could not be sent. Please try again later.")
            else:
                with posthog.new_context():
                    posthog.identify_context(posthog_distinct_id(request))
                    posthog.capture('support_message_sent', properties={
                        'topic': form.cleaned_data.get('topic', ''),
                    })
                messages.success(request, "Thanks, your message was sent.")
                return redirect("support")

    return render(request, "support.html", {
        "form": form,
        "support_email": settings.SUPPORT_EMAIL,
    })

def remove_password_autofocus(form):
    for field in form.fields.values():
        field.widget.attrs.pop('autofocus', None)

def is_allowed_share_image_url(raw_url):
    parsed = urlparse(raw_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False

    hostname = parsed.hostname.lower()
    return any(
        hostname == allowed or hostname.endswith(f".{allowed}")
        for allowed in SHARE_IMAGE_ALLOWED_HOST_SUFFIXES
    )

def fetch_share_image_content(raw_url):
    if not raw_url or not is_allowed_share_image_url(raw_url):
        return None

    cache_key = f"share-image:{hashlib.sha256(raw_url.encode('utf-8')).hexdigest()}"
    cached_image = cache.get(cache_key)
    if cached_image is not None:
        return cached_image

    try:
        response = requests.get(
            raw_url,
            headers={"User-Agent": "recordshelf/1.0"},
            timeout=SHARE_IMAGE_TIMEOUT,
        )
    except requests.RequestException:
        return None

    content_type = response.headers.get("Content-Type", "").split(";")[0].lower()
    if (
        response.status_code != 200
        or not is_allowed_share_image_url(response.url)
        or content_type not in SHARE_IMAGE_ALLOWED_CONTENT_TYPES
        or len(response.content) > SHARE_IMAGE_MAX_BYTES
    ):
        return None

    cache.set(cache_key, (content_type, response.content), SHARE_IMAGE_CACHE_TIMEOUT)
    return content_type, response.content

@require_GET
def share_image_proxy(request):
    fetched_image = fetch_share_image_content(request.GET.get("url", "").strip())
    if not fetched_image:
        return HttpResponseBadRequest("Image could not be used.")

    content_type, content = fetched_image
    return HttpResponse(content, content_type=content_type)

def load_share_font(size, face="kreon-latin-wght-normal", weight=700):
    """Use the same local type as the preview, including Kreon's variable weight."""
    try:
        font = ImageFont.truetype(str(settings.BASE_DIR / "static" / "fonts" / f"{face}.woff2"), size)
        if face.startswith("kreon"):
            font.set_variation_by_axes([weight])
        return font
    except OSError:  # FreeType builds without WOFF2 support
        return ImageFont.load_default(size=size)


def text_width(draw, text, font):
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0]

def fit_text(draw, text, font, max_width):
    text = str(text or "")
    if text_width(draw, text, font) <= max_width:
        return text

    ellipsis = "..."
    while text and text_width(draw, f"{text}{ellipsis}", font) > max_width:
        text = text[:-1]
    return f"{text}{ellipsis}" if text else ellipsis

def wrap_text(draw, text, font, max_width, max_lines=2):
    words = str(text or "").split()
    lines = []
    current = ""
    for word in words:
        test = f"{current} {word}".strip()
        if text_width(draw, test, font) <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
        if len(lines) == max_lines:
            break

    if current and len(lines) < max_lines:
        lines.append(current)

    if len(lines) == max_lines and words:
        used_words = " ".join(lines).split()
        if len(used_words) < len(words):
            lines[-1] = fit_text(draw, lines[-1], font, max_width)

    return lines

def circular_image(image, size):
    fitted = ImageOps.fit(image.convert("RGB"), (size, size), method=Image.Resampling.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    output = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    output.paste(fitted, (0, 0), mask)
    return output

def image_from_url(raw_url):
    fetched_image = fetch_share_image_content(raw_url)
    if not fetched_image:
        return None

    try:
        return Image.open(BytesIO(fetched_image[1])).convert("RGB")
    except (OSError, UnidentifiedImageError):
        return None

def image_from_profile(profile_user):
    if not profile_user.profile_picture:
        return None

    try:
        with profile_user.profile_picture.open("rb") as image_file:
            return Image.open(image_file).convert("RGB")
    except (OSError, ValueError, UnidentifiedImageError):
        return None

def draw_centered_box_text(draw, box, text, font, fill):
    left, top, right, bottom = box
    text_box = draw.textbbox((0, 0), text, font=font)
    text_width = text_box[2] - text_box[0]
    text_height = text_box[3] - text_box[1]
    draw.text(
        (
            left + (right - left - text_width) / 2 - text_box[0],
            top + (bottom - top - text_height) / 2 - text_box[1],
        ),
        text,
        font=font,
        fill=fill,
    )

@require_GET
def profile_picture_proxy(request, username):
    profile_user = get_object_or_404(User, username=username)
    if not profile_user.profile_picture:
        return HttpResponseBadRequest("No profile picture.")

    try:
        with profile_user.profile_picture.open("rb") as picture_file:
            content = picture_file.read()
    except (OSError, ValueError):
        return HttpResponseBadRequest("Profile picture could not be used.")

    content_type = mimetypes.guess_type(profile_user.profile_picture.name)[0] or "image/webp"
    if content_type not in SHARE_IMAGE_ALLOWED_CONTENT_TYPES:
        content_type = "image/webp"

    return HttpResponse(content, content_type=content_type)

def png_response(image):
    output = BytesIO()
    image.convert("RGB").save(output, format="PNG", optimize=True)
    return HttpResponse(output.getvalue(), content_type="image/png")


def make_logo_embed_image():
    size = 1200
    image = Image.new("RGBA", (size, size), "#09090b")
    draw = ImageDraw.Draw(image)

    viewbox_size = 860
    scale = viewbox_size / 24
    x = (size - viewbox_size) / 2
    y = (size - viewbox_size) / 2
    emerald_500 = (16, 185, 129, 255)
    background = (9, 9, 11, 255)

    def point(value):
        return x + value * scale

    def ypoint(value):
        return y + value * scale

    draw.ellipse((point(2), ypoint(2), point(22), ypoint(22)), fill=emerald_500)
    draw.ellipse((point(7), ypoint(7), point(17), ypoint(17)), fill=background)
    draw.ellipse((point(9), ypoint(9), point(15), ypoint(15)), fill=emerald_500)

    return image


@require_GET
def site_share_image(request):
    return png_response(make_logo_embed_image())


@require_GET
def profile_embed_image(request, username):
    get_object_or_404(User, username=username)
    return png_response(make_logo_embed_image())


@require_GET
def profile_share_image(request, username):
    profile_user = get_object_or_404(User, username=username)
    full_collection = profile_user.collection.select_related('record', 'record__artist')
    total_records = full_collection.count()

    profile_shelf_record_ids = list(profile_user.shelf.values_list('id', flat=True))
    shelf_items = list(
        profile_user.collection.filter(record_id__in=profile_shelf_record_ids).select_related('record', 'record__artist')
    )
    order_list = profile_user.shelf_order or []
    shelf_items.sort(key=lambda x: order_list.index(x.record.id) if x.record.id in order_list else 999)
    shelf_items = shelf_items[:6]

    favorite_item = None
    if profile_user.favorite_record:
        favorite_item = profile_user.collection.select_related('record', 'record__artist').filter(record=profile_user.favorite_record).first()

    # Match the 920px print card at 2x. The social logo has its own renderer.
    paper, mint, carbon, quiet = "#f3ead6", "#4ce49a", "#151512", "#bdb9ac"
    handle = load_share_font(96, "anton-400")
    small = load_share_font(28)
    body = load_share_font(32, weight=400)
    title = load_share_font(32)
    left, right = 96, 1744
    grid_y = 526 + (268 if favorite_item else 0)
    rows = (len(shelf_items) + 2) // 3
    footer_y = grid_y + (rows * 674 if rows else 360) + 40
    image = Image.new("RGBA", (1840, footer_y + 168), carbon)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1840, 9), fill=mint)

    def jacket(record, x, y, size):
        art = image_from_url(record.cover_art_url) if record.cover_art_url else None
        if art:
            image.paste(ImageOps.fit(art, (size, size), method=Image.Resampling.LANCZOS), (x, y))
        else:
            draw.rectangle((x, y, x + size, y + size), fill=paper)
            draw.ellipse((x + size // 3, y + size // 3, x + size * 2 // 3, y + size * 2 // 3), fill="#23241f")

    avatar = image_from_profile(profile_user)
    if avatar:
        image.alpha_composite(circular_image(avatar, 128), (left, 106))
    else:
        box = (left, 106, left + 128, 234)
        draw.ellipse(box, fill="#34352e")
        draw_centered_box_text(draw, box, profile_user.username[:1].upper(), load_share_font(52), mint)
    draw.text((264, 100), "RECORDSHELF", font=small, fill=mint)
    draw.text((264, 145), fit_text(draw, f"@{profile_user.username}", handle, 1170), font=handle, fill=paper)
    for i, line in enumerate(wrap_text(draw, profile_user.tagline or "", body, 1170, max_lines=2)):
        draw.text((264, 264 + 40 * i), fit_text(draw, line, body, 1170), font=body, fill=quiet)
    draw.text((right, 106), str(total_records), anchor="rt", font=load_share_font(96), fill=paper)
    draw.text((right, 218), "RECORD" if total_records == 1 else "RECORDS", anchor="rt", font=small, fill=quiet)
    draw.line((left, 362, right, 362), fill="#45453e", width=2)
    if favorite_item:
        record = favorite_item.record
        draw.rectangle((left, 418, right, 614), fill="#20201c", outline="#224d37", width=2)
        draw.ellipse((128, 506, 148, 526), fill=mint)
        jacket(record, 180, 452, 128)
        draw.text((340, 440), "Currently spinning", font=title, fill=mint)
        spin_title = load_share_font(40)
        draw.text((340, 493), fit_text(draw, record.title, spin_title, 1360), font=spin_title, fill=paper)
        draw.text((340, 544), fit_text(draw, record.artist.name, body, 1360), font=body, fill=quiet)

    edge = grid_y - 32
    draw.rounded_rectangle((left, edge - 80, left + 366, edge), radius=18, fill=mint,
                           corners=(True, True, False, False))
    draw.text((left + 38, edge - 78), "ON THE SHELF", font=load_share_font(52, "caveat-700"), fill=carbon)
    draw.text((right, edge - 48), "RECORD-SHELF.COM", anchor="rt", font=load_share_font(20), fill=quiet)
    draw.rectangle((left, edge - 10, right, edge), fill="#373730")
    draw.line((left, edge - 10, right, edge - 10), fill="#8e8c80", width=2)
    for index, item in enumerate(shelf_items):
        row, col = divmod(index, 3)
        count = min(3, len(shelf_items) - row * 3)
        x = left + (3 - count) * 281 + col * 562
        y = grid_y + row * 674
        jacket(item.record, x, y, 522)
        draw.text((x, y + 546), fit_text(draw, item.record.title, title, 522), font=title, fill=paper)
        draw.text((x, y + 594), fit_text(draw, item.record.artist.name, body, 522), font=body, fill=quiet)
    if not shelf_items:
        draw_centered_box_text(draw, (left, grid_y, right, footer_y), "Shelf waiting for its first spin.", small, quiet)
    draw.line((left, footer_y, right, footer_y), fill="#45453e", width=2)
    draw.text((left, footer_y + 40), "RECORDSHELF", font=load_share_font(20), fill=quiet)
    return png_response(image)

@vary_on_headers("X-Requested-With")
def user_profile(request, username):
    viewer = request.user
    owner = viewer.is_authenticated and viewer.username == username
    profile_user = viewer if owner else get_object_or_404(User, username=username)
    partial = request.headers.get('x-requested-with') == 'XMLHttpRequest'
    wishes = request.GET.get('tab') == 'wishlist'
    search_query = request.GET.get('q', '').strip()

    if wishes:
        records = profile_user.wishlist.select_related('artist').order_by('pk')
        if search_query:
            records = records.filter(Q(title__icontains=search_query) | Q(artist__name__icontains=search_query))
    else:
        records = profile_user.collection.select_related('record__artist').order_by('-date_added', '-pk')
        if search_query:
            records = records.filter(
                Q(record__title__icontains=search_query) | Q(record__artist__name__icontains=search_query)
            )
    paginator = Paginator(records, 16)
    page_obj = paginator.get_page(request.GET.get('page'))
    if 'page' in request.GET and request.GET['page'] != str(page_obj.number):
        params = request.GET.copy()
        params['page'] = page_obj.number
        return redirect(f'{request.path}?{params.urlencode()}')

    context = {
        'profile_user': profile_user,
        'current_tab': 'wishlist' if wishes else 'collection',
        'list_view': request.GET.get('view') == 'list',
        'wishlist_fragment': partial and wishes,
        'search_query': search_query,
        'page_obj': page_obj,
    }
    # Only an owner's collection inspector needs the shelf and spin flags on a fragment.
    shelf_ids = set()
    if not partial or (owner and not wishes):
        shelf_ids = set(profile_user.shelf.values_list('pk', flat=True))
    if owner:
        context.update(owner_shelf_record_ids=shelf_ids, favorite_record_id=profile_user.favorite_record_id)

    shelf_items = []
    if not partial:
        featured = profile_user.collection.filter(
            record_id__in=shelf_ids | {profile_user.favorite_record_id}
        ).select_related('record__artist')
        by_record = {item.record_id: item for item in featured}
        shelf_items = [item for pk, item in by_record.items() if pk in shelf_ids]
        order = profile_user.shelf_order or []
        shelf_items.sort(key=lambda item: order.index(item.record_id) if item.record_id in order else len(order))
        context.update(
            shelf_items=shelf_items,
            favorite_item=by_record.get(profile_user.favorite_record_id),
            total_records=profile_user.collection.count() if wishes or search_query else paginator.count,
            is_following_profile=viewer.is_authenticated and not owner and viewer.following.filter(pk=profile_user.pk).exists(),
        )

    # Membership belongs to the viewer, and is needed only for visible actions.
    if owner and wishes:
        ids = [record.discogs_id for record in page_obj if record.discogs_id]
        context['user_collection_discogs_ids'] = owned_discogs_ids(viewer, ids)
    elif viewer.is_authenticated and not owner:
        ids = {item.record.discogs_id for item in shelf_items if item.record.discogs_id}
        if not wishes:
            ids.update(item.record.discogs_id for item in page_obj if item.record.discogs_id)
        context['user_collection_discogs_ids'] = owned_discogs_ids(viewer, ids)
        context['user_wishlist_discogs_ids'] = set(viewer.wishlist.filter(
            discogs_id__in=ids
        ).values_list('discogs_id', flat=True))

    return render(request, 'partials/profile_collection.html' if partial else 'profile.html', context)

@login_required
def edit_profile(request):
    profile_form = ProfileEditForm(instance=request.user)
    password_form = PasswordChangeForm(request.user)
    delete_account_form = DeleteAccountForm(user=request.user)
    remove_password_autofocus(password_form)

    if request.method == 'POST':
        # Check which form was submitted based on the button's name attribute
        if 'update_profile' in request.POST:
            profile_form = ProfileEditForm(request.POST, request.FILES, instance=request.user)
            
            if profile_form.is_valid():
                user = profile_form.save(commit=False)
                # If the username changed, update the timestamp
                if 'username' in profile_form.changed_data:
                    user.last_username_change = timezone.now()
                if profile_form.cleaned_data.get('reset_profile_picture'):
                    user.profile_picture.delete(save=False)
                    user.profile_picture = None
                user.save()
                profile_form.delete_replaced_profile_picture()
                messages.success(request, "Profile updated successfully!")
                return redirect('edit_profile')
                
        elif 'update_password' in request.POST:
            password_form = PasswordChangeForm(request.user, request.POST)
            remove_password_autofocus(password_form)
            
            if password_form.is_valid():
                user = password_form.save()
                # Crucial: This prevents the user from being logged out after changing their password!
                update_session_auth_hash(request, user)
                messages.success(request, "Password updated securely!")
                return redirect('edit_profile')

        elif 'delete_account' in request.POST:
            delete_account_form = DeleteAccountForm(request.POST, user=request.user)

            if delete_account_form.is_valid():
                deletion_email_cache_key = f"delete-account-email:{request.user.pk}"
                if not cache.add(deletion_email_cache_key, True, 300):
                    messages.error(request, "Please wait a few minutes before requesting another deletion email.")
                    return redirect('edit_profile')

                try:
                    send_account_deletion_email(request, request.user)
                except Exception:
                    cache.delete(deletion_email_cache_key)
                    messages.error(request, "Your account deletion email could not be sent. Please try again later.")
                else:
                    with posthog.new_context():
                        posthog.identify_context(str(request.user.id))
                        posthog.capture('account_deletion_requested')
                    messages.success(request, "Check your email to confirm account deletion.")
                    return redirect('edit_profile')
        
    return render(request, 'edit_profile.html', {
        'profile_form': profile_form,
        'password_form': password_form,
        'delete_account_form': delete_account_form,
    })


@login_required
def getting_started(request):
    onboarding_checklist = get_onboarding_checklist(request.user)
    if not onboarding_checklist:
        return redirect('profile', username=request.user.username)
    return render(request, 'getting_started.html', {
        'onboarding_checklist': onboarding_checklist,
    })


@login_required
@require_GET
def onboarding_step(request, step_key):
    destination = onboarding_step_destination(request.user, step_key)
    if not destination:
        return redirect('home')

    capture_onboarding_event(request.user, 'onboarding_step_clicked', step=step_key)
    return redirect(destination)


@login_required
@require_POST
def toggle_follow(request, username):
    """Allows a user to follow or unfollow another user."""
    user_to_toggle = get_object_or_404(User, username=username)
    
    # Prevent users from following themselves
    if request.user == user_to_toggle:
        messages.warning(request, "You cannot follow yourself.")
        return safe_redirect(
            request,
            request.POST.get('next') or request.GET.get('next'),
            'profile',
            username=username,
        )

    if request.user.following.filter(pk=user_to_toggle.pk).exists():
        request.user.following.remove(user_to_toggle)
        messages.info(request, f"You unfollowed @{user_to_toggle.username}.")
    else:
        request.user.following.add(user_to_toggle)
        with posthog.new_context():
            posthog.identify_context(str(request.user.id))
            posthog.capture('user_followed')
        messages.success(request, f"You are now following @{user_to_toggle.username}!")

    return safe_redirect(
        request,
        request.POST.get('next') or request.GET.get('next'),
        'profile',
        username=username,
    )

def group_activities(activities):
    """Group adjacent actions only, bounded by the newest timestamp in each group."""
    groups = []
    for activity in activities:
        first = groups[-1][0] if groups else None
        if (not first or first.user_id != activity.user_id or first.activity_type != activity.activity_type
                or first.created_at - activity.created_at > timedelta(minutes=5)
                or timezone.localdate(first.created_at) != timezone.localdate(activity.created_at)):
            groups.append([])
        groups[-1].append(activity)
    return groups


def social_feed(request):
    """Displays a chronological feed. Personalized for users, global for guests."""
    activities = Activity.objects.select_related('user', 'record__artist')
    if request.user.is_authenticated:
        following = request.user.following.values('pk')
        activities = activities.filter(Q(user=request.user) | Q(user_id__in=following))
        feed_title = "Activity Feed"
        feed_subtitle = "Latest updates from you and the people you follow."
    else:
        feed_title = "Global Activity"
        feed_subtitle = "See recent activity from collectors."

    activities = activities[:50]
    return render(request, 'feed.html', {
        'activities': activities,
        'groups': group_activities(activities),
        'feed_title': feed_title,
        'feed_subtitle': feed_subtitle,
    })



def user_directory(request):
    """Displays a searchable directory of users, ranked by followers."""
    query = request.GET.get('q', '').strip()
    
    # Base query: Annotate every user with their follower count
    users = User.objects.annotate(
        follower_count=Count('followers', distinct=True)
    ).select_related('favorite_record', 'favorite_record__artist')
    
    # Exclude the current logged-in user FIRST (before any slicing)
    if request.user.is_authenticated:
        users = users.exclude(id=request.user.id)
        
    # Apply search filter if there is a query
    if query:
        handle = query.removeprefix('@') or query
        users = users.filter(Q(username__icontains=handle) | Q(username__iexact=query))
        # Keep a literal leading @ discoverable even when there are more than 50 hits.
        users = users.annotate(exact_handle=Q(username__iexact=query))
        
    # 4. Finally, order the results and apply the slice at the very end!
    ranking = ['-follower_count', 'username']
    if query:
        ranking.insert(0, '-exact_handle')
    users = users.order_by(*ranking)[:50]
    request_user_following_ids = []
    if request.user.is_authenticated:
        request_user_following_ids = list(request.user.following.values_list('id', flat=True))
        
    return render(request, 'user_directory.html', {
        'users': users,
        'query': query,
        'request_user_following_ids': request_user_following_ids,
    })

def followers_list(request, username):
    """Displays the list of users following a specific profile."""
    profile_user = get_object_or_404(User, username=username)
    
    # Grab the followers and annotate them with their own follower counts
    users = User.objects.filter(
        id__in=profile_user.followers.values_list('id', flat=True)
    ).annotate(
        follower_count=Count('followers', distinct=True)
    ).select_related('favorite_record', 'favorite_record__artist')
    request_user_following_ids = []
    if request.user.is_authenticated:
        request_user_following_ids = list(request.user.following.values_list('id', flat=True))
    
    return render(request, 'user_list.html', {
        'profile_user': profile_user,
        'users': users,
        'list_type': 'Followers',
        'request_user_following_ids': request_user_following_ids,
    })

def following_list(request, username):
    """Displays the list of users a specific profile is following."""
    profile_user = get_object_or_404(User, username=username)
    
    # Grab the users they are following
    users = User.objects.filter(
        id__in=profile_user.following.values_list('id', flat=True)
    ).annotate(
        follower_count=Count('followers', distinct=True)
    ).select_related('favorite_record', 'favorite_record__artist')
    request_user_following_ids = []
    if request.user.is_authenticated:
        request_user_following_ids = list(request.user.following.values_list('id', flat=True))
    
    return render(request, 'user_list.html', {
        'profile_user': profile_user,
        'users': users,
        'list_type': 'Following',
        'request_user_following_ids': request_user_following_ids,
    })
