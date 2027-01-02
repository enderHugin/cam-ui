# cam-ui

Página del proyecto: <https://enderhugin.github.io/cam-ui/>

Mosaico de varias cámaras USB más audio L/R en un solo vídeo, para Windows y Linux.
Interfaz Tkinter + FFmpeg (DirectShow en Windows; V4L2 y PulseAudio en Linux). Un único archivo: `camui.py`.

## Instalación rápida (Windows)
Descarga `cam-ui-instalar.cmd` desde la página del proyecto y ábrelo: no necesitas tener Python instalado
(prepara el suyo), descarga ffmpeg y crea accesos en el menú Inicio y el escritorio. Para quitarlo, desde
«Aplicaciones instaladas» de Windows. El instalador lo genera [py-installer](https://github.com/enderHugin/py-installer) a partir de [`py-installer.toml`](py-installer.toml).

Los ajustes, los móviles permitidos, el registro (`camui.log`) y los registros antiguos están en la carpeta `cam-ui` de tu
usuario (`C:\Users\tu-nombre\cam-ui`); las grabaciones, en `Vídeos\cam-ui`, salvo que elijas otra carpeta (pack 85).

## El paquete de la Microsoft Store
Es el mismo `camui.py`. Lo que cambia lo decide un archivo `store.txt` a su lado, que solo lleva el paquete: no se
actualiza solo ni descarga programas (Python y ffmpeg van dentro), y no tiene «Duplicar pantalla» del iPhone: ni la
opción, ni UxPlay, ni menciones (el iPhone sí sirve de cámara). `tools/store/hacer_msix.py` lo hace y
`.github/workflows/store.yml` lo instala en un Windows, lo usa y le pasa el examen de Microsoft; no publica nada.
Ficha y notas para quien lo revisa: [`tools/store/FICHA.md`](tools/store/FICHA.md). Piezas ajenas y sus licencias:
[`LICENCIAS.md`](LICENCIAS.md). El de Google Play (`.aab`) sale de `android/construir.sh`.

## Instalación en Linux (Debian 12, Ubuntu, Mint…)
Desde la página, «Descargar para Linux» baja [`cam-ui-instalar.desktop`](site/cam-ui-instalar.desktop):
doble clic sobre él (XFCE pregunta si te fías del lanzador: «lánzalo de todos modos») y se abre una
terminal que hace lo mismo que esta línea, que también vale pegada en una terminal (en GNOME, el doble
clic no lanza archivos .desktop descargados: usa la línea):

    wget -qO- https://enderhugin.github.io/cam-ui/instalar-linux.sh | bash

[`site/instalar-linux.sh`](site/instalar-linux.sh) pide la contraseña una vez para poner con apt
`ffmpeg` y `python3-tk`, y luego ejecuta el instalador de siempre (`cam-ui-instalar.sh`, de
py-installer) con el Python del sistema (`CAMUI_PYTHON=/usr/bin/python3`): el que se descarga uv trae un
Tk sin Xft (fuentes de mapa de bits, sin suavizar). Queda en `~/.local/share/cam-ui`, con entrada en el
menú de aplicaciones; para quitarlo, `bash ~/.local/share/cam-ui/uninstall.sh`. Las grabaciones van a
`Vídeos/cam-ui`.

En Linux (pack 67): cámaras V4L2 (nombres, puertos y modos se preguntan al driver), micros de PulseAudio
(o PipeWire), mosaico, grabar, móviles y cámaras de red, «Propiedades del driver» con `qv4l2` (se ofrece
instalarlo), icono en la bandeja (en XFCE, MATE…: X11 con python-xlib; al pulsarlo, el menú de cam-ui),
«Arrancar con Linux» (`~/.config/autostart`) y no suspender mientras graba (`systemd-inhibit`).
Desde el pack 68, también la cámara virtual (v4l2loopback: un dispositivo «cam-ui», /dev/video42, con
`exclusive_caps=1`; la primera vez cam-ui ofrece instalar `v4l2loopback-dkms` y dejar
`/etc/modprobe.d/cam-ui-camara-virtual.conf` y `/etc/modules-load.d/cam-ui-camara-virtual.conf`; con
Secure Boot hay que registrar la clave de DKMS con `mokutil`) y «Pantalla de este PC» (x11grab, un
monitor por «Pantalla N» con RandR; en Wayland, no).

Lo que llega por la red funciona igual que en Windows: la cámara del móvil (iPhone, Android) con su
sonido, compartir la pantalla desde el navegador de otro equipo o con la app de Android, Larix u OBS
(iPhone, RTMP), otro cam-ui de la red y las cámaras de red. Una diferencia: Linux no deja a un usuario
normal usar los puertos 80 y 443, así que las direcciones llevan su número (`https://equipo.local:8555/movil`
en vez de `https://equipo.local/movil`). Puertos: 8555 (móvil, https), 8554 (en la red), 8557 (otros
cam-ui, UDP), 1935 (RTMP); si tienes un cortafuegos activo (ufw), ábrelos para la red local.

## Requisitos (instalación a mano)
- Windows (o Linux, ver arriba), Python 3.10+ con Tkinter.
- `ffmpeg.exe` junto a `camui.py` (o en la variable `CAMWIN32_FFMPEG`).
- `pip install -r requirements.txt` (los paquetes marcados como opcionales no son obligatorios).

## Uso
    python camui.py            # interfaz
    python camui.py list       # lista dispositivos
    python camui.py multi -h   # modo consola

## Funciones principales
- Sincronía de cámaras y audio con un reloj común; vúmetros L/R.
- «⏱ Sincronizar»: un móvil cualquiera hace de claqueta (abre el código QR): da un código
  como un código de barras en el tiempo, unos diez trozos por segundo blancos o negros, y un sonido
  con la hora dentro (pack 82, idea de Jaime Luis Olguín Mesina): tres tonos a la vez, cada uno en su
  octava, que suben sin escalones como las agujas de un reloj (1 s, 32 s y 17 minutos por vuelta). Con oír un
  tercio de segundo ya se sabe por dónde va. Por debajo, un silbido de nota en nota que no se repite
  (pack 81): se conoce muestra a muestra y se busca en lo grabado como quien resta una onda de la otra
  hasta que no queda nada: centésimas de milisegundo, con un segundo de escucha. Se le enseña a cada cámara 3 o 4 segundos, una detrás
  de otra (8 cámaras, sin problema); sobre cada una sale «✓ lista» en el mosaico en cuanto ya
  está, y con todas termina sola. En la ventana y en el móvil, cuántas faltan y un dibujo con
  lo que va cada una respecto a las demás y al sonido. cam-ui mide al milisegundo lo que tarda
  en llegar cada una respecto al sonido y pone solo el «Retardo» de cada cámara y el «Ajuste
  A/V» (en su ventanita «Sincronía audio ↔ vídeo», que se abre desde «Audio» y desde la de
  «Sincronizar»). Con «Deshacer».
- En la vista previa (solo ahí), un rótulo sobre cada cámara: nombre, cómo llega (local, red,
  otro cam-ui, móvil), fps reales y resolución.
- Direcciones sin número de puerto cuando el 80 y el 443 de este PC están libres: «En la red» en
  `http://nombre-del-pc.local/`, el certificado de iPhone/iPad en `/certificado`, añadir un móvil
  en `https://…/movil` (escrito sin `https://` también llega). Los puertos de siempre (8554,
  8555…) siguen funcionando igual, p. ej. para otro cam-ui encadenado.
- Motor nuevo (el de serie desde el pack 45; el de siempre sigue en Ajustes → Avanzado): cada cámara en
  su propio proceso, abiertas todas a la vez y leídas siempre; un reloj único toma de cada una la
  imagen captada en cada instante y se la da a ffmpeg a ritmo fijo. Una cámara lenta, cortada o
  de otro PC ya no frena a las demás, reiniciar el mosaico (o empezar a grabar) no reabre las
  cámaras, y la de otro cam-ui con el motor nuevo se alinea por la hora a la que se captó allí,
  aunque los relojes de los dos PCs no coincidan.
- Vista previa siempre activa, grabación MP4/MKV sin cortarla.
- Sigue funcionando con el PC bloqueado: mientras hay vista previa (y con ella grabación, «En la
  red», cámara virtual), Windows no suspende el equipo por inactividad (la pantalla sí se apaga).
  Cerrar la tapa o suspenderlo a mano sí lo para; a batería, en portátiles con «Modern Standby»,
  Windows solo lo respeta unos minutos.
- Encuadre, zoom, color y formato de celda por cámara; detección y prueba de modos de captura.
- En la vista previa: arrastrar una cámara sobre otra las cambia de sitio; clic derecho sobre una
  (también en pantalla completa) abre sus opciones: color, propiedades del driver, proporción
  (también personalizada), zoom, centrar, quitar barras negras, encuadrar, voltear, girar,
  captura, destacada, quitar del mosaico, restablecer. Las propiedades del driver se abren sin
  parar la imagen cuando la cámara lo permite (los cambios se ven al momento).
- Deslizadores con rueda del ratón, flechas del teclado y una casilla para escribir el número.
- Disposición «Auto» del mosaico, con hasta dos cámaras ★ destacadas que salen bastante más
  grandes que las demás; si una cámara cambia de forma (girar el móvil, otra resolución en una
  cámara IP, otro cam-ui encadenado cuyo mosaico cambia), el mosaico se recoloca solo y, mientras
  tanto esa cámara se ve entera, con bandas negras, nunca estirada. Grabando, si una cámara se
  gira (apaisada ↔ vertical), el mosaico se recoloca sin parar la grabación: se sigue en otro
  trozo y al terminar se juntan en un solo vídeo (se pierden unas décimas en el salto).
- Memoria de colocación: cada combinación de cámaras recuerda cómo se dejó (orden y
  disposición) y vuelve a quedar igual cuando se juntan otra vez, aunque haya pasado mucho
  tiempo (al arrancar, al enchufar una cámara, al volver un móvil). Cada cámara guarda sus
  ajustes (resolución, encuadre y zoom, giro, color, ★) aunque no esté conectada; dos cámaras
  iguales se distinguen por el puerto USB donde están enchufadas. Un móvil que recarga la página
  o se reconecta vuelve a su casilla.
- Modos de ventana: normal, compacto, mini (barra con Rec/Stop) y pantalla completa (solo el
  mosaico, con la vista previa al tamaño de la pantalla; botón «⛶» sobre la imagen, Esc o doble
  clic para salir), con icono en la bandeja.
- Botón de pánico (F12) que cierra todos los ffmpeg.
- Una cámara que se enchufa con cam-ui abierto entra sola en el mosaico en un par de segundos (pack 84); si se
  desenchufa, su sitio la espera, por si es un corte de un momento. Grabando, no se toca nada hasta parar.
- Cámara virtual para usar el mosaico en videollamadas; solo vídeo. Sale como «cam-ui». En Windows es
  propia (pack 86), sin OBS: un filtro de DirectShow en 64 y 32 bits, en [`windows/camara/`](windows/camara), que va en
  `camara.zip` y se registra solo para el usuario, sin ser administrador. Si se cambia su código,
  `python3 windows/camara/empaquetar.py` lo vuelve a montar. Si a alguien no le va bien, un botón en «Salida» pasa a la de
  OBS Studio (si lo tiene) y otro toque vuelve. En Linux, v4l2loopback con `pyvirtualcam`. Las horas seguidas las prueba
  `tests/win_resistencia.py` (`.github/workflows/resistencia.yml`).
- Cámara de red: un móvil por wifi (http/rtsp, p. ej. «IP Webcam» en Android) como una cámara más;
  también vale la «salida en red» de otro PC con cam-ui, para encadenar varios equipos. Los otros
  cam-ui de la misma red con «En la red» encendida aparecen solos en la lista («🖥 nombre del
  PC», sin marcar: se marcan para usarlos), y su sonido se graba en una pista aparte, como el de
  los móviles (ver más abajo). Doble clic sobre ella en la lista para editar su nombre o dirección sin
  perder el encuadre ni el color. Si se desconecta (o cualquier otra cámara tarda demasiado en
  responder), no se cae todo el mosaico: queda un aviso «Sin señal: nombre» en su sitio, el resto
  sigue grabando, y se reconecta sola cuando vuelve (con el motor de siempre, se vuelve a probar
  cada pocos segundos y entra en cuanto responde; si se está grabando, al parar). Si la cámara de
  red trae sonido (rtsp, una emisión...), se graba también en su propia pista.
- Menú de arriba (pack 64): Archivo · Ver · Cámaras · Audio · Salida · Herramientas · Ayuda (Alt +
  la letra subrayada). «Cámaras → Añadir» junta todas las formas de meter algo en el mosaico.
- Compartir pantallas (pack 63), cada una como una cámara más, sincronizable con la claqueta
  (abriéndola en esa pantalla):
  - **La de este PC** (pack 64): «🖥 Pantalla de este PC» en la lista de cámaras (una por monitor
    si hay varios), o «Cámaras → Añadir → Pantalla de este PC».
  - **Un ordenador** (Windows, Mac, Linux; Chrome, Edge, Firefox o Safari): en la misma página de
    «Cámara del móvil» (entrando con la contraseña), botón «🖥️ Compartir la pantalla» — la
    pantalla entera, una ventana o una pestaña, con su sonido si se marca «compartir el audio» (si
    no, el del micro). Sigue mandando aunque esa página quede tapada.
  - **Android** (pack 69): en la misma página de la cámara del móvil, botón «Compartir la pantalla
    de este móvil». Los navegadores de los móviles no pueden copiar la pantalla, así que lo hace una
    app pequeña que se descarga ahí mismo la primera vez (`site/cam-ui-pantalla.apk`, código en
    `android/`; Android 7 o más nuevo; con el sonido de las apps desde Android 10). Desde la 1.2 (pack 76)
    la app busca los cam-ui de la red: la lista dice cuáles están encendidos, y con «Conectar» (el mismo
    código en los dos, y «Permitir» en el PC) queda conectada para siempre; después, un toque. Se buscan por
    el puerto UDP 8557; si hay cortafuegos en el PC, hay que dejarlo pasar. «Refrescar» los busca además uno
    a uno (TCP 8555), y «Añadir a mano», por su nombre o su IP. Desde la 1.3 (pack 78) se actualiza sola: mira
    `cam-ui-pantalla.json` en la web y, desde Android 12 y con un permiso que se da una vez, se instala sin
    preguntar cuando no se está usando. Desde la 1.4 (pack 79) también hace de claqueta («Sincronizar», sin QR).
    Desde la 1.5 (pack 80), «Compartir la cámara» manda la cámara del móvil y su micrófono desde la propia app:
    sigue al cambiar de app y con el móvil apagado, y a la vez que la pantalla. También sirve
    ScreenStream (gratis, código abierto): en modo MJPEG basta añadir como cámara de red la
    dirección que enseña (`http://IP:8080`; cam-ui encuentra la imagen sola), o en modo RTSP
    `rtsp://IP:8554/screen`, también con su sonido.
  - **iPhone/iPad** (Linux: pack 70; Windows: pack 77): «Duplicar pantalla» (AirPlay), sin instalar nada
    en él. En Windows, «Cámaras → Añadir → Pantalla de un iPhone/iPad («Duplicar pantalla»)» descarga la
    primera vez el UxPlay de este proyecto (12 MB, con su huella comprobada) a la carpeta de cam-ui: lo
    construye GitHub desde `windows/uxplay/` (UxPlay, GPLv3, con dos cambios pequeños; su código va dentro) y
    no necesita Bonjour. Si no sale en el iPad, el botón «No sale o no conecta» deja la regla en el
    cortafuegos, solo para la red local. En Linux, la misma opción instala UxPlay
    (GPL, programa aparte, de Debian/Ubuntu) y lo enciende. Puertos, si hay cortafuegos: 35000-35002
    (TCP y UDP) y 5353 (UDP). Sin contraseña: mientras está encendido, cualquiera de la wifi puede enviar.
    Con el UxPlay de Debian 12 (1.62) y 13 (1.71) va bien; el de Ubuntu 24.04 (1.68) a veces se queda parado
    al empezar o al girar (se arregla girando el iPhone o volviendo a duplicar).
  - **iPhone/iPad**: con la app Larix Screencaster (gratis; el plan gratuito corta a los 5
    minutos): el mismo botón de la página del móvil deja cam-ui esperando y da la dirección lista
    para copiar (pack 69). A mano, también con OBS: en «Añadir cámara de red», «📡 Recibir una emisión» prepara la dirección que
    hay que poner en la app (`rtmp://IP-de-este-PC:1935/live/iphone`) y cam-ui la espera; con su
    sonido. Solo con el motor nuevo.
- Cámara del móvil, sin instalar nada y siempre activa (no hay que encenderla a mano): pestaña
  Ajustes → «Cámara del móvil» muestra, ya listas, todas las direcciones fijas `/movil` de este
  equipo, sin número de puerto si el 443 está libre (p. ej. `https://192.168.1.129/movil` o
  `https://ender-rog.local/movil`; con número y `/add` si no — las dos valen siempre), una por
  cada tarjeta de red y el nombre del equipo, cada una clicable para probarla
  desde este PC) para abrir cualquiera de ellas en el navegador del móvil; esa página pide
  permiso de cámara y, en cuanto lo concede, usa esa misma cámara para leer un QR. El QR que debe
  leer aparece en ese momento en la propia ventana del PC (en un diálogo flotante, al instante,
  encima de lo que sea que haya abierto en ese momento — no antes), así que la primera vez solo
  puede emparejarse quien esté delante del ordenador viendo su pantalla; de ahí en adelante, ese
  mismo móvil entra solo, sin volver a leer ningún QR, aunque se reinicie cam-ui o el propio móvil
  (en Ajustes, botón «Administrar dispositivos móviles», para ver cuáles son —«iPad», «iPhone» o
  «Android · modelo», con su última conexión—, renombrarlos u «olvidar» cualquiera si hace falta
  que vuelva a pedir el QR). Al leerlo, el móvil navega solo a la página de captura (1080p a
  20 fps, que manda por una conexión que se reutiliza y con hasta dos fotogramas en camino a la
  vez; la propia página dice a qué PC manda y a cuántos fps de verdad, y avisa si la wifi no da
  para más; un selector de calidad —«Auto», que baja la resolución en el propio móvil si la wifi
  no da para más, o 1080p/720p/540p fijas— reduce y comprime antes de enviar; su botón «📺 Ver
  lo que sale del PC» vuelve a «En la red») y aparece sola en la lista, marcada y lista para grabar. Usa HTTPS con un certificado
  propio (aviso de "conexión no privada" la primera vez, normal). En iPhone/iPad hace falta,
  además, instalar una vez el certificado de cam-ui (botón «Instalar certificado» en esa misma
  pestaña, con su propio QR, abriendo esa página en Safari: Chrome y los demás navegadores de
  iPhone/iPad solo lo descargan como un archivo) — sin eso, Safari no deja usar la cámara ahí en
  absoluto; en Android no hace falta. En vez del QR también vale una contraseña, si se pone una
  en Salida → Cámara del móvil: botón «🔑 Usar contraseña» en esa misma página del móvil. La
  página pide también el micro: el sonido de cada móvil se graba en su propia pista (como un
  segundo idioma: no se mezcla con el sonido de las entradas de «Audio», que sigue siendo la pista
  que suena de primeras; en el reproductor o el editor se elige cuál), a la par que el vídeo, y
  «Sincronizar» lo ajusta con la claqueta igual que el principal. Sin permiso de micro, solo la
  imagen. Casilla en «Audio» para no grabarlo. Si ya tienes abierta la
  página de «En la red» (puerto
  distinto, sin certificado) en el móvil, ahí también hay un botón «Añadir cámara del móvil» que
  lleva directo a esa misma dirección `/add`, sin tener que teclear ni recordar el otro puerto.
- Salida en red: ver (y, si hay micrófono, oír) el mosaico en vivo desde otro PC o móvil de la
  misma wifi con el navegador (menú Modo, botón de la barra, pestaña Ajustes o bandeja), con
  pantalla completa; funciona a la vez que se graba y que la cámara virtual, es solo para ver
  (sin contraseña) y no depende de ffmpeg para servir el vídeo. En Ajustes se ven todas las
  direcciones donde responde (una por tarjeta de red y el nombre del equipo), cada una clicable
  para probarla desde este mismo PC. Se manda con la misma forma que el mosaico (con su
  encuadre, sin añadir barras negras) y sus mismos fps (hasta 30); el «Tamaño» elegido es solo
  el máximo (por defecto hasta 640×360, para ahorrar wifi) — así, otro cam-ui que la añada como
  «cámara de red» la recibe con el mismo formato y la misma fluidez que se ve aquí. Botón «Abrir en VLC»: si está
  instalado, lo abre ahí en vez del navegador, y desde el propio menú de VLC (Reproducción →
  Renderizador) se puede enviar a un Chromecast de la misma red sin nada más que configurar.
  La propia página también trae el icono nativo de Chromecast (un segundo ffmpeg aparte, H.264
  por HLS, solo mientras se está emitiendo a la tele) y, si el navegador no lo trae integrado,
  una ayuda explicando cómo hacerlo con el «Convertir en Chromecast» del propio navegador.
- Se actualiza sola (con tu permiso): avisa si hay una versión nueva, guarda una copia de la
  anterior y puede volver a ella. Botón «🔄 Actualizaciones» o icono de la bandeja; con la
  casilla «actualizar automáticamente al abrir el programa, sin preguntar» ni siquiera hace
  falta confirmarlo.
- Iniciar con Windows: opción en el menú del icono de la bandeja.

## Atajos
F5 vista previa · F8 foto · F9 grabar · F11 normal/compacto · F12 pánico · Esc vuelve al modo normal desde mini.

## Estado
Probado con cámaras simuladas en Linux (Xvfb + ffmpeg). Lo que depende de hardware o de Windows real
(cámaras DirectShow, bandeja, ventana mini, cámara virtual con Zoom o Teams) se valida en el equipo del usuario.
La cámara virtual se prueba en Windows de verdad, con Chrome y Edge: `.github/workflows/camara.yml`.
Pruebas sin hardware: `python tests/unit_modes.py`, `tests/unit_vcam.py`, `tests/unit_netcam.py`,
`tests/unit_update.py`, `tests/unit_chain.py`, `tests/unit_hub.py`, `tests/unit_awake.py`, `tests/unit_tiles.py`, `tests/unit_logrot.py`, `tests/unit_mjpeg.py`,
`tests/unit_segments.py`, `tests/unit_sync.py`, `tests/geom_test.py`, `tests/unit_hls.py` (necesitan ffmpeg en el PATH,
este último con libx264 y el muxer hls); `tests/unit_phonecam.py` también necesita ffmpeg, además
del paquete `cryptography` (certificado HTTPS de prueba) y de `qrcode` (para comprobar el QR de
emparejamiento de «/add»); `tests/unit_vlc.py` y
`tests/unit_viewer_html.py` no necesitan ffmpeg. `tests/ui_netcam_edit.py`, `tests/ui_phonecam.py`
(este último también necesita `qrcode`, por el mismo motivo), `tests/ui_hub.py`, `tests/ui_netretry.py`, `tests/ui_fullscreen.py`, `tests/ui_layout_auto.py`,
`tests/ui_chain_reshape.py`, `tests/ui_layout_memory.py`, `tests/ui_sync.py`,
`tests/ui_sync_page.py` (con Node + Playwright)
y `tests/ui_window_layout.py` prueban diálogos y ventanas reales con Tk: en Linux hace falta un
display (`xvfb-run -a python3 tests/ui_window_layout.py`), en Windows basta con tener Tk.
`tests/unit_hub.py` y `tests/unit_ipout.py` usan el ffmpeg del PATH; con
`CAMUI_FFMPEGS="ruta1:ruta2"` repiten sus pruebas de ffmpeg con otros (p. ej. un 7 u 8, que se
comportan distinto que el 6).
Si algo falla, adjuntar `camui.log` (en Windows, en la carpeta `cam-ui` de tu usuario; en Linux, junto al programa). Cada arranque y cada día
empiezan uno nuevo; los anteriores quedan en la carpeta `registros`, con el rango de horas y el
pack en el nombre.

## Opinar, avisar de fallos, pedir funciones
[Abre un issue](https://github.com/enderHugin/cam-ui/issues/new/choose): hay plantillas para opinión, fallo y petición de función.

## La página
`site/` es la página (HTML estático, ES/EN). [py-installer](https://github.com/enderHugin/py-installer) la monta
en `_site/` junto con el instalador, `camui.py` y `update.json`, según [`py-installer.toml`](py-installer.toml).
`.github/workflows/pages.yml` la publica en GitHub Pages en cada push a `main` (Settings → Pages → Source:
GitHub Actions); en cada pull request además instala cam-ui de verdad en Windows. La versión sale del archivo
`VERSION`.

Las actualizaciones dentro del programa usan el actualizador común de py-installer (`pyi_update.py`, que el
instalador deja junto a `camui.py`; la copia de este repo es para ejecutar desde el código fuente y los tests).
Las instalaciones anteriores lo descargan solas la primera vez que buscan actualizaciones.

## Apoyo
[Ko-fi](https://ko-fi.com/jaimeluisolguinmesina) · Licencia MIT.
