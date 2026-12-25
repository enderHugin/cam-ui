# ui_sync_alineado.py
"""(pack 79) Lo mismo que ui_sync_screens.py (hace falta un display), con las cámaras esperando ya a los móviles:
lo que cada uno dice que tarda está descontado antes de medir, y «Sincronizar» solo corrige lo que quede."""
import os

ALIGN = True
__file__ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui_sync_screens.py")
exec(compile(open(__file__, encoding="utf-8").read(), __file__, "exec"))
