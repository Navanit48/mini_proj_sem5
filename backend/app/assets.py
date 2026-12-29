"""Serve immutable build assets with negotiated Brotli encoding."""
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers


def accepts_br(header):
    weights = {}
    for part in header.lower().split(","):
        name, *options = part.strip().split(";")
        try:
            weights[name.strip()] = float(options[0].strip().removeprefix("q=")) if options else 1
        except ValueError:
            weights[name.strip()] = 0
    return weights.get("br", weights.get("*", 0)) > 0


class BuildAssets(StaticFiles):
    async def get_response(self, path, scope):
        media = {".js": "text/javascript", ".css": "text/css"}
        suffix = next((ext for ext in media if path.endswith(ext)), None)
        if not suffix or not path.startswith("assets/"):
            return await super().get_response(path, scope)
        encoded = accepts_br(Headers(scope=scope).get("accept-encoding", ""))
        response = await super().get_response(path + ".br" if encoded else path, scope)
        response.headers["Vary"] = "Accept-Encoding"
        if encoded:
            response.headers["Content-Encoding"] = "br"
            response.headers["Content-Type"] = media[suffix]
        return response
