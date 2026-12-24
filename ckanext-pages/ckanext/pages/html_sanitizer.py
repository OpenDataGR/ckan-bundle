"""HTML policy for organization articles, independent of the portal theme."""

import re
from functools import lru_cache
from urllib.parse import urlsplit

import nh3
import tinycss2


# Keep the editor's formatting vocabulary. In particular, do not allow arbitrary
# data-* attributes: CKAN uses them to instantiate JavaScript modules.
_TAGS = nh3.ALLOWED_TAGS | {
    'address', 'audio', 'font', 'iframe', 'listing', 'main', 'picture', 'section',
    'source', 'style', 'tfoot', 'track', 'video',
}
_DROP_CONTENT = {
    'script', 'noscript', 'template', 'title', 'textarea', 'object', 'embed',
    'svg', 'math', 'noembed', 'noframes', 'xmp', 'plaintext',
}
_SIZE = {'width', 'height'}
_MEDIA = {'src', 'controls', 'loop', 'muted', 'preload'}
_ATTRIBUTES = {
    '*': {'class', 'id', 'style', 'title', 'lang', 'dir', 'role', 'align',
          'data-start', 'data-end', 'data-label'},
    'a': {'href', 'hreflang', 'name'},
    'audio': _MEDIA,
    'video': _MEDIA | _SIZE | {'poster', 'playsinline'},
    'track': {'src', 'kind', 'srclang', 'label', 'default'},
    'source': {'src', 'type', 'media'},
    'img': _SIZE | {'src', 'alt', 'loading', 'border', 'hspace', 'vspace'},
    'iframe': _SIZE | {'src', 'frameborder', 'scrolling', 'loading', 'data-ckan-view-embed'},
    'font': {'face', 'color', 'size'},
    'style': {'type', 'media'},
    'li': {'value', 'type'},
    'ul': {'type'},
    'ol': {'start', 'type', 'reversed'},
    'time': {'datetime'},
    'details': {'open'},
    'table': _SIZE | {'border', 'cellpadding', 'cellspacing', 'summary', 'bgcolor'},
    **dict.fromkeys(('thead', 'tbody', 'tfoot', 'tr', 'td', 'th', 'col', 'colgroup'),
                    _SIZE | {'span', 'colspan', 'rowspan', 'valign', 'scope', 'headers', 'bgcolor'}),
}

_UUID = r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'
_VIEW = re.compile(
    r'(?:/[a-z]{2}(?:_[A-Z]{2})?)?/dataset/[a-z0-9_-]+/resource/' + _UUID + r'/view/' + _UUID
)


def is_resource_view(src, site_url):
    """Only embed a saved CKAN view. Query strings can specify a different view."""
    if not src or any(c in src for c in '\\?#') or src.startswith('//'):
        return False
    try:
        url, site = urlsplit(src), urlsplit(site_url)
    except ValueError:
        return False
    if src != url.path:
        if (url.scheme not in ('http', 'https') or url.scheme != site.scheme
                or not site.netloc or url.netloc.lower() != site.netloc.lower()):
            return False
    prefix = site.path.rstrip('/')
    return url.path.startswith(prefix) and bool(_VIEW.fullmatch(url.path[len(prefix):]))


def _safe_value(tokens):
    for token in tokens:
        if token.type in ('error', 'at-keyword', '{} block'):
            return False
        if token.type == 'function':
            if token.lower_name == 'expression':
                return False
            if token.lower_name == 'url':
                args = [t for t in token.arguments if t.type not in ('whitespace', 'comment')]
                if len(args) != 1 or args[0].type != 'string' or not _safe_url(args[0].value):
                    return False
            elif not _safe_value(token.arguments):
                return False
        elif token.type == 'url' and not _safe_url(token.value):
            return False
        elif token.type in ('() block', '[] block') and not _safe_value(token.content):
            return False
    return True


def _safe_url(value):
    # CSS escapes have already been decoded by tinycss2.
    try:
        return urlsplit(value.strip()).scheme in ('', 'http', 'https')
    except ValueError:
        return False


def clean_declarations(tokens):
    """Keep normal layout, typography, custom properties and responsive values."""
    declarations = tinycss2.parse_declaration_list(tokens)
    allowed = [
        item for item in declarations
        if item.type in ('whitespace', 'comment')
        or (item.type == 'declaration'
            and item.lower_name not in ('behavior', '-ms-behavior', '-moz-binding')
            and _safe_value(item.value))
    ]
    if len(allowed) == len(declarations):
        return tinycss2.serialize(tokens)
    return tinycss2.serialize(allowed)


@lru_cache(maxsize=8)
def cleaner(site_url):
    """Cache the policy, never the article text."""
    def attribute(tag, name, value):
        if name == 'style':
            return clean_declarations(tinycss2.parse_component_value_list(value)) or None
        if tag == 'iframe' and name == 'src' and not is_resource_view(value, site_url):
            return None
        return value

    return nh3.Cleaner(
        tags=_TAGS,
        attributes=_ATTRIBUTES,
        generic_attribute_prefixes={'aria-'},
        clean_content_tags=_DROP_CONTENT,
        attribute_filter=attribute,
        tag_attribute_values={'a': {'target': {'_blank', '_self'}}},
        url_schemes={'http', 'https', 'mailto', 'tel'},
        link_rel='noopener',
    )
