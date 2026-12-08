"""Read the rule and proxy chain of this process's own HTTPS probes."""

import http.client
import ssl
import time

from engine import GEMINI, CHATGPT, PASS, live_api, read_config


def check(api, port, host, path, expected_group):
    connection = http.client.HTTPSConnection("127.0.0.1", port, timeout=10, context=ssl.create_default_context())
    connection.set_tunnel(host, 443)
    try:
        connection.connect()
        source_port = str(connection.sock.getsockname()[1])
        for _ in range(4):
            entries = api.request("/connections").get("connections") or []
            own = next((entry for entry in entries
                        if str(entry.get("metadata", {}).get("sourcePort")) == source_port
                        and entry["metadata"].get("host") == host), None)
            if own:
                break
            time.sleep(.15)
        if not own:
            raise RuntimeError(f"未能匹配自己的探测连接 {host}")
        status = "TLS OK"
        if path is not None:
            connection.request("HEAD", path, headers={"Host": host})
            status = f"HTTP {connection.getresponse().status}"
        chain = set(own.get("chains", []))
        service_groups = chain & {GEMINI.group, CHATGPT.group}
        expected = {expected_group} if expected_group else set()
        if service_groups != expected:
            raise RuntimeError(f"{host} 分流不匹配：{service_groups}，预期：{expected}")
        print(host, status, expected_group or "原有分流")
    finally:
        connection.close()


if __name__ == "__main__":
    config = read_config()
    api = live_api(config)
    runtime = api.request("/configs")
    gemini = api.group(GEMINI.group)["now"]
    chatgpt = api.group(CHATGPT.group)["now"]
    print("TUN", runtime.get("tun", {}).get("enable"), "Gemini", gemini, "ChatGPT", chatgpt)
    port = runtime["mixed-port"]
    print("Checking new connections:")
    for host, path, group, selected in (
        ("www.gstatic.com", "/generate_204", GEMINI.group, gemini),
        ("daily-cloudcode-pa.googleapis.com", "/", GEMINI.group, gemini),
        ("chatgpt.com", "/", CHATGPT.group, chatgpt),
        ("codex-cloud-environments.chatgpt.com", None, CHATGPT.group, chatgpt),
        ("api.openai.com", None, CHATGPT.group, chatgpt),
    ):
        check(api, port, host, path, group if selected != PASS else None)
