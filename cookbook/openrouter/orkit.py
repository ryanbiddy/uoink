"""OpenRouter requests, receipts and model discovery for the cookbook."""
import argparse
import base64
import json as codec
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
RUNS = ROOT / "runs.jsonl"
DEFAULTS = codec.loads((ROOT / "defaults.json").read_text(encoding="utf-8"))
MODELS = {"speech": "/audio/speech/models", "transcription": "/audio/transcriptions/models",
          "image": "/images/models", "video": "/videos/models", "chat": "/models"}
IMAGE_SUFFIXES = (".png", ".jpg", ".webp")


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def save_json(path, data):
    save(path, codec.dumps(data, indent=2, ensure_ascii=False) + "\n")


def safe_message(message):
    key = os.getenv("OPENROUTER_API_KEY")
    if key:
        message = str(message).replace(key, "[redacted]")
    return re.sub(r"https?://\S+", "[URL]", str(message))[:400]


def log_run(**fields):
    row = {"timestamp": datetime.now(timezone.utc).isoformat(), **fields}
    with RUNS.open("a", encoding="utf-8") as file:
        file.write(codec.dumps(row) + "\n")


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected and urlsplit(req.full_url)[:2] != urlsplit(newurl)[:2]:
            redirected.remove_header("Authorization")
        return redirected


class ApiError(RuntimeError):
    def __init__(self, status, detail):
        super().__init__(f"HTTP {status}: {safe_message(detail)}")
        self.status = status


def request(method, url, headers, payload, timeout):
    req = Request(url, data=payload, headers=headers, method=method)
    try:
        with build_opener(Redirect()).open(req, timeout=timeout) as response:
            return response.read(), response.headers
    except HTTPError as exc:
        try:
            detail = codec.loads(exc.read()).get("error", {})
            message = detail.get("message") if isinstance(detail, dict) else detail
        except (ValueError, AttributeError):
            message = None
        finally:
            exc.close()
        raise ApiError(exc.code, message or exc.reason) from None
    except (HTTPException, URLError) as exc:
        raise RuntimeError(safe_message(str(exc))) from None


def reply_error(body):
    if isinstance(body, dict) and body.get("error") is not None:
        error = body["error"]
        detail = error.get("message") if isinstance(error, dict) else error
        return safe_message(detail or "The request failed.")
    return None


def decode_reply(content, raw=False, media_type=""):
    if raw and "json" not in media_type:
        prefix = content.lstrip()[:16].lower()
        if media_type.startswith("text/html") or prefix.startswith((b"<html", b"<!doctype html")):
            raise ValueError("Expected media bytes but received HTML.")
        if not prefix.startswith(b"{"):
            return content
        try:
            return codec.loads(content)
        except ValueError:
            return content  # raw media can start with a brace
    body = codec.loads(content)
    if not isinstance(body, dict):
        raise ValueError("Expected a JSON response object.")
    return body


def read_cached_reply(path, raw=False):
    # Older versions also saved partial JSON and provider errors for replay.
    try:
        body = decode_reply(path.read_bytes(), raw)
        if message := reply_error(body):
            raise ValueError(message)
        if raw and not isinstance(body, bytes):
            raise ValueError("Expected media bytes but received JSON.")
    except ValueError as exc:
        path.unlink()
        raise ValueError(f"Cleared an unusable saved reply. Rerun to retry. {exc}") from None
    return body


def api(method, path, json=None, raw=False, *, recipe="models", model=None, output=None,
        timeout=120, generation_id=None, response_path=None):
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        raise SystemExit("Set OPENROUTER_API_KEY before calling OpenRouter.")
    if any(ord(c) < 33 for c in key):
        # A stray space or line break would end up quoted in an error message.
        raise SystemExit("OPENROUTER_API_KEY contains a space or line break. Set it again.")
    base = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
    headers = {"Authorization": f"Bearer {key}", "HTTP-Referer": "https://uoink.app",
               "X-Title": "Uoink Cookbook"}
    payload = None
    if json is not None:
        model = model or json.get("model")
        payload = codec.dumps(json).encode()
        headers["Content-Type"] = "application/json"
    output_path = Path(output) if output else None
    if output_path and output_path.is_relative_to(OUT.parent):
        output_path = output_path.relative_to(OUT.parent)
    start = time.monotonic()
    cost = seconds = None
    gen_id = generation_id
    ok = False
    try:
        content, reply = request(method, base + path, headers, payload, timeout)
        seconds = time.monotonic() - start
        gen_id = reply.get("X-Generation-Id") or gen_id
        body = decode_reply(content, raw, reply.get("Content-Type", "").lower())
        if isinstance(body, dict):
            cost = (body.get("usage") or {}).get("cost")
            gen_id = body.get("generation_id") or body.get("id") or gen_id
        if (method == "POST" or response_path is not None) and (message := reply_error(body)):
            if path == "/images":
                # Image callers record the reported cost before image_bytes raises.
                return body, reply, seconds
            raise ValueError(message)
        if raw and not isinstance(body, bytes):
            raise ValueError("Expected media bytes but received JSON.")
        if response_path is not None:
            save(response_path, content)
        if path == "/audio/speech":
            if output and response_path is None:
                save(Path(output), content)  # keep the paid audio before the cost lookup can fail
            if gen_id:
                cost = lookup_cost(gen_id, recipe, model)
            # Return the lookup result to the speech caller alongside the response headers.
            reply["X-Cookbook-Cost"] = "" if cost is None else str(cost)
        ok = True
        return body, reply, seconds
    finally:
        log_run(recipe=recipe, endpoint=path, method=method, model=model,
                seconds=round(seconds if seconds is not None else time.monotonic() - start, 4),
                cost=cost, generation_id=gen_id, output_path=output_path.as_posix() if output_path else None, ok=ok)


def lookup_cost(gen_id, recipe, model):
    path = "/generation?" + urlencode({"id": gen_id})
    deadline = time.monotonic() + 20
    while (left := deadline - time.monotonic()) > 0:
        try:
            body, _, _ = api("GET", path, recipe=recipe, model=model, timeout=left, generation_id=gen_id)
            cost = (body.get("data") or {}).get("total_cost")
            if cost is None:
                cost = (body.get("usage") or {}).get("cost")
            if cost is not None:
                return cost
            # The record exists but the cost has not settled yet. Ask again.
        except ApiError as exc:
            if exc.status != 404:
                break
        except (OSError, RuntimeError, ValueError):
            break
        time.sleep(max(0, min(2, deadline - time.monotonic())))
    return None


def models(kind, **kwargs):
    return api("GET", MODELS[kind], **kwargs)[0]["data"]


def money(cost):
    return "unknown" if cost is None else f"${float(cost):.6f}"


def image_ref(frame):
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
            ".webp": "image/webp"}.get(frame.suffix.lower())
    if mime is None:
        raise ValueError("Use a JPEG, PNG or WebP frame.")
    encoded = base64.b64encode(frame.read_bytes()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}


def png_if_supported(model):
    """Ask for PNG if the model lists the option and its values permit PNG."""
    params = model.get("supported_parameters")
    spec = params.get("output_format") if isinstance(params, dict) else None
    if not isinstance(spec, dict):
        return {}
    values = spec.get("values")
    if "values" in spec and (not isinstance(values, list) or "png" not in values):
        return {}
    return {"output_format": "png"}


def image_suffix(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    raise ValueError("Expected a PNG, JPEG or WebP image.")


def save_image(path, data):
    target = path.with_suffix(image_suffix(data))
    save(target, data)
    # A later run can return the same image name in a different format.
    for suffix in IMAGE_SUFFIXES:
        if suffix != target.suffix:
            path.with_suffix(suffix).unlink(missing_ok=True)
    return target


def image_bytes(body):
    if message := reply_error(body):
        raise ValueError(message)
    rows = body.get("data") if isinstance(body, dict) else None
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        raise ValueError("The image response has no image record.")
    row = rows[0]
    if isinstance(row.get("b64_json"), str) and row["b64_json"]:
        return base64.b64decode(row["b64_json"], validate=True)
    if isinstance(row.get("url"), str) and urlsplit(row["url"]).scheme == "https":
        # The provider signs this URL. Fetch it without OpenRouter headers.
        return request("GET", row["url"], {}, None, 120)[0]
    raise ValueError("The image response contains no image bytes or HTTPS URL.")


def audio_format(model):
    """mp3 where the live speech model lists it, else wav. Pass a model ID or its record."""
    try:
        if isinstance(model, str):
            model = next(m for m in models("speech") if m["id"] == model)
        values = model["output_modalities"][0]["supported_parameters"]["response_format"]["values"]
        values = [v for v in values if isinstance(v, str) and v]
    except (KeyError, IndexError, TypeError, StopIteration, OSError, RuntimeError):
        values = []
    if not values:
        # No live list. Fall back to the format pinned for this model in defaults.json, else mp3.
        mid = model if isinstance(model, str) else (model or {}).get("id")
        return next((v.get("format", "mp3") for v in DEFAULTS.get("bench_tts", []) if v["model"] == mid), "mp3")
    return "mp3" if "mp3" in values else "wav" if "wav" in values else values[0]


def speech(model, voice, line, output, recipe):
    # The file suffix names the format. Callers pick it with audio_format().
    body = {"model": model, "voice": voice, "input": line, "response_format": output.suffix[1:]}
    audio, headers, seconds = api("POST", "/audio/speech", body, raw=True, model=model,
                                  recipe=recipe, output=output)
    save(output, audio)
    cost = headers.get("X-Cookbook-Cost")
    return seconds, float(cost) if cost else None


def run(main):
    # Transcripts and model names are not always ASCII. A Windows console defaults to cp1252.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, IndexError) as exc:
        raise SystemExit(safe_message(str(exc))) from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("models", help="list live models for one modality")
    listing.add_argument("modality", choices=MODELS)
    listing.add_argument("--json", action="store_true", help="keep the full model records")
    args = parser.parse_args()
    rows = models(args.modality)
    if args.json:
        print(codec.dumps(rows, indent=2, ensure_ascii=False))
    else:
        for row in rows:
            params = {k: v for k, v in row.items() if k.startswith("supported_") or k in
                      ("output_modalities", "pricing", "pricing_skus", "endpoints", "generate_audio")}
            print(row["id"], codec.dumps(params, ensure_ascii=False))


if __name__ == "__main__":
    run(main)
