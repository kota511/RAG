import ipaddress
import json
import os
import socket
from types import SimpleNamespace
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException

MAX_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5
TIMEOUT_SECONDS = 10
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
SUPADATA_URL = "https://api.supadata.ai/v1/transcript"
TRANSCRIPT_ADVICE = (
    "Could not get the YouTube transcript. Upload the transcript as a text file instead."
)


def resolve_host(hostname: str) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(hostname, None)]


def http_get(url: str, headers: dict[str, str] | None = None) -> SimpleNamespace:
    # One request, no redirects. Reads at most MAX_BYTES + 1 so the caller can see "too large".
    # shortcut: the timeout is per network step, not a total deadline; add one if slow pages hurt.
    with httpx.stream(
        "GET", url, headers=headers, timeout=TIMEOUT_SECONDS, follow_redirects=False
    ) as response:
        content = bytearray()
        for chunk in response.iter_bytes():
            content += chunk
            if len(content) > MAX_BYTES:
                break
        return SimpleNamespace(
            status_code=response.status_code,
            headers=dict(response.headers),
            content=bytes(content),
        )


def check_public_url(url: httpx.URL) -> None:
    if url.scheme not in ("http", "https") or not url.host:
        raise HTTPException(status_code=400, detail="Only http and https links are allowed")
    try:
        addresses = [ipaddress.ip_address(url.host)]
    except ValueError:
        try:
            addresses = [ipaddress.ip_address(address) for address in resolve_host(url.host)]
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=400, detail="Could not resolve the link's host") from error
    # Refuse if ANY address is not public: loopback, private, link-local, reserved, multicast...
    if not addresses or not all(
        address.is_global and not address.is_multicast for address in addresses
    ):
        raise HTTPException(status_code=400, detail="Links to private addresses are not allowed")


def fetch_page(link: str) -> bytes:
    # The same parser (httpx) reads the URL for the check and for the request.
    # shortcut: the real request resolves DNS again after the check (DNS rebinding);
    # pin the checked address in the connection if the app ever serves untrusted users.
    try:
        url = httpx.URL(link)
        for _ in range(MAX_REDIRECTS + 1):
            check_public_url(url)
            try:
                response = http_get(str(url))
            except (OSError, httpx.HTTPError) as error:
                raise HTTPException(status_code=502, detail="Could not fetch the page") from error
            location = response.headers.get("location")
            if response.status_code in REDIRECT_STATUSES and location:
                url = url.join(location)
                continue
            if response.status_code != 200:
                raise HTTPException(
                    status_code=502, detail=f"The page returned status {response.status_code}"
                )
            if len(response.content) > MAX_BYTES:
                raise HTTPException(status_code=413, detail="Page is too large")
            return response.content
    except httpx.InvalidURL as error:
        raise HTTPException(status_code=400, detail="Invalid link") from error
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
        response = http_get(f"{SUPADATA_URL}?{query}", headers={"x-api-key": api_key})
        text = json.loads(response.content)["content"].strip() if response.status_code == 200 else ""
    except Exception:  # every failure gets the same advice; the error may contain the key
        text = ""
    if not text:
        raise HTTPException(status_code=502, detail=TRANSCRIPT_ADVICE)
    return text
