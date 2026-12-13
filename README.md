# Screendroid

<p align="center">
  <b>Convierte tu tablet Android en un monitor secundario USB de ultra baja latencia, con audio bidireccional y control táctil.</b><br/>
  <sub>Desarrollado por <b>KorCore Sym</b></sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Android-4.1%2B%20(API%2016%2B)-3DDC84?style=for-the-badge&logo=android&logoColor=white" alt="Android 4.1+" />
  <img src="https://img.shields.io/badge/Versi%C3%B3n-1.2-00E5FF?style=for-the-badge" alt="Versión 1.2" />
  <img src="https://img.shields.io/badge/Python-3.8%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.8+" />
  <img src="https://img.shields.io/badge/Licencia-GPLv3-blue?style=for-the-badge" alt="Licencia GPLv3" />
</p>

<p align="center">
  <a href="#vista-previa"><b>Vista Previa</b></a> &nbsp;&bull;&nbsp;
  <a href="#el-potencial-de-screendroid"><b>Potencial</b></a> &nbsp;&bull;&nbsp;
  <a href="#tabla-de-versiones-y-compatibilidad"><b>Versiones</b></a> &nbsp;&bull;&nbsp;
  <a href="#descargas"><b>Descargas</b></a> &nbsp;&bull;&nbsp;
  <a href="#tutorial-guiado-paso-a-paso"><b>Tutorial Guiado</b></a> &nbsp;&bull;&nbsp;
  <a href="#empresa-creadora-y-licencia"><b>KorCore Sym</b></a>
</p>

---

## Vista Previa

### Pestaña OSD Lateral Translúcida y Menú Desplegable en Pantalla
<p align="center">
  <img src="docs/osd_tab_v111.png" width="46%" alt="Screendroid - Pestaña OSD casi transparente acoplada al borde medio derecho" />
  &nbsp;&nbsp;
  <img src="docs/osd_menu_v111.png" width="46%" alt="Screendroid - Panel OSD desplegado con telemetría y controles en vivo" />
</p>

### Interfaz Android (Conexión, Ajustes y Guía Integrada)
<p align="center">
  <img src="docs/app_main_v111.png" width="30%" alt="Screendroid - Panel principal de conexión y modos USB" />
  &nbsp;&nbsp;
  <img src="docs/app_settings_v111.png" width="30%" alt="Screendroid - Ajustes de audio nativo de Windows, orientación y contador FPS" />
  &nbsp;&nbsp;
  <img src="docs/app_guide_v111.png" width="30%" alt="Screendroid - Guía multiplataforma y exportador del script PC" />
</p>

### Interfaz Gráfica para Windows v1.1.3 (`ScreendroidHost.exe` Beta · Estable)
<p align="center">
  <img src="docs/screendroid_host_v113.png" width="55%" alt="Screendroid v1.1.3 - Interfaz gráfica para Windows con telemetría en vivo, 5.6 ms de latencia, reinicio de búfer y selector aislado de dispositivo Android" />
</p>

### Consola del Host PC en Ejecución (la terminal)
<p align="center">
  <img src="docs/host_console_v111.png" width="90%" alt="Consola Windows PowerShell ejecutando Screendroid Host a 60.0 FPS con audio WASAPI loopback y Vol.Win Sync" />
</p>

---

## El Potencial de Screendroid

Muchas tablets antiguas quedan guardadas en un cajón porque las aplicaciones modernas dejan de ser compatibles con **Android 4.1 / 4.2**. **Screendroid** nace precisamente para romper esa barrera: está compilado de forma nativa para **API 16+** sin librerías pesadas, exprimiendo al máximo el hardware clásico mediante `SurfaceView`, decodificación por hardware y compresión paralela por cable USB.

En lugar de depender del Wi-Fi (que añade latencia y cortes), transmite directamente por el cable USB logrando **entre 30 y 60 FPS estables** con respuesta inmediata:

- **Segundo monitor extendido real**: Arrastra ventanas, chats, documentación, líneas de tiempo o monitores de rendimiento desde Windows, Linux o macOS hacia tu tablet.
- **Pipeline de video Turbo en 3 etapas**: El host para PC ([`usb_display_host.py`](app/src/main/assets/pc_host/usb_display_host.py)) separa la **captura**, la **codificación multi-hilo** (`PyTurboJPEG` SIMD / `OpenCV` / `Pillow` o `H.264` con `ffmpeg`) y el **envío USB**, evitando cuellos de botella.
- **Ajuste inteligente sin bandas negras**: Detecta automáticamente la resolución nativa de tu tablet y adapta la proporción del monitor secundario en Windows, dibujando además el **puntero real del mouse** con precisión.
- **Audio bidireccional por el mismo cable USB**:
  - **PC ➔ Tablet**: Escucha el audio del sistema de tu PC en los altavoces o auriculares de la tablet usando captura **WASAPI Loopback** con remuestreo automático a **44.1 kHz** compatible con Android clásico.
  - **Tablet ➔ PC**: Usa el micrófono integrado de la tablet como entrada de audio en tu computador (compatible con **VB-Cable** para Discord, Zoom, OBS, etc.).
- **Pantalla táctil interactiva (Retrocanal)**: Toca, arrastra, haz clic derecho (toque con 2 dedos) o desplázate verticalmente (deslizar 2 dedos) directamente desde la tablet para controlar tu PC.
- **Orientación adaptada a tu cable**: Elige en ajustes entre **Horizontal invertida (180°)** —activada por defecto, ideal si el cable USB entra por la izquierda—, **Horizontal normal** o **Automática por sensor**.

---

## Tabla de Versiones y Compatibilidad

### Historial de Versiones

| Versión | Estado | Fecha | Compatibilidad | Novedades Principales | Descarga |
| :---: | :---: | :---: | :---: | :--- | :---: |
| **v1.2** | ![Estable](https://img.shields.io/badge/Estado-Estable-2EA44F?style=flat-square) | Dic 2026 | ![API 16+](https://img.shields.io/badge/Android-4.1%2B%20(API%2016)-3DDC84?style=flat-square&logo=android&logoColor=white) | • **Aislamiento USB completo (ADB privado `:5039` + filtro AOA)**: nunca toca el servidor ADB global (`5037`) ni envía sondas AOA a ESP32, CP210x, CH340, FTDI, HID o hubs<br/>• **Bandeja del sistema al minimizar + menor lag**: `ScreendroidHost.exe` se oculta junto al reloj con menú rápido, pausa animaciones al estar en segundo plano, prioridad `ABOVE_NORMAL` sin *throttling* EcoQoS, GIL `1 ms` e instancia única<br/>• **Serial fijado persistente, reconexión rápida estricta y ventana de gracia de 8 s en Android** *(ver [`CHANGELOG.md`](CHANGELOG.md))* | [![APK v1.2](https://img.shields.io/badge/Descargar-APK_v1.2-00E5FF?style=for-the-badge&logo=android&logoColor=black)](https://github.com/korporl350-cell/Screendroid/raw/HEAD/releases/Screendroid-v1.2.apk) |
| **v1.1.3** | ![Anterior](https://img.shields.io/badge/Estado-Anterior-6E7681?style=flat-square) | Dic 2026 | ![API 16+](https://img.shields.io/badge/Android-4.1%2B%20(API%2016)-3DDC84?style=flat-square&logo=android&logoColor=white) | • **Medidor de latencia en tiempo real (ms)** en la barra KPI superior y **reinicio rápido del búfer H.264/MJPEG (`[B]`)** sincronizado PC ↔ tablet (`FLAG_FLUSH_DECODER`)<br/>• **Motor ADB aislado (`-s serial`)**: selector **Dispositivo Android** visible para operar solo con el equipo elegido sin choques USB, `forward --remove` al detener y **`adb kill-server`** al cerrar<br/>• Nuevo modo de escala **Estirar** (pantalla completa por GPU), corrección de tacto en **Llenar**, perfil experimental **120 FPS (`[F]`)** y `ScreendroidHost.exe` **GUI Windows (Beta · estable)** redimensionable con atajos `1–9, A, B, W, C, F, R` *(ver [`CHANGELOG.md`](CHANGELOG.md))* | [![APK v1.1.3](https://img.shields.io/badge/Descargar-APK_v1.1.3-6E7681?style=for-the-badge&logo=android&logoColor=white)](https://github.com/korporl350-cell/Screendroid/raw/HEAD/releases/Screendroid-v1.1.3.apk) |
| **v1.1.2** | ![Anterior](https://img.shields.io/badge/Estado-Anterior-6E7681?style=flat-square) | Dic 2026 | ![API 16+](https://img.shields.io/badge/Android-4.1%2B%20(API%2016)-3DDC84?style=flat-square&logo=android&logoColor=white) | • **Hotfix pantalla negra H.264 (`ffmpeg`)**: *Access Units* en 1 *slice*, `SPS/PPS` (`csd-0`/`csd-1`), espera de *keyframe* IDR y alineación a 16 px<br/>• **`--codec auto`** prioriza **MJPEG Turbo** por defecto + atajo **`[C]`** en vivo para alternar MJPEG / H.264 *(ver [`CHANGELOG.md`](CHANGELOG.md))* | [![APK v1.1.2](https://img.shields.io/badge/Descargar-APK_v1.1.2-6E7681?style=for-the-badge&logo=android&logoColor=white)](https://github.com/korporl350-cell/Screendroid/raw/HEAD/releases/Screendroid-v1.1.2.apk) |
| **v1.1.1** | ![Anterior](https://img.shields.io/badge/Estado-Anterior-6E7681?style=flat-square) | Dic 2026 | ![API 16+](https://img.shields.io/badge/Android-4.1%2B%20(API%2016)-3DDC84?style=flat-square&logo=android&logoColor=white) | • Pestaña OSD casi transparente acoplada al borde medio derecho con auto-repliegue (4s) y opción de **Contador FPS** en vivo en pantalla<br/>• Sincronización de volumen/mute nativo de Windows activable en vivo (`[W]`, Ajustes y OSD)<br/>• Captura GDI `SRCCOPY` sin parpadeo del puntero en Windows, tamaño de cursor corregido en tablet, bug de doble ganancia WASAPI corregido y limpieza de código | [![APK v1.1.1](https://img.shields.io/badge/Descargar-APK_v1.1.1-6E7681?style=for-the-badge&logo=android&logoColor=white)](https://github.com/korporl350-cell/Screendroid/raw/HEAD/releases/Screendroid-v1.1.1.apk) |
| **v1.1** | ![Anterior](https://img.shields.io/badge/Estado-Anterior-6E7681?style=flat-square) | Dic 2026 | ![API 16+](https://img.shields.io/badge/Android-4.1%2B%20(API%2016)-3DDC84?style=flat-square&logo=android&logoColor=white) | • Auditoría completa y corrección de reconexión TCP/audio/SurfaceSyncGroup<br/>• Banner ASCII **KorCore Sym**, versión y licencia GNU GPLv3 visibles en host y ajustes<br/>• Eliminado aviso `DeprecationWarning` de `mss` y fugas de recursos | [![APK v1.1](https://img.shields.io/badge/Descargar-APK_v1.1-6E7681?style=for-the-badge&logo=android&logoColor=white)](https://github.com/korporl350-cell/Screendroid/raw/HEAD/releases/Screendroid-v1.1.apk) |
| **v1.0** | ![Anterior](https://img.shields.io/badge/Estado-Anterior-6E7681?style=flat-square) | Dic 2026 | ![API 16+](https://img.shields.io/badge/Android-4.1%2B%20(API%2016)-3DDC84?style=flat-square&logo=android&logoColor=white) | Lanzamiento inicial **Screendroid** por **KorCore Sym**: Video Turbo Multi-Hilo (`MJPEG` / `H.264`), audio bidireccional WASAPI + micrófono, cursor en pantalla secundaria, control táctil y giro 180°. | [Ver `releases/`](releases) |

### Matriz de Modos de Conexión

| Transporte USB | Velocidad / Latencia | Requisito en Tablet | Recomendado para... |
| :--- | :---: | :--- | :--- |
| **ADB Forward** (`--mode adb`) | ![Ultra Baja](https://img.shields.io/badge/Latencia-Ultra_Baja-00C853?style=flat-square) | Activar *Depuración USB* | **Uso diario en Windows / Linux / macOS** (tablets Android 4.1/4.2+) |
| **USB Tethering / RNDIS** (`--mode tcp` / `udp`) | ![Muy Alta](https://img.shields.io/badge/Velocidad-Muy_Alta-00B0FF?style=flat-square) | Activar *Anclaje USB* | Evitar drivers ADB usando red directa por cable |
| **USB AOA** (`--mode aoa`) | ![Directo USB](https://img.shields.io/badge/Bus-USB_Directo-AA00FF?style=flat-square) | Ninguno (auto-apertura) | Conexión plug-and-play con `libusb` / `pyusb` |

### Comparativa de Códecs de Video

| Códec | Motor PC / Android | Ventaja Principal | Cuándo Elegirlo |
| :--- | :--- | :--- | :--- |
| **MJPEG Turbo** | `PyTurboJPEG` SIMD / `BitmapFactory` | Mínima latencia de entrada y máxima fluidez | Tablets Android 4.1/4.2 o CPU/GPU modestas *(recomendado)* |
| **H.264 Hardware** | `ffmpeg` / `MediaCodec` | Menor ancho de banda USB en alta resolución | Tablets modernas o cables USB con ancho de banda limitado |

---

## Descargas

Elige tu sistema operativo. Necesitas instalar el **APK** en tu tablet Android y ejecutar el **Host** en tu computador:

### Windows (10 / 11 — x64)

| Archivo | Descripción | Descarga | Ver |
| :--- | :--- | :---: | :---: |
| **App Android** (`Screendroid-v1.2.apk`) | Instalador para tablet/teléfono (Android 4.1–16) | [![Descargar APK](https://img.shields.io/badge/APK-v1.2-00E5FF?style=for-the-badge&logo=android&logoColor=black)](https://github.com/korporl350-cell/Screendroid/raw/HEAD/releases/Screendroid-v1.2.apk) | [Archivo](releases/Screendroid-v1.2.apk) |
| **Host PC** (`ScreendroidHost.exe`) ![Beta estable](https://img.shields.io/badge/Interfaz-Beta_%C2%B7_Estable-0E7490?style=flat-square) | **Interfaz gráfica (Beta · estable)** con **ADB privado aislado (`:5039`)**, protección **AOA** para ESP32/UART, serial fijado persistente, **Latencia (ms)**, **Reinicio de búfer `[B]`** y **`adb.exe` incluido** | [![Descargar EXE](https://img.shields.io/badge/EXE-Windows_x64-0078D6?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/korporl350-cell/Screendroid/releases/download/v1.2/ScreendroidHost.exe) | [Releases](https://github.com/korporl350-cell/Screendroid/releases) |
| **Script Python** (`usb_display_host.py`) | Alternativa editable *(opcional, requiere Python 3.8+)* | [![Descargar PY](https://img.shields.io/badge/Script-.PY-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://github.com/korporl350-cell/Screendroid/raw/HEAD/app/src/main/assets/pc_host/usb_display_host.py) | [Código](app/src/main/assets/pc_host/usb_display_host.py) |

### Linux (X11 / Wayland)

| Archivo | Descripción | Descarga | Ver |
| :--- | :--- | :---: | :---: |
| **App Android** (`Screendroid-v1.2.apk`) | Instalador para tablet/teléfono (Android 4.1–16) | [![Descargar APK](https://img.shields.io/badge/APK-v1.2-00E5FF?style=for-the-badge&logo=android&logoColor=black)](https://github.com/korporl350-cell/Screendroid/raw/HEAD/releases/Screendroid-v1.2.apk) | [Archivo](releases/Screendroid-v1.2.apk) |
| **Script Host** (`usb_display_host.py`) | Requiere `python3` y `adb` (`android-tools-adb`) | [![Descargar PY](https://img.shields.io/badge/Script-.PY-FCC624?style=for-the-badge&logo=linux&logoColor=black)](https://github.com/korporl350-cell/Screendroid/raw/HEAD/app/src/main/assets/pc_host/usb_display_host.py) | [Código](app/src/main/assets/pc_host/usb_display_host.py) |

### macOS (Intel / Apple Silicon)

| Archivo | Descripción | Descarga | Ver |
| :--- | :--- | :---: | :---: |
| **App Android** (`Screendroid-v1.2.apk`) | Instalador para tablet/teléfono (Android 4.1–16) | [![Descargar APK](https://img.shields.io/badge/APK-v1.2-00E5FF?style=for-the-badge&logo=android&logoColor=black)](https://github.com/korporl350-cell/Screendroid/raw/HEAD/releases/Screendroid-v1.2.apk) | [Archivo](releases/Screendroid-v1.2.apk) |
| **Script Host** (`usb_display_host.py`) | Requiere `python3` y `brew install android-platform-tools` | [![Descargar PY](https://img.shields.io/badge/Script-.PY-555555?style=for-the-badge&logo=apple&logoColor=white)](https://github.com/korporl350-cell/Screendroid/raw/HEAD/app/src/main/assets/pc_host/usb_display_host.py) | [Código](app/src/main/assets/pc_host/usb_display_host.py) |

<p align="center">
  <a href="CHANGELOG.md"><b>Historial de cambios</b></a> &nbsp;&bull;&nbsp;
  <a href="app"><b>Código fuente</b></a> &nbsp;&bull;&nbsp;
  <a href="https://github.com/korporl350-cell/Screendroid/releases"><b>GitHub Releases</b></a> &nbsp;&bull;&nbsp;
  <a href="https://github.com/korporl350-cell/Screendroid/actions"><b>Actions (.exe)</b></a>
</p>

> **Notas de descarga:**
> - **Script `.py`**: si tu navegador abre el texto en lugar de descargarlo, pulsa `Ctrl + S` (o `Cmd + S` en macOS) para guardarlo como `usb_display_host.py`, o expórtalo directo desde la app (**Guía y Script PC ➔ Exportar / Compartir `.py`**).
> - **Ejecutable `.exe` (Beta · estable)**: la interfaz gráfica de Windows está en fase **Beta**, pero es **estable hasta el momento** (si lo prefieres, puedes usar `--cli` para el modo clásico por consola o descargar `usb_display_host.py`). Se compila automáticamente en **[GitHub Actions](https://github.com/korporl350-cell/Screendroid/actions)** y se adjunta al **[Release](https://github.com/korporl350-cell/Screendroid/releases)**. Si Windows SmartScreen muestra un aviso la primera vez, pulsa *Más información ➔ Ejecutar de todas formas*.

---

## Tutorial Guiado Paso a Paso

Sigue esta guía en orden para dejar **Screendroid** funcionando en menos de 5 minutos.

### Paso 1: Prepara tu Computador (Host)

> **Opción rápida Windows (sin instalar Python ni ADB):** descarga **[`ScreendroidHost.exe`](https://github.com/korporl350-cell/Screendroid/releases/download/v1.2/ScreendroidHost.exe)** *(interfaz gráfica **Beta · estable** — también disponible en **[Releases](https://github.com/korporl350-cell/Screendroid/releases)**)* y haz doble clic (incluye `adb.exe`; si Windows SmartScreen avisa la primera vez, pulsa *Más información ➔ Ejecutar de todas formas*). Si prefieres usar el `.py`, sigue los pasos 1–3:

1. Descarga e instala **[Python 3.8 o superior](https://www.python.org/downloads/)** (en Windows, marca *"Add Python to PATH"* durante la instalación).
2. Instala **[Android SDK Platform Tools (ADB)](https://developer.android.com/tools/releases/platform-tools)** si aún no tienes el comando `adb` en tu sistema.
3. Instala las librerías de Python ejecutando esta línea en tu terminal o PowerShell:
   ```bash
   pip install mss pillow pynput pyaudiowpatch PyTurboJPEG
   ```
   > **¿Para qué sirve cada paquete?**
   > - `mss`: Captura la pantalla de Windows/Linux/macOS a altísima velocidad.
   > - `pillow` y `PyTurboJPEG`: Comprimen cada fotograma usando instrucciones SIMD Turbo para lograr los máximos FPS posibles.
   > - `pynput`: Recibe tus toques desde la tablet y mueve/hace clic con el cursor en el PC.
   > - `pyaudiowpatch`: Captura el sonido de Windows (WASAPI Loopback) para enviarlo por USB a la tablet.

4. *(Solo si aún no tienes un segundo monitor físico conectado)* Crea un **Monitor 2 Virtual**:
   - **Windows 10 / 11**: Descarga e instala el **[Virtual Display Driver (VDD)](https://github.com/VirtualDrivers/Virtual-Display-Driver/releases)** (o ejecútalo con `winget install --id=VirtualDrivers.Virtual-Display-Driver -e`), luego pulsa `Win + P` y selecciona **Extender**.
   - **Linux (X11)**: Añade una salida virtual con `xrandr` (`--right-of`).
   - **macOS**: Usa **BetterDisplay** o **DeskPad** para crear una pantalla virtual extendida.

5. *(Opcional — Usar la tablet como micrófono en Discord/Zoom/OBS)*:
   Descarga e instala **[VB-Audio Virtual Cable](https://vb-audio.com/Cable/)**. El script detectará automáticamente `CABLE Input` y enviará el audio capturado desde la tablet directo hacia ese micrófono virtual. *(Si prefieres escucharlo en tus altavoces, añade `--mic-out speaker`)*.

---

### Paso 2: Instala y Configura Screendroid en tu Tablet

1. Descarga **[Screendroid-v1.2.apk](https://github.com/korporl350-cell/Screendroid/raw/HEAD/releases/Screendroid-v1.2.apk)** e instálalo en tu tablet (habilita *"Orígenes desconocidos"* si es la primera vez).
2. En tu tablet, ve a **Ajustes ➔ Acerca de la tablet** y pulsa 7 veces sobre **Número de compilación** para activar las **Opciones de desarrollador**.
3. Entra a **Opciones de desarrollador** y activa **Depuración USB**.
4. Abre **Screendroid** y verifica tus ajustes iniciales:
   - **Orientación de pantalla**: Por defecto viene en **Horizontal invertida** (cable USB a la izquierda). Si tu cable entra por la derecha, cambia a **Horizontal normal**.
   - **Modo de ajuste**: **Ajustar** conserva todo el escritorio visible sin recortes; **Llenar** ocupa el 100% de la pantalla.
   - **Audio / Vol. nativo Windows / Micrófono / Control táctil**: Activa o desactiva cada función según necesites; el volumen maestro y silencio de Windows se sincronizan por defecto y pueden alternarse en vivo.

---

### Paso 3: Conecta el Cable USB e Inicia la Transmisión

1. Conecta la tablet al PC con un cable USB de datos.
2. Descarga **[`usb_display_host.py`](https://github.com/korporl350-cell/Screendroid/raw/HEAD/app/src/main/assets/pc_host/usb_display_host.py)** *(o ejecuta `ScreendroidHost.exe` en Windows)* y corre en tu terminal:
   ```bash
   python usb_display_host.py --mode adb
   ```
   *(El script configura automáticamente un servidor ADB privado y un `adb forward` con puerto local efímero hacia el puerto `27183` de la tablet).*
3. Si tu tablet muestra el aviso *"¿Permitir depuración USB?"*, marca **"Permitir siempre desde este equipo"** y pulsa **Aceptar**.
4. La pantalla de la tablet abrirá automáticamente el modo monitor mostrando tu **Monitor 2** con el cursor visible.

#### Comandos útiles adicionales
```bash
# Transmitir el Monitor 1 (pantalla principal) en lugar del Monitor 2
python usb_display_host.py --mode adb --monitor 1

# Ajustar calidad y límite de FPS (menor calidad = más fluidez en tablets muy antiguas)
python usb_display_host.py --mode adb --fps 60 --quality 45

# Usar códec H.264 (requiere ffmpeg en el PATH del sistema)
python usb_display_host.py --mode adb --codec h264 --bitrate 3000k

# Probar perfil experimental 120 FPS (requiere monitor Windows/VDD y panel a 120 Hz)
python usb_display_host.py --mode adb --preset-120

# Aislar un dispositivo específico en servidor ADB privado (sin tocar puerto 5037)
python usb_display_host.py --mode adb --serial R52X10ABCDE --adb-port 5039

# Ver todos los dispositivos de audio/micrófono detectados en Windows
python usb_display_host.py --list-audio

# Conectar por USB Tethering / RNDIS sin usar ADB
python usb_display_host.py --mode tcp --host 192.168.42.129
```

---

### Paso 4: Controles en Vivo (PC y Tablet)

#### Atajos de teclado en la consola del PC
| Tecla | Acción en vivo |
| :---: | :--- |
| **`1` .. `9`** | Cambia instantáneamente qué monitor del PC estás viendo en la tablet. |
| **`F`** | Rota en vivo el objetivo de cuadros (**`60 ➔ 90 ➔ 120 FPS`**) sin reiniciar la sesión. |
| **`C`** | Alterna en vivo entre **MJPEG Turbo** y **H.264** (`ffmpeg`) sin reiniciar la sesión. |
| **`B`** | Reinicia rápidamente el búfer del decodificador de video (H.264/MJPEG) sin cerrar la sesión. |
| **`A`** | Enciende o apaga la transmisión de audio del PC hacia la tablet en tiempo real. |
| **`W`** | Alterna en vivo la sincronización del volumen/mute nativo de Windows (Sync vs. Fijo 100%). |
| **`R`** | Reescanea monitores (útil si acabas de activar `Win + P ➔ Extender`). |
| **`Q`** | Detiene la transmisión y restaura la resolución original de Windows. |

#### Gestos táctiles y menú OSD en la Tablet
- **1 dedo (tocar / arrastrar)**: Clic izquierdo y arrastre del ratón en el PC.
- **2 dedos (tocar)**: Clic derecho en la posición actual.
- **2 dedos (deslizar arriba/abajo)**: Rueda del ratón (*scroll* vertical).
- **Pestaña `OSD` lateral (borde medio derecho, casi transparente)**: Permite ver y operar el 100% de la pantalla sin estorbar; al tocarla despliega la telemetría (**FPS, latencia en ms, bitrate en kbps, resolución**) y controles en vivo (Audio, Vol. Windows, Micrófono, Tacto, Escala, Contador FPS en pantalla y Ajustes), y se repliega automáticamente tras unos segundos de inactividad o al tocar el escritorio.

---

## Solución de Problemas Frecuentes

<details>
<summary><b>Solo veo mi pantalla principal o aparecen bandas negras arriba/abajo</b></summary>

- Pulsa `Win + P` en Windows y asegúrate de haber elegido **Extender** (no *Duplicar*). Si no tienes un segundo monitor conectado, instala el **[Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver/releases)** descrito en el Paso 1.
- Por defecto el script intenta igualar la resolución de tu Monitor 2 a la de la tablet para eliminar bandas negras. Si tu monitor no acepta la resolución exacta, cambia en la tablet a **Escala: Llenar** o pasa `--target-res 1280x800` al script.
</details>

<details>
<summary><b>No escucho el audio del PC en la tablet</b></summary>

- Asegúrate de haber instalado `pyaudiowpatch` (`pip install pyaudiowpatch`) y de que esté activada la casilla **Salida de audio del PC en la tablet**.
- Ejecuta `python usb_display_host.py --list-audio` para verificar tu dispositivo de salida y fuerza uno concreto con `--audio-device <ID>`.
- Comprueba que el volumen multimedia de la tablet no esté silenciado.
</details>

<details>
<summary><b>Quiero más FPS en una tablet antigua</b></summary>

- Instala **`PyTurboJPEG`** (`pip install PyTurboJPEG`), la diferencia frente a Pillow estándar es enorme.
- Baja un poco la calidad JPEG con `--quality 40` o `--quality 45`: reduce drásticamente el peso por USB sin perder legibilidad en texto.
- Usa un puerto **USB 3.0** o un cable USB corto de buena calidad (los cables solo de carga no funcionan o limitan la velocidad).
</details>

---

## Empresa Creadora y Licencia

- **Aplicación**: **Screendroid**
- **Empresa Creadora**: **KorCore Sym**
- **Repositorio Oficial**: **[https://github.com/korporl350-cell/Screendroid](https://github.com/korporl350-cell/Screendroid)**
- **Licencia**: Distribuido bajo la licencia libre **[GNU General Public License v3.0 (GPLv3)](LICENSE)**. Eres libre de usar, estudiar, compartir y mejorar este software, siempre manteniendo las mismas libertades y el código abierto en cualquier obra derivada.
