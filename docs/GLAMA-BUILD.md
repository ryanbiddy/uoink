# Glama build configuration

The root Dockerfile runs the default 100-tool stdio server on Linux. It needs no Windows helper, credentials, media downloads, or startup network access. Media capture and paid generation still require their normal runtime dependencies and consent; introspection does not exercise those features.

For capture, use [docker/capture.Dockerfile](../docker/capture.Dockerfile) and the [Linux guide](linux.md).

Glama accepts build settings in a form. Use these values with this repository checked out as the working directory. These are the settings to enter, not a Dockerfile upload. Field labels may differ in Glama's UI.

| Field | Value |
|---|---|
| Base image | `python:3.11.17-slim-bookworm` |
| Build steps | None. The server runs directly from Python sources. |
| Install steps | `python -m pip install --no-cache-dir -r requirements-mcp.txt` |
| Start command | `python -B scripts/run_mcp_container.py` |
| Working directory, if requested | Repository root, equivalent to `/app` in the Docker image |
| Secrets | None |

Paste these environment variables if the form provides an environment field. The launcher also enforces the disposable state paths, offline model settings, empty telemetry endpoint, and default toolset before importing Uoink.

```dotenv
PYTHONDONTWRITEBYTECODE=1
PYTHONUNBUFFERED=1
PYTHONUTF8=1
PIP_DISABLE_PIP_VERSION_CHECK=1
HOME=/tmp/uoink/home
XDG_DATA_HOME=/tmp/uoink/xdg
LOCALAPPDATA=/tmp/uoink/appdata
UOINK_ISOLATED_PROFILE=/tmp/uoink/profile
UOINK_ISOLATED_APP_DIR=/tmp/uoink/app
UOINK_ISOLATED_PORT=5180
UOINK_OUTPUT_DIR=/tmp/uoink/profile/output
UOINK_USAGE_ENDPOINT=
HF_HUB_OFFLINE=1
TRANSFORMERS_OFFLINE=1
```

Leave `UOINK_MCP_TOOLSET` unset. Port 5180 is an isolated helper address, not a listening service started by this image. The entrypoint creates its state under `/tmp/uoink` and launches only the stdio process. The Docker image uses UID/GID `65532:65532` and copies only server source and migration files.

After the repository revision tracked by Glama contains these changes, reopen its Build page and re-run the server build to capture a fresh `tools/list` and trigger quality grading.

## Local and CI verification

```sh
docker build --tag uoink-mcp:ci .
docker run --rm --network none --read-only \
  --tmpfs /tmp:rw,nosuid,nodev,size=64m \
  --entrypoint python uoink-mcp:ci \
  -B /app/scripts/smoke_mcp_container.py
```

The Ubuntu `mcp-linux-container` CI job runs these commands. The smoke test completes MCP initialization and checks the real `tools/list` against the registry, including its count, order, descriptions, and input schemas. It does not invoke capture tools. All network access ends with the image build, and the test permits writes only in `/tmp`.

## Metadata snapshot updates

Stdio, HTTP and the CLI share the registry in `uoink_mcp_tools.py`. A documentation refresh preserves field names, types, required fields, enums and constraints. The server adds descriptions to a copy of the input schema for clients.

Install the repository dependencies in a clean virtual environment and [isolate the parent environment](../AGENTS.md#protect-the-library). Run the commands from the repository root. Put the checkout on `PYTHONPATH` so both the updater and the clients it starts import the same source.

```sh
export PYTHONPATH="$PWD"
```

In PowerShell, use `$env:PYTHONPATH = (Get-Location).Path`. Check with `python -c "import tests.mcp_wire as wire; print(wire.ROOT)"`. If another installed package owns `tests`, use a virtual environment without that package.

For a documentation change, run the following command.

```sh
python -B tests/update_mcp_wire_goldens.py --metadata-only
```

This reads the real stdio server, checks that input contracts and tool order are unchanged, then updates only descriptions, titles, annotations, output schemas, and input descriptions in the wire baseline. It preserves protocol fixtures. Review the diff and run the MCP tests, including `tests/test_mcp_metadata.py`.

The refresh also synchronizes tool descriptions in `.mcpb/manifest.json`. Stable return shapes are documented in `OUTPUT_SCHEMAS` and advertised by HTTP, which already returns `structuredContent`. Stdio keeps its existing JSON-text response contract and omits `outputSchema` because the [MCP specification](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/server/tools.mdx) requires structured results when that field is advertised. Its descriptions document return values instead. Adding structured stdio results is a separate response-contract change.

## Reviewed input changes

Test the new inputs with real clients first. Compare the old and new schemas by tool name. In a separate JSON file, list only the optional fields to add (`add`) and the enum values to append (`extend`). Leave descriptions out. Review that file alongside the behavior tests before updating the baseline.

For example, these commands reproduce the 3.21 change **starting with the 3.20 baseline**. Apply the input review once. The second command updates the search example embedded in the prompt.

```sh
python -B tests/update_mcp_wire_goldens.py --reviewed-inputs tests/fixtures/mcp_wire/inputs-3.21.json
python -B tests/update_mcp_wire_goldens.py --search-only
git diff -- tests/fixtures/mcp_wire .mcpb/manifest.json
python -m pytest -q tests/test_mcp_wire_refresh.py tests/test_mcp_wire.py tests/test_mcp_metadata.py tests/test_mcp_saved_wire.py tests/test_mcp_extension_copy.py
python scripts/check_mcp_inventory.py
python scripts/build_agent_kit.py --check
```

The first command compares the reviewed schema with the running stdio server. It refuses changes to tool order, required fields, existing constraints, annotations or outputs. An extra or missing addition also stops the refresh. If the baseline already includes the change, run just the checks. Review the search example separately, including the source IDs, the wrapper around library content and any added result fields.
