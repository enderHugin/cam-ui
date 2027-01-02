<!-- LICENCIAS.md -->
# Licencias de lo que lleva dentro cam-ui

El código de cam-ui es de Jaime Luis Olguín Mesina (enderHugin), con licencia MIT. Las piezas ajenas son estas. Todas
se pueden redistribuir y vender dentro de un programa, cumpliendo lo que pide cada una. Sus textos completos van en la
carpeta `licencias` del paquete de la Microsoft Store.

| Pieza | Para qué | Licencia | Qué pide |
|---|---|---|---|
| Python 3.12 | hacerlo funcionar | PSF | incluir su licencia |
| Tcl/Tk 8.6 | las ventanas | tipo BSD | incluir su licencia |
| NumPy | las imágenes | BSD de 3 cláusulas | citar |
| Pillow | las imágenes | MIT-CMU | citar |
| cryptography (y OpenSSL) | la conexión segura con los móviles | Apache 2.0 o BSD | citar |
| cffi, pycparser, six, colorama, typing_extensions | las usan las anteriores | MIT, BSD, PSF | citar |
| qrcode | los códigos QR | BSD | citar |
| certifi | certificados de confianza | MPL 2.0 | citar; publicar los cambios a sus archivos (no hay) |
| pystray | el icono junto al reloj | LGPL 3 | decirlo y que se pueda cambiar por otra versión |
| PyWinRT (winrt) | arrancar con Windows desde la tienda | MIT | citar |
| jsQR | leer los QR en el navegador del móvil | Apache 2.0 | citar |
| mingw-w64 y libgcc | lo que añade el compilador a la cámara virtual | dominio público, ZPL y GPL 3 con excepción | nada: la excepción lo permite |
| ffmpeg (compilación «essentials» de gyan.dev, con x264 y otras) | leer cámaras y grabar | GPL 3 | decir dónde está su código |

ffmpeg es un programa aparte: cam-ui lo abre y habla con él por canales normales (tuberías y red), no lo lleva mezclado
en su código. Por eso su licencia no cambia la de cam-ui.

## Dónde está el código de las piezas con GPL o LGPL

- **ffmpeg 9.1, essentials build de gyan.dev**: https://github.com/GyanD/codexffmpeg/releases/tag/9.1. Su `README.txt`, en
  la carpeta `licencias`, dice la versión exacta de cada librería. Código de FFmpeg: https://ffmpeg.org/releases/ y
  https://github.com/FFmpeg/FFmpeg. Código de x264: https://code.videolan.org/videolan/x264.
- **pystray**: https://github.com/moses-palmer/pystray. Va tal cual, en `python/Lib/site-packages/pystray`.
- **cam-ui**: https://github.com/enderHugin/cam-ui.

Si algún enlace dejara de funcionar, el código se puede pedir en https://github.com/enderHugin/cam-ui/issues.

## Marcas

iPhone y iPad son marcas de Apple; Android y Chromecast, de Google; OBS Studio es del proyecto OBS. cam-ui no
tiene relación con ellos. OBS Studio no va dentro ni hace falta: la cámara virtual es de cam-ui.

## Solo en la versión de la web: «Duplicar pantalla» del iPhone

El paquete de la Microsoft Store no lo lleva. En la versión de la web, cam-ui lo descarga (Windows) o lo instala (Linux)
cuando se pide.

| Pieza | Para qué | Licencia | Qué pide |
|---|---|---|---|
| UxPlay | recibir la pantalla del iPhone | GPL 3 | su código va al lado, en `uxplay/licencias` |
| GStreamer, GLib y otras de UxPlay | lo mismo | LGPL 2.1 y permisivas | decirlo; `uxplay/leeme.txt` |

También es un programa aparte, como ffmpeg. El código usado, los cambios y cómo se compila van en `uxplay/licencias`.
Original: https://github.com/FDH2/UxPlay. AirPlay es una marca de Apple.
