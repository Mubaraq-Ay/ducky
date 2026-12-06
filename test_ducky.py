import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import httpx

import ducky


ROOT = Path(__file__).resolve().parent


class OllamaTests(unittest.TestCase):
    def run_cli(self, outcome, stderr="error output\n", model=""):
        stdout, errors = io.StringIO(), io.StringIO()
        with patch("httpx.post") as post, patch.dict(os.environ, {"DUCKY_MODEL": model}):
            if isinstance(outcome, Exception):
                post.side_effect = outcome
            else:
                post.return_value = outcome
            with patch("sys.argv", ["ducky.py", "--", "-failure", "7"]):
                with patch("sys.stdin", io.StringIO(stderr)):
                    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(errors):
                        status = ducky.main()
        return status, stdout.getvalue(), errors.getvalue(), post.call_args

    def response(self, status, **kwargs):
        return httpx.Response(status, request=httpx.Request("POST", ducky.OLLAMA_URL), **kwargs)

    def assert_error(self, outcome, message, model=""):
        status, stdout, stderr, _ = self.run_cli(outcome, model=model)
        self.assertEqual(status, 1)
        self.assertEqual(stdout, "")
        self.assertIn(message, stderr)

    def test_success_sends_context_to_loopback_and_prints_text(self):
        response = self.response(200, json={"response": "\x1b[31mTry: exit 42\n"})
        status, stdout, stderr, request = self.run_cli(response, stderr="a" * 8001 + "tail")
        self.assertEqual((status, stdout, stderr), (0, "[31mTry: exit 42\n", ""))
        self.assertEqual(request.args, ("http://127.0.0.1:11434/api/generate",))
        self.assertFalse(request.kwargs["trust_env"])
        payload = request.kwargs["json"]
        self.assertEqual(payload["model"], "qwen2.5-coder:3b")
        self.assertFalse(payload["stream"])
        self.assertEqual(json.loads(payload["prompt"]), {
            "command": "-failure", "exit_status": 7, "stderr": "a" * 7996 + "tail",
        })

    def test_connection_failures(self):
        for error_type in (httpx.ConnectError, httpx.ConnectTimeout):
            with self.subTest(error_type=error_type):
                self.assert_error(error_type("offline"), "ollama serve")

    def test_request_timeout(self):
        self.assert_error(httpx.ReadTimeout("slow"), "Ollama timed out")

    def test_missing_model(self):
        self.assert_error(
            self.response(404), "ollama pull -- 'custom model'", model="custom model"
        )

    def test_malformed_responses(self):
        for response in (
            self.response(200, text="invalid JSON"),
            self.response(200, json=[]),
            self.response(200, json={}),
            self.response(200, json={"response": 4}),
            self.response(200, text=r'{"response":"\ud800"}'),
        ):
            with self.subTest(body=response.text):
                self.assert_error(response, "invalid response")

    def test_empty_explanation(self):
        self.assert_error(self.response(200, json={"response": " \n"}), "empty explanation")

    def test_unexpected_http_or_transport_error(self):
        self.assert_error(self.response(503), "Ollama returned HTTP 503")
        self.assert_error(httpx.RemoteProtocolError("broken"), "communication with local Ollama failed")


@unittest.skipUnless(shutil.which("bash"), "Bash is required")
class BashTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="ducky tests ")
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)
        self.checkout = self.folder / "ducky checkout"
        self.checkout.mkdir()
        shutil.copyfile(ROOT / "ducky.bash", self.checkout / "ducky.bash")
        self.rc = self.folder / ".bashrc"
        self.capture_dir = self.folder / "capture"
        self.capture_dir.mkdir()
        self.rc.write_bytes(
            (
                f'unset HISTFILE\nexport TMPDIR="$(cygpath -u "{self.capture_dir.as_posix()}")"\n'
                if os.name == "nt"
                else f'unset HISTFILE\nexport TMPDIR="{self.capture_dir.as_posix()}"\n'
            ).encode()
            + f'source "{(self.checkout / "ducky.bash").as_posix()}"\n'.encode()
        )
        self.command = ["bash", "--noprofile", "--rcfile", self.rc.as_posix(), "-i"]
        self.env = os.environ.copy()
        self.env.pop("DUCKY_MODEL", None)
        self.env["PYTHONIOENCODING"] = "utf-8"
        (self.checkout / "ducky.py").write_text(
            "import json, sys\nprint(json.dumps([*sys.argv[2:], sys.stdin.read()]))\n",
            encoding="utf-8",
        )

    def run_shell(self, commands):
        result = subprocess.run(
            self.command, cwd=self.folder, env=self.env, input=commands + b"exit 0\n",
            capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.capture_dir.iterdir()), [], result.stderr)
        return result

    def contexts(self, result):
        return [json.loads(line) for line in result.stdout.splitlines() if line.startswith(b"[")]

    def test_no_failure_success_preserves_failure_and_repeated_queries(self):
        failed = r"""printf '%s\n' 'first $x "quoted"' second >&2; (exit 7)"""
        result = self.run_shell(f"??\n{failed}\n??\ntrue\n??\n??\n".encode())
        self.assertIn(b"no failed command captured", result.stdout)
        stderr = 'first $x "quoted"\nsecond\n'
        self.assertIn(stderr.encode(), result.stderr)
        self.assertEqual(self.contexts(result), [[failed, "7", stderr]] * 3)

    def test_pipelines_follow_bash_status(self):
        failing = "bash -c 'echo pipeline-error >&2; exit 9' | cat"
        result = self.run_shell(f"false\n{failing}\n??\nset -o pipefail\n{failing}\n??\n".encode())
        self.assertEqual(self.contexts(result), [
            ["false", "1", ""], [failing, "9", "pipeline-error\n"],
        ])

    def test_explicit_stderr_redirection(self):
        failed = "bash -c 'echo redirected >&2; exit 12' 2> error.txt"
        result = self.run_shell(f"{failed}\n??\n".encode())
        self.assertEqual(self.contexts(result), [[failed, "12", ""]])
        self.assertNotIn(b"\nredirected\n", result.stderr)
        self.assertEqual((self.folder / "error.txt").read_text(), "redirected\n")

    def test_absolute_command_reaches_native_python_unchanged(self):
        command = "/ducky-command-that-does-not-exist"
        result = self.run_shell(f"{command}\n??\n".encode())
        [(captured, status, stderr)] = self.contexts(result)
        self.assertEqual((captured, status), (command, "127"))
        self.assertIn(command, stderr)

    def test_bare_subshell_failure_captures_context(self):
        failed = "(printf '%s\\n' subshell-error >&2; exit 7)"
        result = self.run_shell(f"{failed}\n??\n".encode())
        self.assertIn(b"\nsubshell-error\n", result.stderr)
        self.assertEqual(self.contexts(result), [[failed, "7", "subshell-error\n"]])

    def test_syntax_error_captures_diagnostic_without_executing_input(self):
        failed = "touch should-not-exist; if )"
        result = self.run_shell(f"{failed}\n??\n".encode())
        [(command, status, stderr)] = self.contexts(result)
        self.assertEqual((command, status), (failed, "2"))
        self.assertIn("syntax error", stderr)
        self.assertFalse((self.folder / "should-not-exist").exists())

    def test_show_works_without_python_or_ollama(self):
        (self.checkout / "ducky.py").unlink()
        failed = "printf '%s' 'error without trailing newline' >&2; false"
        result = self.run_shell(
            f"?? --show\n{failed}\n?? --show\n?? --unknown\n?? --show\n".encode()
        )
        self.assertIn(b"no failed command captured", result.stdout)
        self.assertIn(b"Usage: ?? [--show]", result.stderr)
        preview = f"Command: {failed}\nExit status: 1\nstderr:\nerror without trailing newline\n"
        self.assertEqual(result.stdout.decode().count(preview), 2)

    def test_stderr_arrives_before_command_exits(self):
        command = (
            b"printf '%s\n' ducky-live-marker >&2; "
            b"while [[ ! -e continue-test ]]; do sleep 0.05; done; false\n"
        )
        marker = threading.Event()
        with subprocess.Popen(
            self.command, cwd=self.folder, env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        ) as shell:
            def observe():
                for line in shell.stderr:
                    if line.rstrip() == b"ducky-live-marker":
                        marker.set()
                        break

            observer = threading.Thread(target=observe, daemon=True)
            observer.start()
            try:
                shell.stdin.write(command + b"exit 0\n")
                shell.stdin.flush()
                self.assertTrue(marker.wait(8), "stderr did not arrive while the command was running")
                self.assertIsNone(shell.poll())
                (self.folder / "continue-test").touch()
                self.assertEqual(shell.wait(timeout=8), 0)
            finally:
                if shell.poll() is None:
                    shell.kill()
                observer.join(timeout=2)
        self.assertEqual(list(self.capture_dir.iterdir()), [])

    def test_readme_demo_through_local_mock_server(self):
        shutil.copyfile(ROOT / "ducky.py", self.checkout / "ducky.py")
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                received.append((self.path, json.loads(body)))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"response":"Directory missing. Try: touch should-not-exist"}')

            def log_message(self, format, *args):
                pass

        try:
            server = HTTPServer(("127.0.0.1", 11434), Handler)
        except OSError as exc:
            self.skipTest(f"Cannot bind Ollama's loopback port for the mock server: {exc}")
        with server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = self.run_shell(b"cd /ducky-demo-nonexistent-directory\n??\n")
            finally:
                server.shutdown()
                thread.join()

        self.assertIn(b"Directory missing. Try: touch should-not-exist", result.stdout)
        self.assertFalse((self.folder / "should-not-exist").exists())
        [(path, payload)] = received
        self.assertEqual(path, "/api/generate")
        context = json.loads(payload["prompt"])
        self.assertEqual(context["command"], "cd /ducky-demo-nonexistent-directory")
        self.assertEqual(context["exit_status"], 1)
        self.assertIn("/ducky-demo-nonexistent-directory", context["stderr"])


if __name__ == "__main__":
    unittest.main()
