"""MCP server that forwards tool calls to the Blender add-on over a local socket."""
import json
import os
import socket

from mcp.server.fastmcp import FastMCP

HOST = os.environ.get("BLENDER_HOST", "127.0.0.1")
PORT = int(os.environ.get("BLENDER_PORT", "9876"))

mcp = FastMCP("blender-claude-bridge")


def call_blender(cmd_type: str, params: dict | None = None) -> str:
    payload = json.dumps({"type": cmd_type, "params": params or {}}) + "\n"
    try:
        with socket.create_connection((HOST, PORT), timeout=10) as s:
            s.settimeout(70)
            s.sendall(payload.encode("utf-8"))
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
    except OSError as e:
        raise RuntimeError(
            f"Can't reach Blender at {HOST}:{PORT} ({e}). In Blender open the "
            "sidebar (N) > Claude tab and click 'Start Bridge'."
        )
    resp = json.loads(buf.decode("utf-8"))
    if resp.get("status") != "ok":
        raise RuntimeError(resp.get("message", "Unknown Blender error"))
    return json.dumps(resp["result"], indent=2)


@mcp.tool()
def get_scene_info() -> str:
    """List objects in the current Blender scene (name, type, transform)."""
    return call_blender("get_scene_info")


@mcp.tool()
def get_object_info(name: str) -> str:
    """Get details about one object: transform, materials, mesh stats."""
    return call_blender("get_object_info", {"name": name})


@mcp.tool()
def create_primitive(
    type: str = "cube",
    name: str | None = None,
    location: list[float] | None = None,
    size: float = 1.0,
) -> str:
    """Add a primitive: cube, sphere, cylinder, cone, plane, torus, monkey."""
    return call_blender(
        "create_primitive",
        {"type": type, "name": name, "location": location or [0, 0, 0], "size": size},
    )


@mcp.tool()
def transform_object(
    name: str,
    location: list[float] | None = None,
    rotation_euler: list[float] | None = None,
    scale: list[float] | None = None,
) -> str:
    """Move/rotate/scale an object. Rotation is in radians."""
    return call_blender(
        "transform_object",
        {"name": name, "location": location, "rotation_euler": rotation_euler, "scale": scale},
    )


@mcp.tool()
def delete_object(name: str) -> str:
    """Delete an object by name."""
    return call_blender("delete_object", {"name": name})


@mcp.tool()
def set_material_color(name: str, rgba: list[float]) -> str:
    """Give an object a new material with the color [r, g, b, a], each 0-1."""
    return call_blender("set_material_color", {"name": name, "rgba": rgba})


@mcp.tool()
def execute_blender_python(code: str) -> str:
    """Run arbitrary Python (bpy available) inside Blender. Use print() to return output.
    Powerful: only run code you are comfortable executing on this machine."""
    return call_blender("execute_python", {"code": code})


if __name__ == "__main__":
    mcp.run()
