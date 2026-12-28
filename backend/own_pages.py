"""Keeps other websites, open in the same browser, from using this server."""
from ipaddress import ip_address
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

READS = {"GET", "HEAD", "OPTIONS"}


def _name(address: str) -> str:
    try:
        return (urlsplit(address).hostname or "").lower()
    except ValueError:
        return ""


def _is_this_computer(name: str) -> bool:
    try:
        return ip_address(name).is_loopback
    except ValueError:
        return name == "localhost" or name.endswith(".localhost")


def _could_be_a_website(name: str) -> bool:
    """A site can give its own name the address of this computer. An address, or a name without a dot, is no such name."""
    try:
        ip_address(name)
        return False
    except ValueError:
        return "." in name and not _is_this_computer(name)


class OnlyOurPages:
    """A browser says which page a change comes from. One from elsewhere is refused before anything is done.
    Programs send no Origin, and may do what they could before."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            origin = headers.get("origin")
            elsewhere = scope["method"] not in READS and origin is not None and not _is_this_computer(_name(origin))
            if elsewhere or _could_be_a_website(_name(f"//{headers.get('host', '')}")):
                return await JSONResponse({"detail": "EvalBench can only be used from its own pages on this computer."}, 403)(scope, receive, send)
        await self.app(scope, receive, send)
