import pytest

from meller.http import Client, RefusedError, SourceError

from .store import API, INDEX, gzipped


def busy(retry_after: str | None):
    return 503, {} if retry_after is None else {"Retry-After": retry_after}, b""


def test_requests_are_at_least_one_second_apart(store):
    client = Client()
    for _ in range(3):
        client.get(INDEX)
    gaps = [
        later - earlier for earlier, later in zip(store.sent_at, store.sent_at[1:], strict=False)
    ]
    assert gaps == [1.0, 1.0]


def test_gzip_is_asked_for_and_decoded(store):
    store.intercept = lambda url, call: gzipped(b"<ok/>")
    assert Client().get(INDEX) == b"<ok/>"
    assert store.requests[0].get_header("Accept-encoding") == "gzip"


def test_a_damaged_gzip_answer_is_a_source_error(store):
    store.intercept = lambda url, call: (200, {"Content-Encoding": "gzip"}, b"\x1f\x8bnope")
    with pytest.raises(SourceError, match=r"sitemap\.xml"):
        Client().get(INDEX)


def test_requests_say_they_are_automated_and_name_nobody(store):
    Client().post_json(
        API,
        {
            "params": {
                "name": "search_catalog",
                "arguments": {"catalog": {"query": "x", "pagination": {"limit": 1}}},
            }
        },
    )
    agent = store.requests[0].get_header("User-agent")
    assert agent.startswith("catalog-reader/")
    assert agent.endswith(" (automated, read-only)")


@pytest.mark.parametrize("status", [403, 429, 430])
def test_a_refusal_is_never_retried(store, status):
    store.intercept = lambda url, call: (status, {"Retry-After": "1"}, b"")
    with pytest.raises(RefusedError, match=str(status)):
        Client().get(INDEX)
    assert len(store.requests) == 1


def test_a_short_outage_is_retried_after_the_announced_wait(store):
    replies = [busy("5"), (200, {}, b"<ok/>")]
    store.intercept = lambda url, call: replies.pop(0)
    assert Client().get(INDEX) == b"<ok/>"
    assert store.slept == [5]


def test_a_short_outage_is_retried_at_most_twice(store):
    store.intercept = lambda url, call: busy("2")
    with pytest.raises(SourceError, match="503"):
        Client().get(INDEX)
    assert len(store.requests) == 3


@pytest.mark.parametrize("retry_after", ["6", None, "Mon, 28 Dec 2026 10:00:00 GMT"])
def test_a_long_or_unannounced_outage_is_not_retried(store, retry_after):
    store.intercept = lambda url, call: busy(retry_after)
    with pytest.raises(SourceError, match="503"):
        Client().get(INDEX)
    assert len(store.requests) == 1
