# _fake_v4l2.py
"""Cámaras V4L2 de mentira para las pruebas de la versión de Linux (pack 67): aquí no hay /dev/video*
ni webcams. Se crean archivos «video0», «video1»... en una carpeta y se contesta a los ioctl de
camui (_v4l2_ioctl) como lo haría el driver uvcvideo de una webcam de verdad (los datos de abajo son
los de una «HP Truevision HD» y una «USB 2.0 Camera» corriente: v4l2-ctl --all / --list-formats-ext).
Así lo que se prueba es el código de verdad que enumera cámaras, nombres y modos; las estructuras
se comprueban aparte contra las cabeceras del kernel (unit_linux_devices)."""
import os
import struct

CAP_VIDEO, CAP_META, CAP_STREAMING, CAP_DEVICE_CAPS = 0x1, 0x00800000, 0x04000000, 0x80000000
EXT_PIX = 0x00200000


def fourcc(s):
    return struct.unpack("<I", s.encode("latin-1"))[0]


# una webcam de portátil: MJPEG y YUYV con tamaños fijos (discretos), y su nodo de metadatos
HP = {"card": "HP Truevision HD: HP Truevision", "bus": "usb-0000:00:14.0-5", "driver": "uvcvideo",
      "formats": [("MJPG", [(1280, 720, [30]), (640, 480, [30, 15]), (320, 240, [30])]),
                  ("YUYV", [(1280, 720, [10]), (640, 480, [30, 15])])]}
HP_META = {"card": "HP Truevision HD: HP Truevision", "bus": "usb-0000:00:14.0-5", "driver": "uvcvideo",
           "meta": True, "formats": []}
# una cámara USB cualquiera, por pasos (tamaños y fps en rango)
USB = {"card": "USB 2.0 Camera: USB 2.0 Camera", "driver": "uvcvideo",
       "formats": [("MJPG", "step")], "step": (160, 1920, 8, 120, 1080, 8), "ival": (1, 30, 1, 5)}


class FakeV4L2:
    def __init__(self, folder, nodes):
        """nodes: {"video0": HP, "video1": HP_META, ...} (bus: el puerto USB)."""
        self.folder, self.nodes = folder, nodes
        os.makedirs(folder, exist_ok=True)
        for n in nodes:
            open(os.path.join(folder, n), "w").close()
        self.calls = []

    def install(self, camui):
        camui.V4L2_DEV_DIR = self.folder
        camui._v4l2_ioctl = self.ioctl
        self.V = camui._v4l2()

    def ioctl(self, fd, req, st):
        path = os.readlink("/proc/self/fd/%d" % fd)
        dev = self.nodes.get(os.path.basename(path))
        if dev is None and os.path.exists(path + ".json"):
            # (un nodo creado desde fuera, p. ej. por un «modprobe v4l2loopback» de mentira)
            import json
            with open(path + ".json") as f:
                dev = json.load(f)
        if dev is None:
            return False
        V = self.V
        self.calls.append((os.path.basename(path), req))
        if req == V["QUERYCAP"]:
            for f, txt in (("card", dev["card"]), ("bus_info", dev.get("bus", "")),
                           ("driver", dev["driver"])):
                b = txt.encode()[:31]
                getattr(st, f)[:len(b)] = list(b)
            st.capabilities = CAP_VIDEO | CAP_META | CAP_STREAMING | EXT_PIX | CAP_DEVICE_CAPS
            st.device_caps = (CAP_META if dev.get("meta") else CAP_VIDEO) | CAP_STREAMING | EXT_PIX
            if dev.get("loopback"):
                # v4l2loopback con exclusive_caps=1: solo «salida» hasta que alguien le manda
                # imagen; entonces, también «captura»
                st.device_caps = (CAP_VIDEO if dev.get("streaming") else 0) | 0x2 | CAP_STREAMING
                st.capabilities = st.device_caps | CAP_DEVICE_CAPS
            return True
        if req == V["ENUM_FMT"]:
            if dev.get("meta") or st.type != 1 or st.index >= len(dev.get("formats", [])):
                return False
            st.pixelformat = fourcc(dev["formats"][st.index][0])
            return True
        fmts = dict((fourcc(f), sz) for f, sz in dev["formats"])
        if req == V["ENUM_FRAMESIZES"]:
            sizes = fmts.get(st.pixel_format)
            if sizes is None:
                return False
            if sizes == "step":
                if st.index:
                    return False
                st.type = 3                                # V4L2_FRMSIZE_TYPE_STEPWISE
                st.u[:6] = list(dev["step"])
                return True
            if st.index >= len(sizes):
                return False
            st.type = 1
            st.u[0], st.u[1] = sizes[st.index][0], sizes[st.index][1]
            return True
        if req == V["ENUM_FRAMEINTERVALS"]:
            sizes = fmts.get(st.pixel_format)
            if sizes is None:
                return False
            if sizes == "step":
                if st.index:
                    return False
                st.type = 3                                # V4L2_FRMIVAL_TYPE_STEPWISE
                a, b, c, d = dev["ival"]                   # mín 1/30 s, máx 1/5 s
                st.u[:6] = [a, b, c, d, 1, 30]
                return True
            for (w, h, fpss) in sizes:
                if (w, h) == (st.width, st.height):
                    if st.index >= len(fpss):
                        return False
                    st.type = 1
                    st.u[0], st.u[1] = 1, fpss[st.index]
                    return True
            return False
        return False
