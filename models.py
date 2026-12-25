"""Script-writing models: Claude, Codex, a local model, or a free online one.

Every provider takes (model, system, prompt, key) and returns (text, usage). A local or online
model is named "Service: model".
"""
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import urllib.error
import urllib.request

LOCAL = {"Ollama": "http://127.0.0.1:11434/v1", "LM Studio": "http://127.0.0.1:1234/v1"}
# Free services that share one API: where to call, and where to get a key.
ONLINE = {
    "OpenRouter": ("https://openrouter.ai/api/v1", "https://openrouter.ai/keys"),
    "Groq": ("https://api.groq.com/openai/v1", "https://console.groq.com/keys"),
    "Google Gemini": ("https://generativelanguage.googleapis.com/v1beta/openai",
                      "https://aistudio.google.com/apikey"),
    "Mistral": ("https://api.mistral.ai/v1", "https://console.mistral.ai/api-keys"),
    "Cerebras": ("https://api.cerebras.ai/v1", "https://cloud.cerebras.ai"),
}
NOT_FOR_TEXT = re.compile(
    r"whisper|tts|embed|guard|safeguard|image|imagen|veo|lyria|audio|ocr|moderation|transcri|orpheus"
    r"|robotics|live|voxtral|aqa", re.I)
# The ChatGPT app includes the Codex command.
CHATGPT_CODEX = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"

running = set()  # child processes, for stop()


class Problem(Exception):
    """An error message for the user."""


def stop():
    """Stop every running child and whatever it started, such as the voice engine."""
    for process in list(running):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # it just ended


def run(command, timeout, text=None, **options):
    """Like subprocess.run, but stop() can end it."""
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, start_new_session=True,
                          **options) as process:
        running.add(process)
        try:
            out, err = process.communicate(text, timeout=timeout)
        except subprocess.TimeoutExpired:
            stop()
            raise
        finally:
            running.discard(process)
    return process.returncode, out, err


def run_cli(name, command, prompt):
    """Run a command-line model in an empty folder, so it has no project files to read."""
    with tempfile.TemporaryDirectory() as empty:
        try:
            return run(command, 300, prompt, cwd=empty)
        except subprocess.TimeoutExpired:
            raise Problem(f"{name} took over 5 minutes. Try again.") from None


def usage(input, output, cached=0, cost=None):
    return {"input": input or 0, "output": output or 0, "cached": cached or 0, "cost": cost}


# ---------- Claude ----------

def claude(model, system, prompt, key):
    # No setting sources: user settings can point claude at a gateway that is not running.
    code, out, err = run_cli("Claude", [
        "claude", "-p", "--model", model, "--effort", "low", "--system-prompt", system,
        "--tools", "", "--setting-sources", "", "--safe-mode", "--strict-mcp-config",
        "--no-session-persistence", "--output-format", "json"], prompt)
    try:
        reply = json.loads(out)
    except ValueError:
        raise Problem(f"Claude did not answer: {(err or out)[-400:]}") from None
    if code or reply.get("is_error"):
        raise Problem(f"Claude error: {reply.get('result')}")
    used = reply["usage"]
    cached = used.get("cache_read_input_tokens") or 0
    new = (used.get("input_tokens") or 0) + (used.get("cache_creation_input_tokens") or 0)
    return reply["result"], usage(new + cached, used.get("output_tokens"), cached,
                                  reply.get("total_cost_usd"))


# ---------- Codex ----------

def codex_path():
    return shutil.which("codex") or shutil.which(CHATGPT_CODEX)


def codex_models():
    try:
        out = subprocess.run([codex_path(), "debug", "models"], capture_output=True, text=True,
                             timeout=20).stdout
        return [m["slug"] for m in json.loads(out)["models"] if m["visibility"] == "list"]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return []


def codex(model, system, prompt, key):
    code, out, err = run_cli("Codex", [
        codex_path(), "exec", "--json", "--sandbox", "read-only", "--skip-git-repo-check",
        "--ephemeral", "--ignore-user-config", "--ignore-rules", "--disable", "shell_tool",
        "--disable", "apps", "--disable", "plugins", "--web-search", "disabled",
        "--no-subagents", "--effort", "low", "-m", model, "-"], f"{system}\n\n{prompt}")
    text, used, problem = "", {}, ""
    for line in out.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("item", {})
        if item.get("type") == "agent_message":
            text = item["text"]
        used = event.get("usage") or used
        problem = event.get("message") or (event.get("error") or {}).get("message") or problem
    if code or not text:
        raise Problem(f"Codex error: {(problem or err)[-400:]}")
    return text, usage(used.get("input_tokens"), used.get("output_tokens"),
                       used.get("cached_input_tokens"))


# ---------- Local and free online models, which share one API ----------

def fetch(url, body=None, key=None, timeout=600):
    # Groq refuses Python's default client name.
    headers = {"Content-Type": "application/json", "User-Agent": "LessonVideoMaker"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(url, json.dumps(body).encode() if body else None, headers)
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return json.load(reply)


def explain(name, error):
    """Turn a failed request into a Problem."""
    if not isinstance(error, urllib.error.HTTPError):
        return Problem(f"{name} did not answer: {error}")
    detail = error.read().decode(errors="replace")[:300]
    if error.code in (401, 403) or "api key" in detail.lower():
        return Problem(f"{name}: The key was not accepted.")
    if error.code == 429:
        return Problem(f"{name}: The free limit is used up for now. Wait, or pick another model.")
    return Problem(f"{name}: error {error.code}. {detail}")


def chat(name, base, model, system, prompt, key=None):
    try:
        reply = fetch(f"{base}/chat/completions", {"model": model, "messages": [
            {"role": "system", "content": system}, {"role": "user", "content": prompt}]}, key)
        text = reply["choices"][0]["message"]["content"]
    except (OSError, ValueError) as error:
        raise explain(name, error) from None
    except (KeyError, IndexError):
        raise Problem(f"{name} sent no answer: {str(reply)[:300]}") from None
    used = reply.get("usage") or {}
    return text or "", usage(used.get("prompt_tokens"), used.get("completion_tokens"),
                             (used.get("prompt_tokens_details") or {}).get("cached_tokens"))


def local_models():
    found = []
    for name, base in LOCAL.items():
        try:
            found += [f"{name}: {m['id']}" for m in fetch(f"{base}/models", timeout=2)["data"]]
        except (OSError, ValueError, KeyError, TypeError):
            pass  # not running
    return found


def local(model, system, prompt, key):
    name, _, model = model.partition(": ")
    return chat(name, LOCAL[name], model, system, prompt)


def is_free(service, model):
    # OpenRouter also sells models, and marks the free ones. The others limit the whole account.
    return service != "OpenRouter" or model.endswith(":free")


def online_models(service, key):
    if not key and service != "OpenRouter":  # OpenRouter's list is public
        return []
    try:
        names = [m["id"].removeprefix("models/")
                 for m in fetch(f"{ONLINE[service][0]}/models", key=key, timeout=15)["data"]
                 if (m.get("context_length") or 32000) >= 32000]
    except (OSError, ValueError, KeyError) as error:
        raise explain(service, error) from None
    return [f"{service}: {name}" for name in dict.fromkeys(names)
            if is_free(service, name) and not NOT_FOR_TEXT.search(name)]


def online(model, system, prompt, key):
    service, _, model = model.partition(": ")
    if service not in ONLINE or not is_free(service, model):
        raise Problem("Only free models can be used here.")
    if not key:
        raise Problem(f"Paste your free {service} key first.")
    return chat(service, ONLINE[service][0], model, system, prompt, key)


PROVIDERS = {"claude": claude, "codex": codex, "local": local, "online": online}


def list_models(provider, service="", key=""):
    """Returns the models to choose from, and what to do when there are none."""
    if provider == "claude":
        ready = shutil.which("claude")
        return ["sonnet", "opus", "haiku"] if ready else [], "Install Claude Code and sign in."
    if provider == "codex":
        return codex_models() if codex_path() else [], "Install the ChatGPT app and sign in."
    if provider == "local":
        return local_models(), "Start Ollama or LM Studio with a model, then press Refresh."
    return online_models(service, key), f"Paste your free {service} key to see its models."


def write(provider, model, system, prompt, key=None):
    """One call. Returns (script, usage)."""
    if provider not in PROVIDERS or not model:
        raise Problem("Choose a model first.")
    text, used = PROVIDERS[provider](model, system, prompt, key)
    return clean(text), used


def clean(text):
    """Keep only the code: drop a local model's thinking and any markdown around the script."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    block = re.search(r"^```\w*\n(.*?)^```", text, flags=re.S | re.M)
    return (block.group(1) if block else text).strip("\n")
