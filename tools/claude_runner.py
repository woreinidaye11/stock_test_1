"""Run the signed-in local Claude Code CLI with only public web search."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


class Unavailable(Exception):
    """A user-safe failure. CLI errors can contain local paths or credentials."""


def executable():
    # Avoid cmd.exe and PowerShell wrappers. Prompts only ever go to stdin.
    if os.name == "nt":
        path = shutil.which("claude.exe")
        shim = shutil.which("claude.cmd")
        if not path and shim:
            native = Path(shim).parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
            if native.is_file():
                path = str(native)
    else:
        path = shutil.which("claude")
    if not path:
        raise Unavailable("未找到 Claude Code，请检查本机安装。")
    return path


def environment():
    # Use the installed login, never silently switch to an API key or custom gateway.
    return {k: v for k, v in os.environ.items()
            if not k.upper().startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_", "CLAUDE_CODE_OAUTH_"))}


def generate(prompt, timeout=240):
    args = [executable(), "-p", "--safe-mode", "--no-session-persistence",
            "--strict-mcp-config", "--permission-mode", "dontAsk",
            "--tools", "WebSearch", "--allowedTools", "WebSearch", "--output-format", "json"]
    env = environment()
    try:
        with tempfile.TemporaryDirectory(prefix="kantu-report-") as folder:
            proc = subprocess.run(args, input=prompt.encode("utf-8"), capture_output=True,
                                  timeout=timeout, env=env, cwd=folder,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        result = json.loads(proc.stdout)
    except subprocess.TimeoutExpired:
        raise Unavailable("Claude 超时，本轮未生成。") from None
    except (OSError, ValueError):
        raise Unavailable("Claude 未返回有效结果，请检查本机安装和登录。") from None
    if (proc.returncode or not isinstance(result, dict) or result.get("is_error")
            or result.get("subtype") != "success" or not isinstance(result.get("result"), str)
            or not result["result"].strip()):
        raise Unavailable("Claude 本轮运行失败，请检查登录、网络或可用额度。")
    return result["result"].strip()
