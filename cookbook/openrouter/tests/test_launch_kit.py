"""Exercise notebook cells with marimo when the notebook extra is installed."""
import asyncio
import importlib.util
import io
import os
import sys
import tempfile
import unittest
import warnings
from contextlib import redirect_stderr
from pathlib import Path
from queue import Queue
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipUnless(importlib.util.find_spec("marimo"), "requires marimo")
class Notebook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.enterClassContext(patch.dict(os.environ, XDG_CONFIG_HOME=config))
        cls.enterClassContext(warnings.catch_warnings())
        warnings.filterwarnings("ignore", category=DeprecationWarning, module=r"marimo\._islands\.")

    def test_click_queued_during_run_and_retry(self):
        import kit
        import marimo as mo
        from launch_kit import app
        from marimo._config.config import DEFAULT_CONFIG
        from marimo._messaging.types import KernelStreams, NoopStream
        from marimo._runtime.commands import AppMetadata, ExecuteCellCommand, UpdateUIElementCommand
        from marimo._runtime.context.kernel_context import create_kernel_context
        from marimo._runtime.runner.hooks import NotebookCellHooks
        from marimo._runtime.runtime import Kernel
        from marimo._runtime.utils.set_ui_element_request_manager import SetUIElementRequestManager
        from marimo._session.model import SessionMode

        streams = KernelStreams(stream=NoopStream(), stdout=None, stderr=None, stdin=None)
        kernel = Kernel(cell_configs={}, app_metadata=AppMetadata({}, {}, app._config),
                        user_config=DEFAULT_CONFIG, streams=streams, module=ModuleType("__main__"),
                        enqueue_control_request=lambda cmd: None, hooks=NotebookCellHooks())
        ctx = create_kernel_context(kernel=kernel, streams=streams, virtual_file_storage=None, mode=SessionMode.RUN)

        def widget(value):
            return SimpleNamespace(value=value)

        kernel.globals.update(mo=mo, kit=kit, asset=widget(next(iter(kit.ASSETS))),
                              editors={"m": {"id": "m"}}, models=widget(["m"]), picked=True,
                              instruction=widget("Edit."), photo=widget([]), ready=True)
        cells = [ExecuteCellCommand(cell_id=cid, code=c._cell.code) for cid, c in app._cell_manager.valid_cells()
                 if c.defs.intersection({"last_run", "go"})]
        queue = Queue()
        manager = SetUIElementRequestManager(queue)

        async def send(cmd):
            for event in manager.process_request(cmd):
                await kernel.set_ui_element_value(event, notify_frontend=False)

        async def exercise():
            await kernel.run(cells)
            for fail in (False, True):
                with self.subTest(fail=fail):
                    old_id = kernel.globals["go"]._id
                    duplicate = UpdateUIElementCommand(object_ids=[old_id], values=[2])

                    def make(*args):
                        queue.put(duplicate)
                        if fail:
                            raise ValueError("fixture failure")
                        return ("fixture", [])

                    with patch.object(kit, "make_images", side_effect=make) as paid:
                        with redirect_stderr(io.StringIO()) as stderr:
                            await send(UpdateUIElementCommand(object_ids=[old_id], values=[1]))
                            await send(queue.get_nowait())
                        if fail:
                            self.assertIn("fixture failure", stderr.getvalue())
                        self.assertEqual(paid.call_count, 1)
                    retry_id = kernel.globals["go"]._id
                    with patch.object(kit, "make_images", return_value=("retry", [])) as retry:
                        await send(UpdateUIElementCommand(object_ids=[retry_id], values=[1]))
                        retry.assert_called_once()

        with ctx.install():
            asyncio.run(exercise())

    def test_untitled_item_and_malformed_cue_page(self):
        import marimo as mo
        import kit
        import uoink_lib as library
        from launch_kit import app

        cells = list(app._cell_manager.cells())
        read = next(cell for cell in cells if "data" in cell.defs)
        table = next(cell for cell in cells if "lines" in cell.defs)
        for meta in ({"id": "saved-id"}, {"id": "saved-id", "title": None}):
            with self.subTest(meta=meta):
                data = {"item": meta, "cues": [{"start": 2, "text": "A line"}]}
                output, _ = table.run(data=data, mo=mo, kit=kit, join=SimpleNamespace(value=1))
                self.assertIn("saved-id", output.text)
        for data in ({"cues": [{"start": 2}], "item": {"id": "one"}},
                     {"cues": [{"start": 2, "text": "A line"}], "item": None}):
            with self.subTest(data=data):
                output, _ = table.run(data=data, mo=mo, kit=kit, join=SimpleNamespace(value=1))
                self.assertIn("Uoink could not read this item", output.text)
        for body in ({"ok": True}, {"data": {}}, {"data": {"cues": []}},
                     {"data": {"page": {"next_offset": None}}}, {"data": None},
                     {"data": {"page": {"next_offset": 1}, "cues": None}}):
            with self.subTest(body=body), patch.object(library, "cli", return_value=body):
                output, _ = read.run(item=SimpleNamespace(value="one"), library=library, mo=mo)
                self.assertIn("Uoink could not read this item", output.text)
