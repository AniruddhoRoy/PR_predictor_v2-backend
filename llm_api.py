import http.client
import json
from urllib.parse import urlsplit

from fastapi import HTTPException

GEMINI_SERVER_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


def generate_text(llm, message):
    url = urlsplit(llm["server_url"])
    connection_type = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    connection = connection_type(url.hostname, port=url.port, timeout=30)
    headers = {"Content-Type": "application/json"}
    if llm["api_key"]:
        headers["Authorization"] = "Bearer " + llm["api_key"]
    body = json.dumps({"model": llm["model"], "messages": [{"role": "user", "content": message}]}).encode("utf-8")
    try:
        connection.request("POST", url.path.rstrip("/") + "/chat/completions", body=body, headers=headers)
        response = connection.getresponse()
        payload = response.read()
        if response.status != 200:
            raise HTTPException(502, "Model provider rejected the request")
        content = json.loads(payload)["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise HTTPException(502, "Model provider returned no text")
        return content
    except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError):
        raise HTTPException(502, "Model request failed")
    finally:
        connection.close()
