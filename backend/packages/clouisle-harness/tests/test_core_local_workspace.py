"""Local workspace provider: path confinement, size caps and file kinds."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from clouisle_harness.errors import ConfigurationError
from clouisle_harness.tools.local import MAX_FILE_BYTES, LocalWorkspaceProvider
from clouisle_harness.types import ToolCall, ToolContext, ToolResult


def _call(call_id: str, name: str, arguments: str) -> ToolCall:
    return ToolCall(id=call_id, name=name, arguments=arguments)


class LocalWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "work"
        self.root.mkdir()
        self.outside = Path(self.tmp.name) / "outside.txt"
        self.outside.write_text("original")
        self.provider = LocalWorkspaceProvider(self.root)
        self.context = ToolContext(run_id="r", call_index=1)

    async def _run(self, name: str, arguments: str) -> ToolResult:
        return await self.provider.execute(_call("c", name, arguments), self.context)

    async def test_write_read_list_roundtrip(self) -> None:
        written = await self._run(
            "write_file", '{"path": "nested/a.txt", "text": "hello"}'
        )
        self.assertFalse(written.is_error)
        self.assertEqual((self.root / "nested" / "a.txt").read_text(), "hello")
        read = await self._run("read_file", '{"path": "nested/a.txt"}')
        self.assertEqual(read.model_content, "hello")
        listed = await self._run("list_files", '{"path": "nested"}')
        self.assertIn('"name": "a.txt"', listed.model_content)
        self.assertIn('"kind": "file"', listed.model_content)

    async def test_parent_traversal_and_absolute_paths_are_refused(self) -> None:
        for path in ("../outside.txt", "../../etc/passwd", "/etc/passwd"):
            result = await self._run("read_file", f'{{"path": "{path}"}}')
            self.assertTrue(result.is_error)
        self.assertEqual(self.outside.read_text(), "original")

    async def test_symlink_is_never_followed(self) -> None:
        link = self.root / "link.txt"
        link.symlink_to(self.outside)
        read = await self._run("read_file", '{"path": "link.txt"}')
        self.assertTrue(read.is_error)
        write = await self._run(
            "write_file", '{"path": "link.txt", "text": "overwritten"}'
        )
        self.assertTrue(write.is_error)
        self.assertEqual(self.outside.read_text(), "original")

    async def test_non_regular_file_is_refused(self) -> None:
        fifo = self.root / "pipe"
        os.mkfifo(fifo)
        result = await self._run("read_file", '{"path": "pipe"}')
        self.assertTrue(result.is_error)
        self.assertIn("regular file", result.model_content)

    async def test_oversized_write_leaves_existing_content_intact(self) -> None:
        target = self.root / "big.txt"
        target.write_text("keep me")
        payload = "x" * (MAX_FILE_BYTES + 1)
        result = await self._run(
            "write_file",
            '{"path": "big.txt", "text": "' + payload + '"}',
        )
        self.assertTrue(result.is_error)
        self.assertIn("above the", result.model_content)
        self.assertEqual(target.read_text(), "keep me")

    async def test_oversized_read_is_refused_without_truncation(self) -> None:
        target = self.root / "large.txt"
        target.write_bytes(b"y" * (MAX_FILE_BYTES + 1))
        result = await self._run("read_file", '{"path": "large.txt"}')
        self.assertTrue(result.is_error)

    async def test_directory_symlink_escape_is_refused(self) -> None:
        outside_dir = Path(self.tmp.name) / "outside_dir"
        outside_dir.mkdir()
        (outside_dir / "secret.txt").write_text("secret")
        (self.root / "escape").symlink_to(outside_dir)
        result = await self._run("read_file", '{"path": "escape/secret.txt"}')
        self.assertTrue(result.is_error)

    async def test_space_and_dot_components_are_normalized(self) -> None:
        await self._run("write_file", '{"path": ".//a.txt", "text": "ok"}')
        self.assertEqual((self.root / "a.txt").read_text(), "ok")

    def test_missing_workspace_is_a_configuration_error(self) -> None:
        with self.assertRaises(ConfigurationError):
            LocalWorkspaceProvider(Path(self.tmp.name) / "missing")


class ToolSchemaTests(unittest.IsolatedAsyncioTestCase):
    async def test_schema_declares_exactly_the_three_tools(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = LocalWorkspaceProvider(directory)
            specs = await provider.tools()
            self.assertEqual(
                [spec.name for spec in specs],
                ["list_files", "read_file", "write_file"],
            )
            self.assertTrue(all(spec.parameters for spec in specs))


if __name__ == "__main__":
    unittest.main()
