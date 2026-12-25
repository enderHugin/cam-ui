# _iphone_falso.py
"""Un iPhone de mentira que hace «Duplicar pantalla» (AirPlay) hacia un UxPlay de verdad, para las pruebas:
el mismo saludo que un iPhone (claves, cifrado, reloj), vídeo H.264 cifrado que solo se manda cuando algo
cambia -- como hace iOS --, giros, y sonido (ALAC, o AAC-ELD, que es lo que manda un iPhone al duplicar). Lo único amañado: el sobre de la clave de Apple
(FairPlay) es uno fijo cuyo contenido ya se sabe."""
import os
import time
import socket
import struct
import base64
import hashlib
import plistlib
import threading
import subprocess

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_M = bytearray((i * 7 + 3) & 255 for i in range(164))
_M[:16] = bytes([0x46, 0x50, 0x4C, 0x59, 3, 1, 3, 0, 0, 0, 0, 0x98, 1, 0x8F, 0x1A, 0x9C])
KEYMSG, EKEY = bytes(_M), bytes((i * 5 + 1) & 255 for i in range(72))
AESKEY = bytes.fromhex("5df7aa72b289c6ffb293b239a5bc2292")
RAW = (serialization.Encoding.Raw, serialization.PublicFormat.Raw)
EPOCH = 2208988800
T0 = time.time() - 1000.0
# 480 muestras (12 ondas de 1102,5 Hz, estéreo) en AAC-ELD, hechas con libfdk-aac con la misma configuración
# que un iPhone (f8e85000): puestas una detrás de otra, un tono seguido
ELD = base64.b64decode(
    "gf///Ah9t1EQgGEIDZvlg444ClKAvbrp+CxL5GmfsXrRFuAIw84T4T9KiH3J25HaTyNEf4riWI6p2Nzd2r+F+/dld07NzVw2J5Dz0Nv9HXnp"
    "S1TQC1i5237GVJU2XUt3AiwA+EIUtLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0"
    "tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0"
    "tLS0tLS0tLS0tLS0tLS0tLSg")


def _sha(*a):
    return hashlib.sha512(b"".join(a)).digest()


def _ctr(key, iv):
    return Cipher(algorithms.AES(key), modes.CTR(iv)).encryptor()


def _ntp(t):
    return (int(t) << 32) | int((t % 1) * (1 << 32))


def h264(w, h, color, n=4, ffmpeg="ffmpeg"):
    """(sps, pps, [imagen]) de n imágenes de ese color con una franja blanca arriba a la izquierda."""
    out = subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                          "color=c={0}:s={1}x{2}:r=30,drawbox=0:0:{3}:{4}:white:t=fill,noise=alls=10:allf=t,"
                          "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p".format(
                              color, w, h, w // 2, h // 8),
                          "-frames:v", str(n), "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                          "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                          "-color_range", "tv", "-x264-params", "slices=1:sliced-threads=0:threads=1:aud=0", "-f", "h264", "-"],
                         capture_output=True, check=True).stdout
    nals = [x for x in out.replace(b"\0\0\0\1", b"\0\0\1").split(b"\0\0\1") if x]
    sps = next(x for x in nals if x[0] & 31 == 7)
    pps = next(x for x in nals if x[0] & 31 == 8)
    return sps, pps, [x for x in nals if x[0] & 31 in (1, 5)]


class IPhone:
    def __init__(self, port, name="iPhone de Prueba", host="127.0.0.1"):
        self.host, self.name, self.cseq = host, name, 0
        self.s = socket.create_connection((host, port), 5)
        self.s.settimeout(8)
        self.f = self.s.makefile("rb")
        self.lk = threading.Lock()
        self.alive, self.t0 = True, T0         # su reloj: desde que se encendió
        self.tim = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.tim.bind(("0.0.0.0", 0))
        threading.Thread(target=self._clock, daemon=True).start()
        self._hello()

    def now(self):
        return time.time() - self.t0

    def _clock(self):
        while self.alive:
            try:
                d, a = self.tim.recvfrom(256)
            except OSError:
                return
            t = struct.pack(">Q", _ntp(self.now() + EPOCH))
            try:
                self.tim.sendto(b"\x80\xd3\0\x07\0\0\0\0" + d[24:32] + t + t, a)
            except OSError:
                return

    def req(self, method, url, body=b"", ctype="application/octet-stream"):
        with self.lk:
            return self._req(method, url, body, ctype)

    def _req(self, method, url, body, ctype):
        self.cseq += 1
        self.s.sendall("{0} {1} RTSP/1.0\r\nCSeq: {2}\r\nUser-Agent: AirPlay/665.13.1\r\nContent-Type: {3}\r\n"
                       "Content-Length: {4}\r\n\r\n".format(method, url, self.cseq, ctype, len(body)).encode() + body)
        line = self.f.readline()
        assert b" 200 " in line, (method, url, line)
        n = 0
        while True:
            h = self.f.readline().strip()
            if not h:
                break
            if h.lower().startswith(b"content-length:"):
                n = int(h.split(b":")[1])
        return self.f.read(n)

    def plist(self, method, url, d):
        r = self.req(method, url, plistlib.dumps(d, fmt=plistlib.FMT_BINARY), "application/x-apple-binary-plist")
        return plistlib.loads(r) if r else {}

    def _hello(self):
        self.info = plistlib.loads(self.req("GET", "/info"))
        ed, x = Ed25519PrivateKey.generate(), X25519PrivateKey.generate()
        edp, xp = ed.public_key().public_bytes(*RAW), x.public_key().public_bytes(*RAW)
        self.req("POST", "/pair-setup", edp)
        r = self.req("POST", "/pair-verify", b"\1\0\0\0" + xp + edp)
        sec = x.exchange(X25519PublicKey.from_public_bytes(r[:32]))
        c = _ctr(_sha(b"Pair-Verify-AES-Key", sec)[:16], _sha(b"Pair-Verify-AES-IV", sec)[:16])
        c.update(bytes(64))
        self.req("POST", "/pair-verify", b"\0\0\0\0" + c.update(ed.sign(xp + r[:32])))
        self.req("POST", "/fp-setup", b"FPLY\3\1\1\0\0\0\0\4\2\0\1\xbb")     # (el de un iPhone; modo 1)
        self.req("POST", "/fp-setup", KEYMSG)
        self.key, self.iv = _sha(AESKEY, sec)[:16], os.urandom(16)
        self.url = "rtsp://{0}/1234".format(self.host)
        self.plist("SETUP", self.url, {
            "ekey": EKEY, "eiv": self.iv, "timingProtocol": "NTP", "timingPort": self.tim.getsockname()[1],
            "deviceID": "AA:BB:CC:DD:EE:01", "macAddress": "AA:BB:CC:DD:EE:01", "model": "iPhone14,5",
            "name": self.name, "osName": "iPhone OS", "osVersion": "18.1", "isScreenMirroringSession": True})
        self.req("RECORD", self.url)
        threading.Thread(target=self._feedback, daemon=True).start()

    def _feedback(self):
        """«Sigo aquí», cada dos segundos, como un iPhone (si no, UxPlay lo da por perdido)."""
        while self.alive:
            time.sleep(2)
            try:
                if self.alive:
                    self.req("POST", "/feedback")
            except (OSError, AssertionError, ValueError):
                return

    def video(self):
        cid = 123456789
        r = self.plist("SETUP", self.url, {"streams": [{"type": 110, "streamConnectionID": cid}]})
        self.v = socket.create_connection((self.host, r["streams"][0]["dataPort"]), 5)
        self.venc = _ctr(_sha("AirPlayStreamKey{0}".format(cid).encode(), self.key)[:16],
                         _sha("AirPlayStreamIV{0}".format(cid).encode(), self.key)[:16])

    def _pkt(self, kind, opt, body, w=0, h=0):
        hd = bytearray(128)
        struct.pack_into("<IBB", hd, 0, len(body), kind, opt)
        struct.pack_into("<Q", hd, 8, self.ts)
        for o in (16, 40, 56):
            struct.pack_into("<ff", hd, o, w, h)
        self.v.sendall(bytes(hd) + body)

    def show(self, w, h, color, n=4):
        """Lo que hay en la pantalla cambia (o gira): cabecera nueva y unas pocas imágenes. Nada más."""
        sps, pps, pics = h264(w, h, color, n)
        self.ts = _ntp(self.now())
        self._pkt(1, 0, b"\1" + sps[1:4] + b"\xff\xe1" + struct.pack(">H", len(sps)) + sps + b"\1" +
                  struct.pack(">H", len(pps)) + pps, w, h)
        for i, p in enumerate(pics):
            self._pkt(0, 0x10 if i == 0 else 0, self.venc.update(struct.pack(">I", len(p)) + p))
            time.sleep(1 / 30.0)
            self.ts = _ntp(self.now())

    def sound(self, seconds, hz=1000, amp=0.5, eld=False):
        import numpy as np
        c = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        c.bind(("0.0.0.0", 0))
        r = self.plist("SETUP", self.url, {"streams": [{
            "type": 96, "ct": 8 if eld else 2, "spf": 480 if eld else 352, "sr": 44100,
            "audioFormat": 0x1000000 if eld else 0x40000, "controlPort": c.getsockname()[1],
            "isMedia": True, "usingScreen": True, "latencyMin": 11025, "latencyMax": 88200}]})
        d = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        to = (self.host, r["streams"][0]["dataPort"])
        ctl = (self.host, r["streams"][0]["controlPort"])
        t0, spf = time.time(), 480 if eld else 352
        for k in range(int(seconds * 44100 / spf)):
            if k % 125 == 0:            # la hora que le toca a cada muestra, como un iPhone: una vez por segundo
                c.sendto(struct.pack(">BBHIQI", 0x80 if k else 0x90, 0xD4, 4, k * spf, _ntp(self.now() + EPOCH),
                                     k * spf + 7497), ctl)
            t = (np.arange(352) + k * 352) / 44100.0
            s = (np.sin(2 * np.pi * hz * t) * amp * 32767).astype(">i2")
            pcm = np.repeat(s, 2).astype(">i2").tobytes()
            # ALAC sin comprimir: 001 0000 | 12 ceros | 0 | 00 | 1 | muestras | 111
            bits = int.from_bytes(pcm, "big")
            nb = 23 + len(pcm) * 8 + 3
            v = (((0b0010000 << 16) | 1) << (len(pcm) * 8) | bits) << 3 | 7
            pay = ELD if eld else (v << (-nb % 8)).to_bytes((nb + 7) // 8, "big")
            m = len(pay) // 16 * 16
            e = Cipher(algorithms.AES(self.key), modes.CBC(self.iv)).encryptor()
            pay = e.update(pay[:m]) + pay[m:]
            d.sendto(struct.pack(">BBHII", 0x80, 0x60, k & 0xFFFF, k * spf, 0) + pay, to)
            time.sleep(max(0, t0 + (k + 1) * spf / 44100.0 - time.time()))

    def bye(self):
        """El iPhone deja de duplicar."""
        self.alive = False
        try:
            self.plist("TEARDOWN", self.url, {"streams": [{"type": 110}]})
            self.plist("TEARDOWN", self.url, {})
        except (OSError, AssertionError):
            pass
        for s in (getattr(self, "v", None), self.s, self.tim):
            if s is not None:
                s.close()
