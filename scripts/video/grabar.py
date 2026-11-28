"""Graba el video del recorrido de minipay: Ana, Luis y un comercio, los tres a la vez.

Ana le transfiere a Luis, el comercio le cobra a Ana, Ana paga, y al final el admin comprueba que todo el libro
contable sigue sumando cero. Todo con los mismos botones que usaría una persona.

Requisitos: la app corriendo (por ejemplo `docker compose up -d`, que ya carga los datos de demo). Se corre con el
Python de Windows (usa Edge):
    python scripts/video/grabar.py C:\\ruta\\salida --url http://localhost:8000
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from motor import Grabadora  # noqa: E402

MARCA = {
    "nombre": "minipay",
    "subtitulo": "Billetera digital con dinero de juguete · demo con datos inventados",
    "fuente": "Segoe UI",
    "colores": {"fondo": "#F4F3FA", "acento": "#5B3DF5", "texto": "#14112B", "suave": "#6B6785", "marco": "#14112B"},
    "final": ["Python · FastAPI · PostgreSQL · Redis · Docker", "Libro de doble entrada · idempotencia · bloqueos de fila",
              "github.com/kelvismoncayo95/minipay"],
    "paso_portada": "Ana revisa antes de confirmar: todavía no se movió nada",
}
# Tocar una de las opciones grandes (personajes, «Transferir», «Cobrar»…) por su título.
OPCIONES = r"""
window.__opcion = (titulo) => { const b = [...document.querySelectorAll('button.opcion')]
  .find(x => x.querySelector('strong')?.textContent.trim().startsWith(titulo)); if (!b) return false; b.scrollIntoView({block: 'center'}); b.click(); return true; };
window.__escribir = (selector, valor) => { const i = document.querySelector(selector); if (!i) return false;
  i.value = valor; i.dispatchEvent(new Event('input', {bubbles: true})); return true; };
window.__titulo = () => document.querySelector('main h1, main h2, h1, h2')?.textContent.trim() || '';
"""


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("salida")
    a.add_argument("--url", default="http://localhost:8000")
    args = a.parse_args()
    g = Grabadora(args.salida)
    try:
        ana = g.telefono("Ana", args.url + "/", OPCIONES)
        luis = g.telefono("Luis · después Admin", args.url + "/", OPCIONES)
        com = g.telefono("Comercio: Clínica del Sur", args.url + "/", OPCIONES)
        for s in (ana, luis, com):
            g.esperar(s, "!!document.querySelector('button.opcion')", 60, "cargar las pantallas", grabar=False)
        g.mostrar("Cada uno elige su personaje para entrar", 2.5)
        for s, quien in ((ana, "Ana"), (luis, "Luis"), (com, "Clínica del Sur")):
            g.js(s, f"__opcion('{quien}')")
        for s in (ana, luis, com):
            g.esperar(s, "__titulo().startsWith('Hola')", 30, "entrar")
        g.mostrar("Cada persona arranca el día con US$2.500", 2.5)

        # 1) Ana le transfiere a Luis.
        g.js(ana, "__opcion('Transferir')")
        g.esperar(ana, "__titulo().startsWith('¿A quién')", 15, "abrir transferir")
        g.mostrar("Ana le manda dinero a Luis", 1.5)
        g.js(ana, "__opcion('Luis')")
        g.esperar(ana, "!!document.querySelector('input[inputmode=decimal]')", 15, "pantalla del monto")
        g.js(ana, "__escribir('input[inputmode=decimal]', '120')")
        g.mostrar("Ana le manda dinero a Luis", 1.5)
        g.js(ana, "__tocar('Seguir')")
        g.esperar(ana, "__titulo().startsWith('Revisá')", 15, "revisar")
        g.mostrar(MARCA["paso_portada"], 3)
        g.js(ana, "__tocar('Confirmar')")
        g.esperar(ana, "__titulo().startsWith('Transferencia enviada')", 30, "transferir")
        g.mostrar("Listo: transferencia enviada, con comprobante en PDF", 3)
        g.js(luis, "__opcion('Movimientos')")
        g.esperar(luis, "document.body.textContent.includes('120')", 30, "ver el movimiento de Luis")
        g.mostrar("Luis ya la ve en sus movimientos", 3)

        # 2) El comercio le cobra a Ana y Ana paga.
        g.js(com, "__opcion('Cobrar')")
        g.esperar(com, "__titulo().startsWith('¿A quién')", 15, "abrir cobrar")
        g.js(com, "__opcion('Ana')")
        g.esperar(com, "!!document.querySelector('input[inputmode=decimal]')", 15, "pantalla del cobro")
        g.js(com, "__escribir('input[inputmode=decimal]', '45'); __escribir('input[placeholder^=\"Ej.\"]', 'Consulta general')")
        g.mostrar("El comercio le cobra una consulta a Ana", 2)
        g.js(com, "__tocar('Seguir')")
        g.esperar(com, "__hay('Enviar cobro')", 15, "revisar el cobro")
        g.mostrar("El comercio le cobra una consulta a Ana", 1.5)
        g.js(com, "__tocar('Enviar cobro')")
        g.esperar(com, "__titulo().startsWith('Cobro enviado')", 30, "enviar el cobro")
        g.mostrar("El comercio le cobra una consulta a Ana", 1.5)
        g.js(ana, "__tocar('Volver al inicio')")
        g.esperar(ana, "__titulo().startsWith('Hola')", 15, "volver al inicio")
        g.js(ana, "__opcion('Cobros')")
        g.esperar(ana, "!!document.querySelector('button.opcion')", 15, "ver cobros")
        g.mostrar("A Ana le aparece el cobro pendiente", 2)
        g.js(ana, "__opcion('Consulta general')")
        g.esperar(ana, "__hay('Pagar')", 15, "abrir el cobro")
        g.mostrar("Lo paga: aunque toque dos veces, se cobra una sola (idempotencia)", 2.5)
        g.js(ana, "__tocar('Pagar')")
        g.esperar(ana, "__titulo().startsWith('Cobro pagado')", 30, "pagar")
        g.mostrar("Lo paga: aunque toque dos veces, se cobra una sola (idempotencia)", 2)
        g.js(com, "__tocar('Volver al inicio')")
        g.esperar(com, "__titulo().startsWith('Hola')", 15, "inicio del comercio")
        g.js(com, "__opcion('Mis cobros')")
        g.esperar(com, "document.body.textContent.includes('Pagado')", 30, "ver el cobro pagado")
        g.mostrar("El comercio ve el cobro como pagado", 3)

        # 3) El admin comprueba que el libro cuadra.
        g.js(luis, "document.getElementById('salir').click()")
        g.esperar(luis, "!!document.querySelector('button.opcion')", 15, "salir")
        g.js(luis, "__opcion('Admin')")
        g.esperar(luis, "__hay('Revisar ahora')", 30, "entrar como admin")
        g.mostrar("El admin revisa que todo el libro contable cuadre", 2)
        g.js(luis, "__tocar('Revisar ahora')")
        g.mostrar("El admin revisa que todo el libro contable cuadre", 4)

        g.armar(MARCA)
        return 0
    finally:
        g.cerrar()


if __name__ == "__main__":
    sys.exit(main())
