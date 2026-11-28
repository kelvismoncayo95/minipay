"""Motor para grabar el video de un recorrido: varias pantallas de teléfono en Edge, cada una con su sesión.

Solo usa la biblioteca estándar de Python y Edge (por el protocolo de depuración, CDP). El guion de cada
proyecto (qué botones se tocan y qué subtítulo va en cada paso) está en `grabar.py`; acá está lo común:
abrir los teléfonos, sacar fotos cada medio segundo, acelerar las esperas largas y armar el MP4 dentro de
Edge con `componer_video.html` (canvas + MediaRecorder). No hace falta ffmpeg.
"""
import base64
import http.server
import json
import os
import random
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
AQUI = os.path.dirname(os.path.abspath(__file__))


class WebSocket:
    """Cliente WebSocket mínimo (lo justo para hablar con CDP)."""

    def __init__(self, url: str):
        host_port, _, ruta = url.removeprefix("ws://").partition("/")
        host, _, puerto = host_port.partition(":")
        self.sock = socket.create_connection((host, int(puerto)), timeout=30)
        clave = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((
            f"GET /{ruta} HTTP/1.1\r\nHost: {host_port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {clave}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        respuesta = b""
        while b"\r\n\r\n" not in respuesta:
            respuesta += self.sock.recv(4096)
        if b" 101 " not in respuesta.split(b"\r\n")[0]:
            raise RuntimeError(f"El WebSocket no se abrió: {respuesta[:200]!r}")

    def _leer(self, n: int) -> bytes:
        datos = b""
        while len(datos) < n:
            trozo = self.sock.recv(n - len(datos))
            if not trozo:
                raise ConnectionError("conexión cerrada")
            datos += trozo
        return datos

    def enviar(self, texto: str) -> None:
        carga = texto.encode()
        n = len(carga)
        cabecera = b"\x81" + (bytes([0x80 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n) if n < 65536
                              else b"\xff" + struct.pack(">Q", n))
        mascara = os.urandom(4)
        self.sock.sendall(cabecera + mascara + bytes(b ^ mascara[i % 4] for i, b in enumerate(carga)))

    def recibir(self, espera: float) -> str | None:
        self.sock.settimeout(espera)
        try:
            partes = b""
            while True:
                b1, b2 = self._leer(2)
                n = b2 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._leer(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._leer(8))[0]
                carga = self._leer(n)
                opcode = b1 & 0x0F
                if opcode == 0x8:
                    raise ConnectionError("Edge cerró la conexión")
                if opcode == 0x9:
                    continue
                partes += carga
                if b1 & 0x80:
                    return partes.decode()
        except socket.timeout:
            return None


class Navegador:
    """CDP con varias pestañas a la vez (sesiones «flatten» sobre una sola conexión)."""

    def __init__(self, ws: WebSocket):
        self.ws, self.n = ws, 0

    def llamar(self, metodo: str, sesion: str | None = None, **params):
        self.n += 1
        mi_id = self.n
        msg = {"id": mi_id, "method": metodo, "params": params}
        if sesion:
            msg["sessionId"] = sesion
        self.ws.enviar(json.dumps(msg))
        limite = time.time() + 120
        while time.time() < limite:
            texto = self.ws.recibir(5)
            if texto is None:
                continue
            r = json.loads(texto)
            if r.get("id") == mi_id:
                if "error" in r:
                    raise RuntimeError(f"{metodo}: {r['error']}")
                return r.get("result", {})
        raise TimeoutError(metodo)

    def js(self, sesion: str, expresion: str):
        r = self.llamar("Runtime.evaluate", sesion, expression=expresion, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")


# Ayudas que se inyectan en cada pestaña: buscar y tocar botones por su texto, como lo haría una persona.
AYUDAS = r"""
window.__boton = (texto, raiz) => [...(raiz || document).querySelectorAll('button')]
  .find(b => b.textContent.trim().startsWith(texto) && b.offsetParent !== null);
window.__tocar = (texto, raiz) => { const b = window.__boton(texto, raiz); if (!b || b.disabled) return false; b.scrollIntoView({block: 'center'}); b.click(); return true; };
window.__hay = (texto, raiz) => { const b = window.__boton(texto, raiz); return !!b && !b.disabled; };
window.__elegir = (selector, indice) => { const s = document.querySelector(selector); if (!s || s.disabled || s.options.length <= indice) return null;
  s.selectedIndex = indice; s.dispatchEvent(new Event('change', {bubbles: true})); return s.value; };
"""


class Grabadora:
    def __init__(self, salida: str, ancho: int = 390, alto: int = 780):
        self.salida, self.ancho, self.alto = salida, ancho, alto
        os.makedirs(salida, exist_ok=True)
        self.puerto = random.randint(9300, 9899)
        self.perfil = tempfile.mkdtemp(prefix="edge-video-")
        self.fotos = tempfile.mkdtemp(prefix="cuadros-")
        self.telefonos: list[tuple[str, str]] = []   # (etiqueta, sesión)
        self.cuadros: list[dict] = []
        self.paso = ""
        self._ultimo = 0.0
        self.edge = subprocess.Popen([
            EDGE, "--headless=new", "--disable-gpu", "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
            "--ignore-gpu-blocklist", "--hide-scrollbars", "--no-first-run",
            "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows", f"--user-data-dir={self.perfil}",
            f"--remote-debugging-port={self.puerto}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        url = None
        for _ in range(60):
            try:
                url = json.load(urllib.request.urlopen(f"http://127.0.0.1:{self.puerto}/json/version", timeout=2))["webSocketDebuggerUrl"]
                break
            except Exception:
                time.sleep(0.5)
        if not url:
            self.cerrar()
            raise RuntimeError("No se pudo conectar con Edge")
        self.nav = Navegador(WebSocket(url))

    # ---- teléfonos
    def telefono(self, etiqueta: str, url: str, antes_js: str = "") -> str:
        """Abre un teléfono con su propio almacenamiento (cookies, localStorage) y devuelve su sesión CDP."""
        nav = self.nav
        contexto = nav.llamar("Target.createBrowserContext")["browserContextId"]
        destino = nav.llamar("Target.createTarget", url="about:blank", browserContextId=contexto)["targetId"]
        s = nav.llamar("Target.attachToTarget", targetId=destino, flatten=True)["sessionId"]
        for dominio in ("Page", "Runtime"):
            nav.llamar(f"{dominio}.enable", s)
        nav.llamar("Emulation.setDeviceMetricsOverride", s, width=self.ancho, height=self.alto, deviceScaleFactor=1, mobile=True)
        nav.llamar("Emulation.setFocusEmulationEnabled", s, enabled=True)
        nav.llamar("Page.addScriptToEvaluateOnNewDocument", s, source=antes_js + AYUDAS)
        nav.llamar("Page.navigate", s, url=url)
        self.telefonos.append((etiqueta, s))
        return s

    def js(self, s: str, expresion: str):
        return self.nav.js(s, expresion)

    # ---- grabación
    def foto(self, cada: float = 0.5):
        espera = self._ultimo + cada - time.time()
        if espera > 0:
            time.sleep(espera)
        self._ultimo = time.time()
        archivos = []
        for i, (_, s) in enumerate(self.telefonos):
            datos = self.nav.llamar("Page.captureScreenshot", s, format="jpeg", quality=80)["data"]
            nombre = f"{len(self.cuadros):05d}_{i}.jpg"
            with open(os.path.join(self.fotos, nombre), "wb") as f:
                f.write(base64.b64decode(datos))
            archivos.append(nombre)
        self.cuadros.append({"t": self._ultimo, "paso": self.paso, "archivos": archivos})

    def mostrar(self, texto: str, segundos: float):
        self.paso = texto
        fin = time.time() + segundos
        while time.time() < fin:
            self.foto()

    def esperar(self, s: str, condicion: str, segundos: float, que: str, grabar: bool = True):
        limite = time.time() + segundos
        while time.time() < limite:
            try:
                if self.js(s, condicion):
                    return
            except RuntimeError:
                pass
            if grabar:
                self.foto()
            else:
                time.sleep(0.5)
        raise RuntimeError(f"El recorrido se trabó en: {que}")

    # ---- video
    def armar(self, marca: dict, fps: int = 10, max_tramo: float = 9.0) -> dict:
        """Arma la línea de tiempo (acelerando los pasos largos) y compone el video en Edge."""
        tramos: list[list[dict]] = []
        for c in self.cuadros:
            if not tramos or tramos[-1][0]["paso"] != c["paso"]:
                tramos.append([])
            tramos[-1].append(c)
        linea = []
        for tramo in tramos:
            real = max(tramo[-1]["t"] - tramo[0]["t"], 0.5)
            total = max(1, round(min(real, max_tramo) * fps))
            for k in range(total):
                t = tramo[0]["t"] + real * k / total
                c = min(tramo, key=lambda x: abs(x["t"] - t))
                linea.append({"archivos": c["archivos"], "paso": c["paso"], "rapido": real > max_tramo * 1.2})
        datos = {"fps": fps, "ancho": self.ancho, "alto": self.alto, "cuadros": linea,
                 "etiquetas": [e for e, _ in self.telefonos], "marca": dict(marca)}
        if marca.get("archivo_fuente"):
            shutil.copy(marca["archivo_fuente"], os.path.join(self.fotos, "fuente.woff2"))
            datos["marca"]["archivo_fuente"] = "fuente.woff2"
        with open(os.path.join(self.fotos, "linea.json"), "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
        shutil.copy(os.path.join(AQUI, "componer_video.html"), self.fotos)
        print(f"{len(self.cuadros)} fotos, {len(linea)} cuadros de video (~{len(linea) / fps:.0f} s)")

        resultado, fotos, salida = {}, self.fotos, self.salida

        class Manejador(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k):
                super().__init__(*a, directory=fotos, **k)

            def log_message(self, *a):
                pass

            def do_POST(self):
                contenido = self.rfile.read(int(self.headers["Content-Length"]))
                nombre = os.path.basename(self.path)
                with open(os.path.join(salida, nombre), "wb") as f:
                    f.write(contenido)
                resultado[nombre] = len(contenido)
                self.send_response(204)
                self.end_headers()

        servidor = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        try:
            destino = self.nav.llamar("Target.createTarget", url="about:blank")["targetId"]
            s = self.nav.llamar("Target.attachToTarget", targetId=destino, flatten=True)["sessionId"]
            self.nav.llamar("Runtime.enable", s)
            self.nav.llamar("Page.navigate", s, url=f"http://127.0.0.1:{servidor.server_port}/componer_video.html")
            limite = time.time() + len(linea) / fps * 3 + 120
            while time.time() < limite and not any(n.startswith("recorrido.") for n in resultado):
                time.sleep(2)
                error = self.js(s, "window.__error || null")
                if error:
                    raise RuntimeError(f"Al componer el video: {error}")
        finally:
            servidor.shutdown()
        if not any(n.startswith("recorrido.") for n in resultado):
            raise RuntimeError("El video no se terminó de armar a tiempo")
        for nombre, n in resultado.items():
            print(f"guardado: {os.path.join(salida, nombre)} ({n / 1e6:.1f} MB)")
        return resultado

    def cerrar(self):
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.edge.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1)
        shutil.rmtree(self.perfil, ignore_errors=True)
        shutil.rmtree(self.fotos, ignore_errors=True)


def http_json(url: str, metodo: str = "GET", cuerpo=None, token: str | None = None, formulario: dict | None = None):
    """Pedido HTTP chico para preparar el escenario (iniciar sesión, buscar datos de la demo)."""
    if formulario is not None:
        datos, tipo = urllib.parse.urlencode(formulario).encode(), "application/x-www-form-urlencoded"
    else:
        datos, tipo = (json.dumps(cuerpo).encode() if cuerpo is not None else None), "application/json"
    pedido = urllib.request.Request(url, method=metodo, data=datos)
    pedido.add_header("Content-Type", tipo)
    if token:
        pedido.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(pedido, timeout=90) as r:
        texto = r.read()
        return json.loads(texto) if texto else None


import urllib.parse  # noqa: E402  (usado por http_json)
