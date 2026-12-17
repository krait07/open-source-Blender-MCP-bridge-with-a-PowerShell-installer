bl_info = {
    "name": "Claude Bridge (MCP)",
    "author": "Open source contributors",
    "version": (0, 1, 0),
    "blender": (3, 6, 0),
    "location": "View3D > Sidebar > Claude",
    "description": "Local socket server that lets an MCP server control Blender",
    "category": "Interface",
}

import bpy
import io
import json
import queue
import socket
import threading
import traceback
from contextlib import redirect_stdout

HOST = "127.0.0.1"
PORT = 9876

_jobs = queue.Queue()
_server = None


# ---------- command handlers (always run on Blender's main thread) ----------

def _obj_summary(o):
    return {
        "name": o.name,
        "type": o.type,
        "location": [round(v, 4) for v in o.location],
        "rotation_euler": [round(v, 4) for v in o.rotation_euler],
        "scale": [round(v, 4) for v in o.scale],
        "visible": o.visible_get(),
    }


def get_scene_info(_p):
    scene = bpy.context.scene
    return {
        "scene": scene.name,
        "frame_current": scene.frame_current,
        "object_count": len(scene.objects),
        "objects": [_obj_summary(o) for o in list(scene.objects)[:200]],
    }


def get_object_info(p):
    o = bpy.data.objects.get(p["name"])
    if o is None:
        raise ValueError(f"Object not found: {p['name']}")
    info = _obj_summary(o)
    info["materials"] = [s.material.name for s in o.material_slots if s.material]
    if o.type == "MESH":
        info["vertices"] = len(o.data.vertices)
        info["faces"] = len(o.data.polygons)
    return info


def create_primitive(p):
    kind = p.get("type", "cube").lower()
    loc = tuple(p.get("location", [0, 0, 0]))
    size = float(p.get("size", 1.0))
    ops = {
        "cube": lambda: bpy.ops.mesh.primitive_cube_add(size=size, location=loc),
        "sphere": lambda: bpy.ops.mesh.primitive_uv_sphere_add(radius=size / 2, location=loc),
        "cylinder": lambda: bpy.ops.mesh.primitive_cylinder_add(radius=size / 2, depth=size, location=loc),
        "cone": lambda: bpy.ops.mesh.primitive_cone_add(radius1=size / 2, depth=size, location=loc),
        "plane": lambda: bpy.ops.mesh.primitive_plane_add(size=size, location=loc),
        "torus": lambda: bpy.ops.mesh.primitive_torus_add(location=loc),
        "monkey": lambda: bpy.ops.mesh.primitive_monkey_add(size=size, location=loc),
    }
    if kind not in ops:
        raise ValueError(f"Unknown primitive '{kind}'. Options: {', '.join(ops)}")
    ops[kind]()
    obj = bpy.context.active_object
    if p.get("name"):
        obj.name = p["name"]
    return _obj_summary(obj)


def transform_object(p):
    o = bpy.data.objects.get(p["name"])
    if o is None:
        raise ValueError(f"Object not found: {p['name']}")
    if p.get("location") is not None:
        o.location = p["location"]
    if p.get("rotation_euler") is not None:
        o.rotation_euler = p["rotation_euler"]
    if p.get("scale") is not None:
        o.scale = p["scale"]
    return _obj_summary(o)


def delete_object(p):
    o = bpy.data.objects.get(p["name"])
    if o is None:
        raise ValueError(f"Object not found: {p['name']}")
    bpy.data.objects.remove(o, do_unlink=True)
    return {"deleted": p["name"]}


def set_material_color(p):
    o = bpy.data.objects.get(p["name"])
    if o is None or o.type not in {"MESH", "CURVE", "SURFACE", "META", "FONT"}:
        raise ValueError("Object not found or cannot hold a material")
    mat = bpy.data.materials.new(name=f"{p['name']}_mat")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = tuple(p["rgba"])
    mat.diffuse_color = tuple(p["rgba"])
    o.data.materials.clear()
    o.data.materials.append(mat)
    return {"object": o.name, "material": mat.name}


def execute_python(p):
    buf = io.StringIO()
    scope = {"bpy": bpy, "__name__": "__claude_bridge__"}
    with redirect_stdout(buf):
        exec(p["code"], scope)
    return {"stdout": buf.getvalue()}


HANDLERS = {
    "get_scene_info": get_scene_info,
    "get_object_info": get_object_info,
    "create_primitive": create_primitive,
    "transform_object": transform_object,
    "delete_object": delete_object,
    "set_material_color": set_material_color,
    "execute_python": execute_python,
}


# ---------- main-thread pump ----------

def _pump():
    try:
        while True:
            job = _jobs.get_nowait()
            req, done, out = job
            try:
                fn = HANDLERS.get(req.get("type"))
                if fn is None:
                    raise ValueError(f"Unknown command: {req.get('type')}")
                out["resp"] = {"status": "ok", "result": fn(req.get("params") or {})}
            except Exception as e:  # noqa
                out["resp"] = {"status": "error", "message": f"{e}\n{traceback.format_exc()}"}
            done.set()
    except queue.Empty:
        pass
    return 0.05  # run again in 50 ms


# ---------- socket server ----------

class BridgeServer:
    def __init__(self, host, port):
        self.host, self.port = host, port
        self.running = False
        self.sock = None

    def start(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((self.host, self.port))
        self.sock.listen(5)
        self.sock.settimeout(1.0)
        self.running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        if not bpy.app.timers.is_registered(_pump):
            bpy.app.timers.register(_pump, persistent=True)

    def stop(self):
        self.running = False
        try:
            self.sock.close()
        except Exception:
            pass
        if bpy.app.timers.is_registered(_pump):
            bpy.app.timers.unregister(_pump)

    def _accept_loop(self):
        while self.running:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        conn.settimeout(None)
        buf = b""
        with conn:
            while self.running:
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    return
                if not chunk:
                    return
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    try:
                        req = json.loads(line.decode("utf-8"))
                    except json.JSONDecodeError as e:
                        resp = {"status": "error", "message": f"Bad JSON: {e}"}
                    else:
                        done, out = threading.Event(), {}
                        _jobs.put((req, done, out))
                        if done.wait(timeout=60):
                            resp = out["resp"]
                        else:
                            resp = {"status": "error", "message": "Timed out waiting for Blender"}
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))


# ---------- UI ----------

class CLAUDE_OT_start(bpy.types.Operator):
    bl_idname = "claude.start_bridge"
    bl_label = "Start Bridge"

    def execute(self, context):
        global _server
        if _server is None or not _server.running:
            _server = BridgeServer(HOST, context.scene.claude_bridge_port)
            try:
                _server.start()
            except OSError as e:
                self.report({"ERROR"}, f"Could not start: {e}")
                _server = None
                return {"CANCELLED"}
        return {"FINISHED"}


class CLAUDE_OT_stop(bpy.types.Operator):
    bl_idname = "claude.stop_bridge"
    bl_label = "Stop Bridge"

    def execute(self, context):
        global _server
        if _server:
            _server.stop()
            _server = None
        return {"FINISHED"}


class CLAUDE_PT_panel(bpy.types.Panel):
    bl_label = "Claude Bridge"
    bl_idname = "CLAUDE_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Claude"

    def draw(self, context):
        col = self.layout.column()
        col.prop(context.scene, "claude_bridge_port")
        if _server and _server.running:
            col.label(text=f"Listening on {HOST}:{_server.port}", icon="CHECKMARK")
            col.operator("claude.stop_bridge", icon="PAUSE")
        else:
            col.operator("claude.start_bridge", icon="PLAY")


classes = (CLAUDE_OT_start, CLAUDE_OT_stop, CLAUDE_PT_panel)


def register():
    bpy.types.Scene.claude_bridge_port = bpy.props.IntProperty(
        name="Port", default=PORT, min=1024, max=65535
    )
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    global _server
    if _server:
        _server.stop()
        _server = None
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
    del bpy.types.Scene.claude_bridge_port


if __name__ == "__main__":
    register()
