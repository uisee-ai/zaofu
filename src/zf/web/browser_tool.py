"""Minimal stdio MCP endpoint. All authority remains in the parent session."""

import json
import socket
import sys

TOOL = {
    "name": "board_step",
    "description": (
        "Operate one isolated issue board step. seed creates two synthetic tickets, "
        "filter selects 林 and 待处理, clear clicks the reset button, reload verifies persistence. "
        "Run these in order, once each. No arguments except op."
    ),
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["op"],
        "properties": {"op": {"type": "string", "enum": ["seed", "filter", "clear", "reload"]}},
    },
    "annotations": {"destructiveHint": False, "openWorldHint": False},
}


def process(method, params, address):
    if method == "initialize":
        return {
            "protocolVersion": params["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "zfboard", "version": "1.0"},
        }
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "ping":
        return {}
    if method != "tools/call" or params.get("name") != "board_step":
        raise ValueError("Unknown tool")
    args = params["arguments"]
    if set(args) != {"op"} or args["op"] not in TOOL["inputSchema"]["properties"]["op"]["enum"]:
        raise ValueError("Invalid action")
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(50)
        channel.connect(address)
        channel.sendall((args["op"] + "\n").encode())
        with channel.makefile("rb") as stream:
            result = json.loads(stream.readline(2048))
    return {
        "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
        "isError": not result.get("ok"),
    }


if __name__ == "__main__":
    if sys.argv[2:]:
        TOOL["inputSchema"]["properties"]["op"]["enum"] = sys.argv[2:]
        if sys.argv[2] == "step1":
            TOOL["description"] = "Confirmed static check. Call step1, step2, step3, step4 once each, in order."
        if sys.argv[2] == "create":
            TOOL["description"] = (
                "Use create to add one ticket, refresh to check persistence, edit to mark it done, "
                "then reload to check the change. Call once each in order with op only."
            )
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        try:
            reply["result"] = process(request["method"], request.get("params", {}), sys.argv[1])
        except (KeyError, ValueError, TypeError, OSError):
            reply["error"] = {"code": -32602, "message": "Invalid or expired board request"}
        print(json.dumps(reply), flush=True)
