<!-- FICHA.md -->
# Ficha de cam-ui en las tiendas

Borrador para quien envía las apps a las tiendas (el hilo «Monetizar proyectos con Stripe»). El precio no está decidido.

## Microsoft Store

**Nombre:** cam-ui
**Categoría:** Fotografía y vídeo · **Privacidad:** https://enderhugin.github.io/cam-ui/privacidad/
**Asistencia:** https://github.com/enderHugin/cam-ui/issues · **Sitio web:** https://enderhugin.github.io/cam-ui/
**Idioma:** español (el programa solo está en español)

### Descripción corta
Todas tus cámaras en un solo vídeo, para grabar o para videollamadas.

### Descripción
cam-ui junta varias cámaras USB, el móvil y la pantalla del PC en un mosaico, con su sonido, y lo graba en un solo vídeo. Coloca y recorta cada cámara arrastrando, y cada combinación recuerda cómo la dejaste.

El móvil sirve de cámara por wifi, sin cables. También puedes enseñar la pantalla de un Android o de un iPhone dentro del vídeo.

Con «Sincronizar», un móvil hace de claqueta: cam-ui mide cuánto se retrasa cada cámara y las pone todas a la vez, también con el sonido.

El mosaico entero sale como una cámara más, «cam-ui», en Zoom, Teams, Meet y otros programas de videollamadas.

La imagen y el sonido se quedan en tus equipos: no hay cuenta ni servidores.

### Funciones
- Varias cámaras USB en un mosaico, con encuadre, zoom, giro y color para cada una
- El mosaico como cámara en tus videollamadas
- Graba en MP4 o MKV, con sonido izquierdo y derecho
- El móvil como cámara por wifi
- Pantalla del PC, de Android y de iPhone o iPad dentro del vídeo
- Sincroniza cámaras y sonido con el móvil como claqueta
- Varios ordenadores de la misma casa encadenados
- Ver el mosaico en vivo desde otro equipo de tu red

### Requisitos
Windows 10 (versión 1809) o Windows 11, de 64 bits. Cámara recomendada, no obligatoria.

### Notas para certificación (inglés)
cam-ui is a desktop app (Python and Tk, all inside the package) that combines several cameras into one video. No sign-in needed. The user interface is in Spanish.

How to test without a camera: open the app, tick "Pantalla de este PC" (this PC's screen) in the camera list on the left; the preview starts. Press F9 to start recording and F9 again to stop. The video is saved in Videos\cam-ui.

- Virtual camera (Salida > Cámara virtual, off by default): the app includes its own DirectShow source filter, so video-call apps list a camera called "cam-ui". When the user turns it on, two small DLLs (64 and 32 bit, from the package) are copied to the cam-ui folder of the user's folder and registered for the current user only, without elevation. If the app is uninstalled, the camera removes itself from the list the next time a program tries to open it. No driver is installed.
- runFullTrust: Win32 desktop app that reads DirectShow cameras and audio devices, captures the screen, writes videos to the user's Videos folder and uses a tray icon and global window handling.
- webcam and microphone: the cameras and microphones the user ticks are shown and recorded. Nothing is sent to the Internet; there is no server.
- privateNetworkClientServer and the inbound firewall rules: phones and other PCs on the same network connect to this PC (HTTPS pages served by the app on ports 443 and 8555, AirPlay receiver on 35000-35002, discovery on UDP 8557).
- No code is downloaded or updated outside the Store. The app only asks the Store (StoreContext) whether there is a new version and offers to open its Store page.
- Bundled programs: FFmpeg (GPLv3) and UxPlay (GPLv3) run as separate processes. Their licences are in the package (app\licencias and app\uxplay\licencias, which also holds the UxPlay source code); the links to the FFmpeg source are in app\licencias\LICENCIAS.md.
- Start with Windows is off by default (Herramientas > Arrancar con Windows).
- Settings are kept in the cam-ui folder of the user's folder and recordings in Videos\cam-ui. They remain after uninstalling so the user does not lose recordings; the privacy page says how to delete them.

## Google Play (cam-ui pantalla, la app de Android)

**Nombre:** cam-ui pantalla · **Paquete:** io.github.enderhugin.camui.pantalla
**Categoría:** Reproductores y editores de vídeo · **Privacidad:** la misma página

### Descripción corta (80 letras como mucho)
Usa tu móvil como cámara, o enseña su pantalla, en el cam-ui de tu PC.

### Descripción
cam-ui pantalla envía la cámara de tu móvil o lo que se ve en su pantalla al cam-ui de tu PC, por tu wifi. Necesita cam-ui en un ordenador con Windows o Linux de la misma red.

La app busca los cam-ui encendidos de tu casa. La primera vez sale el mismo código en el móvil y en el PC, y dices que sí en el PC. Después basta un toque.

- La cámara del móvil, con su micrófono si quieres, también con la pantalla apagada
- La pantalla del móvil, con el sonido de sus apps desde Android 10
- Claqueta para sincronizar todas las cámaras

Todo va cifrado y directo a tu PC. No hay cuenta, ni anuncios, ni servidores.

### Lo que pregunta Google al enviarla
- **Servicios en primer plano** (hay que grabar un vídeo corto de cada uno): `mediaProjection`, comparte la pantalla después de que el usuario toque «Compartir la pantalla» y lo acepte en la ventana de Android; `camera` y `microphone`, comparte la cámara y su sonido después de tocar «Compartir la cámara», y sigue al cambiar de app. Los dos llevan un aviso fijo con «Detener».
- **Seguridad de los datos:** no se recoge ni se comparte ningún dato. La imagen y el sonido van cifrados al PC del usuario, dentro de su red.
- **Acceso para quien la revisa:** hace falta un cam-ui en un PC de la misma red. Conviene adjuntar un vídeo que lo enseñe.
- **Aviso de versión nueva:** la app no se actualiza sola; mira en la web qué versión hay en Google Play y, si es más nueva, enseña un botón que abre su ficha. Cada vez que Google publique una versión hay que poner su número y su nombre en `site/cam-ui-google-play.json` (los dos de `android/VERSION`).
- **Firma:** para que quien ya tiene la app de la web pueda pasar a la de la tienda sin desinstalarla, hay que dar a Google la clave de siempre al activar la firma de Google Play. Si Google crea una nueva, habrá que desinstalar primero.
