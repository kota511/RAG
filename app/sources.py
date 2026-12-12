import ipaddress
import json
import math
import os
import socket
import time
from contextvars import ContextVar
from types import SimpleNamespace
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException

MAX_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5
TIMEOUT_SECONDS = 10
TOTAL_TIMEOUT_SECONDS = 30
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
SUPADATA_URL = "https://api.supadata.ai/v1/transcript"
# Asking for no compression keeps a small compressed page from growing large in memory.
# Sites such as Wikipedia refuse clients without a name and a contact web address
# (https://w.wiki/4wJS). The server's .env sets SITE_ADDRESS (also used by Caddy).
SITE_ADDRESS = os.getenv("SITE_ADDRESS")
IDENTITY = {
    "Accept-Encoding": "identity",
    "User-Agent": "StudyAssistant/1.0" + (f" (https://{SITE_ADDRESS})" if SITE_ADDRESS else ""),
}
EMBEDDED_IPV4_NETWORKS = (
    ipaddress.ip_network("64:ff9b::/96"),  # NAT64
    ipaddress.ip_network("::/96"),  # IPv4-compatible ::a.b.c.d
)
# time.monotonic() by which the current website link must be done; fetch_page sets it, so the
# limit covers every redirect and the body while http_get keeps its (url, headers) signature.
deadline: ContextVar[float] = ContextVar("deadline", default=math.inf)
# The address that passed check_public_url for the current website link; http_get connects only
# to it (no second DNS lookup that could give a private address). None: connect normally.
pinned_address: ContextVar[str | None] = ContextVar("pinned_address", default=None)
TRANSCRIPT_ADVICE = (
    "Could not get the YouTube transcript. Upload the transcript as a text file instead."
)


def resolve_host(hostname: str) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(hostname, None)]


def http_get(url: str, headers: dict[str, str] | None = None) -> SimpleNamespace:
    # One request, no redirects. Stops reading once past MAX_BYTES (so it can hold up to one
    # network chunk more) and the caller can see "too large". Raw bytes: never decompresses.
    end = deadline.get()
    timeout = min(TIMEOUT_SECONDS, end - time.monotonic())
    if timeout <= 0:
        raise httpx.TimeoutException("Total time limit reached")
    target, extensions = httpx.URL(url), {}
    if address := pinned_address.get():
        # The link's host name still goes in the Host header and in TLS (SNI and the certificate check).
        headers = {**(headers or {}), "Host": target.netloc.decode("ascii")}
        extensions["sni_hostname"] = target.raw_host.decode("ascii")
        target = target.copy_with(host=address)
    with httpx.Client(timeout=timeout, follow_redirects=False) as client, client.stream(
        "GET", target, headers=headers, extensions=extensions
    ) as response:
        # The read timeout restarts on every byte, so a dripping server could pass the total limit.
        # After the limit, this stops at the next chunk or the next step timeout (at most
        # TIMEOUT_SECONDS later). Headers that arrive in many slow pieces are not covered.
        content = bytearray()
        for chunk in response.iter_raw():
            content += chunk
            if time.monotonic() > end:
                raise httpx.TimeoutException("Total time limit reached")
            if len(content) > MAX_BYTES:
                break
        return SimpleNamespace(
            status_code=response.status_code,
            headers=dict(response.headers),
            content=bytes(content),
        )


def check_public_url(url: httpx.URL) -> str | None:
    """Refuses a link to a private address. Returns the checked address to connect to (None for an IP link)."""
    if url.scheme not in ("http", "https") or not url.host:
        raise HTTPException(status_code=400, detail="Only http and https links are allowed")
    try:
        addresses = [ipaddress.ip_address(url.host)]
        pinned = None
    except ValueError:
        try:
            addresses = [ipaddress.ip_address(address) for address in resolve_host(url.host)]
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=400, detail="Could not resolve the link's host") from error
        pinned = str(addresses[0]) if addresses else None
    # Refuse if ANY address is not public: loopback, private, link-local, reserved, multicast...
    if not addresses or not all(
        address.is_global
        and not address.is_multicast
        and not any(address in network for network in EMBEDDED_IPV4_NETWORKS)
        for address in addresses
    ):
        raise HTTPException(status_code=400, detail="Links to private addresses are not allowed")
    return pinned


def fetch_page(link: str) -> tuple[bytes, str]:
    """Returns the page body and its Content-Type header ("" if missing)."""
    # The same parser (httpx) reads the URL for the check and for the request, and the request
    # connects to the checked address (SPEC 28.6), so DNS cannot change it in between.
    token = deadline.set(time.monotonic() + TOTAL_TIMEOUT_SECONDS)
    try:
        url = httpx.URL(link)
        for _ in range(MAX_REDIRECTS + 1):
            pin = pinned_address.set(check_public_url(url))
            try:
                response = http_get(str(url), headers=IDENTITY)
            except (OSError, httpx.HTTPError) as error:
                raise HTTPException(status_code=502, detail="Could not fetch the page") from error
            finally:
                pinned_address.reset(pin)
            location = response.headers.get("location")
            if response.status_code in REDIRECT_STATUSES and location:
                url = url.join(location)
                continue
            if response.status_code != 200:
                raise HTTPException(
                    status_code=502, detail=f"The page returned status {response.status_code}"
                )
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise HTTPException(status_code=502, detail="The page was sent compressed")
            if len(response.content) > MAX_BYTES:
                raise HTTPException(status_code=413, detail="Page is too large")
            return response.content, response.headers.get("content-type", "")
    except httpx.InvalidURL as error:
        raise HTTPException(status_code=400, detail="Invalid link") from error
    finally:
        deadline.reset(token)
    raise HTTPException(status_code=502, detail="Too many redirects")


def fetch_youtube_transcript(link: str) -> str:
    try:
        url = httpx.URL(link)
    except httpx.InvalidURL as error:
        raise HTTPException(status_code=400, detail="Invalid link") from error
    if url.scheme not in ("http", "https") or url.host not in YOUTUBE_HOSTS:
        raise HTTPException(status_code=400, detail="Only youtube.com and youtu.be links are allowed")

    api_key = os.getenv("SUPADATA_API_KEY")
    if not api_key:
        raise HTTPException(status_code=502, detail=TRANSCRIPT_ADVICE)
    query = urlencode({"url": link, "text": "true", "mode": "native"})
    try:
        response = http_get(f"{SUPADATA_URL}?{query}", headers={"x-api-key": api_key, **IDENTITY})
        text = json.loads(response.content)["content"].strip() if response.status_code == 200 else ""
    except Exception:  # SPEC 4.3: every failure gives the same 502 advice
        text = ""
    if not text:
        raise HTTPException(status_code=502, detail=TRANSCRIPT_ADVICE)
    return text
