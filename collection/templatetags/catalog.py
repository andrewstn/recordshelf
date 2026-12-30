from urllib.parse import unquote, urlsplit

from django import template
from django.http import QueryDict
from django.urls import Resolver404, resolve, reverse
from django.utils.http import url_has_allowed_host_and_scheme

register = template.Library()


@register.simple_tag(takes_context=True)
def detail_url(context, route, pk):
    """Remember only the immediate catalog page, even across album ↔ artist links."""
    request = context['request']
    params = request.GET.copy()
    params.pop('from', None)
    origin = request.path
    if params:
        origin += '?' + params.urlencode()
    return reverse(route, args=[pk], query={'from': origin})


@register.simple_tag(takes_context=True)
def back_link(context):
    origin = context['request'].GET.get('from', '')
    fallback = (reverse('search'), 'Browse records')
    if not origin.startswith('/') or not url_has_allowed_host_and_scheme(origin, allowed_hosts=set()):
        return fallback
    parts = urlsplit(origin)
    try:
        match = resolve(unquote(parts.path))
    except Resolver404:
        return fallback
    labels = {
        'home': 'Back home', 'search': 'Back to search', 'feed': 'Back to activity',
        'user_directory': 'Back to community', 'artist_detail': 'Back to artist',
        'album_detail': 'Back to album', 'edit_item': 'Back to editing',
        'followers_list': 'Back to followers', 'following_list': 'Back to following',
        'profile': f"Back to @{match.kwargs.get('username')}",
    }
    if match.url_name not in labels:
        return fallback
    params = QueryDict(parts.query, mutable=True)
    params.pop('from', None)
    return parts.path + ('?' + params.urlencode() if params else ''), labels[match.url_name]
