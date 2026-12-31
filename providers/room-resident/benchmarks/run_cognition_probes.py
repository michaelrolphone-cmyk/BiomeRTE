"""Read synthetic requests from stdin. Local LM Studio only. No execution of any generated decision."""
import json
from pathlib import Path
import sys
import time
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request

class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Local inference endpoint redirected")


local = build_opener(ProxyHandler({}), LocalOnly())
headers = {"Content-Type":"application/json"}
token = Path.home()/".local/share/biome-lmstudio/api-token"
if token.is_file():
    headers["Authorization"] = "Bearer " + token.read_text().strip()


def call(path, data=None):
    request = Request("http://127.0.0.1:1234"+path, headers=headers, data=data)
    with local.open(request) as reply:
        return json.load(reply)


def decide(body):
    """One proposal, with no bridge, dispatch, or start of unloaded weights."""
    loaded = [i["id"] for m in call("/api/v1/models")["models"]
              for i in m.get("loaded_instances", []) if body["model"] in (m.get("key"), i["id"])]
    if len(loaded) != 1:
        raise RuntimeError("Expected one loaded local Quinn instance")
    start = time.monotonic()
    response = call("/v1/chat/completions", json.dumps(dict(body, model=loaded[0])).encode())
    choice = response["choices"][0]
    raw = choice["message"]["content"].split("</think>")[-1].strip()
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = {}
    if not isinstance(answer, dict):
        answer = {}
    return dict(model=response.get("model"), seconds=round(time.monotonic()-start, 2),
                usage=response.get("usage"), finish=choice.get("finish_reason"), decoded=bool(answer),
                edit=answer.get("novaGoal"), operation=answer.get("operation"))


def run(cases):
    for name, body in cases.items():
        print(json.dumps(dict(case=name, **decide(body))), flush=True)


if __name__ == "__main__":
    run(json.load(sys.stdin))
