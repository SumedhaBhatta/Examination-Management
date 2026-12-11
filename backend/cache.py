"""Thin Redis cache wrapper. If Redis is down the app keeps working (cache is simply skipped)."""
import json
import socket
import time
from urllib.parse import urlparse
import config

try:
    import redis
    _r = redis.Redis.from_url(config.REDIS_URL, socket_connect_timeout=0.3,
                              socket_timeout=0.5, decode_responses=True)
except Exception:  # redis package missing
    _r = None

_down_until = 0.0


_probes = {}


def port_open(url, recheck=20):
    """Very fast check (0.2s max) whether a redis:// service is reachable; result is remembered."""
    now = time.time()
    hit = _probes.get(url)
    if hit and now - hit[0] < recheck:
        return hit[1]
    u = urlparse(url)
    try:
        socket.create_connection((u.hostname or "127.0.0.1", u.port or 6379), timeout=0.2).close()
        ok = True
    except OSError:
        ok = False
    _probes[url] = (now, ok)
    return ok


def _ok():
    return _r is not None and time.time() >= _down_until and port_open(config.REDIS_URL)


def _fail():
    global _down_until
    _down_until = time.time() + 30  # back off for 30s after a failure


def get(key):
    if not _ok():
        return None
    try:
        v = _r.get(key)
        return json.loads(v) if v is not None else None
    except Exception:
        _fail()
        return None


def put(key, value, ttl=config.CACHE_TTL):
    """Store value with an expiry (seconds)."""
    if not _ok():
        return
    try:
        _r.setex(key, ttl, json.dumps(value))
    except Exception:
        _fail()


def clear(prefix="emp:"):
    """Invalidate every cached key with the prefix (called after any write)."""
    if not _ok():
        return
    try:
        for k in _r.scan_iter(prefix + "*"):
            _r.delete(k)
    except Exception:
        _fail()
