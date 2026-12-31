from urllib.parse import unquote, urlsplit

from django import template
from django.core.exceptions import TooManyFieldsSent
from django.http import QueryDict
from django.urls import Resolver404, resolve, reverse
from django.utils.http import url_has_allowed_host_and_scheme

register = template.Library()

BACK_LABELS = {
    'home': 'Back home', 'search': 'Back to search', 'feed': 'Back to activity',
    'user_directory': 'Back to community', 'artist_detail': 'Back to artist',
    'album_detail': 'Back to album', 'edit_item': 'Back to editing',
    'followers_list': 'Back to followers', 'following_list': 'Back to following',
    'profile': 'Back to @{username}',
}
DETAILS = {'artist_detail', 'album_detail'}


def clean_query(params):
    params = params.copy()
    params.pop('from', None)
    params.pop('catalog', None)
    return params


def origin(value):
    """Accept only named, local browsing routes. Never forward a nested history."""
    if not value.startswith('/') or not url_has_allowed_host_and_scheme(value, allowed_hosts=set()):
        return None
    try:
        parts = urlsplit(value)
        path = unquote(parts.path)
        if parts.fragment or path.startswith('//') or '\\' in path:
            return None
        match = resolve(path)
        if match.url_name not in BACK_LABELS:
            return None
        params = clean_query(QueryDict(parts.query))
    except (Resolver404, ValueError, TooManyFieldsSent):
        return None
    return match, params


def catalog_origin(request, parent):
    if not parent:
        return None
    if parent[0].url_name in DETAILS:
        parent = origin(request.GET.get('catalog', ''))
    if parent and parent[0].url_name not in DETAILS:
        match, params = parent
        return reverse(match.url_name, kwargs=match.kwargs, query=params)
    return None


@register.simple_tag(takes_context=True)
def detail_url(context, route, pk):
    request = context['request']
    params = clean_query(request.GET)
    query = {'from': request.path + ('?' + params.urlencode() if params else '')}
    if request.resolver_match.url_name in DETAILS:
        catalog = catalog_origin(request, origin(request.GET.get('from', '')))
        if catalog:
            query['catalog'] = catalog
    return reverse(route, args=[pk], query=query)


@register.simple_tag(takes_context=True)
def back_link(context):
    request = context['request']
    parent = origin(request.GET.get('from', ''))
    if not parent:
        return reverse('search'), 'Browse records'
    match, params = parent
    if match.url_name in DETAILS:
        catalog = catalog_origin(request, parent)
        if catalog:
            params['from'] = catalog
    return (reverse(match.url_name, kwargs=match.kwargs, query=params),
            BACK_LABELS[match.url_name].format(**match.kwargs))
