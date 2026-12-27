"""Separate reader links from scraper inputs in the new-novel helpers."""
from urllib.parse import urlsplit

from scrape_sync import normalize_book_url, url_key


def web_url(value):
    url = normalize_book_url(value)
    parts = urlsplit(url)
    if (parts.scheme not in ('http', 'https') or '.' not in (parts.hostname or '')
            or parts.username is not None or any(c.isspace() for c in url)):
        raise SystemExit(f'Expected a single http(s) book page: {value!r}')
    return url


def check_mirror(value, original=None):
    url = web_url(value)
    host = urlsplit(url).hostname.rstrip('.')
    publishers = ('qidian.com', 'fanqienovel.com', 'fanqie.com', 'read.qq.com',
                  'chuangshi.qq.com', 'faloo.com', 'jjwxc.net')
    if any(host == p or host.endswith('.' + p) for p in publishers):
        raise SystemExit(f'{host} is a publisher. Use --original-url only.')
    if original and url_key(url).split('?')[0] == url_key(original).split('?')[0]:
        raise SystemExit('The original publication cannot also be a scraper source.')
    return url
