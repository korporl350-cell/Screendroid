# Screendroid

<p align="center">
  <b>Dale una segunda vida a tu tablet Android como monitor secundario USB de ultra baja latencia, con audio bidireccional y control táctil.</b>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Android-4.1%2B%20(API%2016%2B)-3DDC84?style=for-the-badge&logo=android&logoColor=white" alt="Android 4.1+" />
  <img src="https://img.shields.io/badge/Versi%C3%B3n-1.0-00E5FF?style=for-the-badge" alt="Versión 1.0" />
  <img src="https://img.shields.io/badge/Python-3.8%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.8+" />
  <img src="https://img.shields.io/badge/Licencia-GPLv3-blue?style=for-the-badge" alt="Licencia GPLv3" />
</p>

<p align="center">
  <a href="#-tabla-de-versiones-y-compatibilidad"><b>📊 Versiones</b></a> &nbsp;&bull;&nbsp;
  <a href="#-descargas"><b>📥 Descargas</b></a> &nbsp;&bull;&nbsp;
  <a href="#-el-potencial-de-screendroid"><b>⚡ Potencial</b></a> &nbsp;&bull;&nbsp;
  <a href="#-tutorial-guiado-paso-a-paso"><b>📘 Tutorial Guiado</b></a> &nbsp;&bull;&nbsp;
  <a href="#-autor-y-licencia"><b>👤 Autor</b></a>
</p>

---

## 📱 Vista Previa

### Interfaz Android (Control y Guía Integrada)
<p align="center">
  <img src="docs/screenshot_main.png" width="38%" alt="Screendroid - Panel principal de conexión y modos USB" />
  &nbsp;&nbsp;&nbsp;
  <img src="docs/screenshot_guide.png" width="38%" alt="Screendroid - Guía multiplataforma y exportador del script PC" />
</p>

### Consola del Host PC en Ejecución (50 FPS + Audio WASAPI Activo)
<p align="center">
  <img src="docs/console_host.png" width="90%" alt="Consola Windows PowerShell ejecutando el host a 50.0 FPS con audio WASAPI loopback activo" />
</p>

---

## ⚡ El potencial de Screendroid

Muchas tablets antiguas quedan guardadas en un cajón porque las apps modernas dejan de ser compatibles con **Android 4.1 / 4.2**. **Screendroid** nace precisamente para romper esa barrera: está compilado de forma nativa para **API 16+** sin librerías pesadas, exprimiendo al máximo el hardware clásico mediante `SurfaceView`, decodificación por hardware y compresión paralela por cable USB.

En lugar de depender del Wi-Fi (que añade latencia y cortes), transmite directamente por el cable USB logrando **entre 30 y 60 FPS estables** con respuesta inmediata:

- **Segundo monitor extendido real**: Arrastra ventanas, chats, documentación, líneas de tiempo o monitores de rendimiento desde Windows, Linux o macOS hacia tu tablet.
- **Pipeline de video Turbo en 3 etapas**: El host para PC (`usb_display_host.py`) separa la **captura**, la **codificación multi-hilo** (`PyTurboJPEG` SIMD / `OpenCV` / `Pillow` o `H.264` con `ffmpeg`) y el **envío USB**, evitando cuellos de botella.
- **Ajuste inteligente sin bandas negras**: Detecta automáticamente la resolución nativa de tu tablet y adapta la proporción del monitor secundario en Windows, dibujando además el **puntero real del mouse** con precisión.
- **Audio bidireccional por el mismo cable USB**:
  - **PC ➔ Tablet**: Escucha el audio del sistema de tu PC en los altavoces o auriculares de la tablet usando captura **WASAPI Loopback** con remuestreo automático a **44.1 kHz** compatible con Android clásico.
  - **Tablet ➔ PC**: Usa el micrófono integrado de la tablet como entrada de audio en tu computador (compatible con **VB-Cable** para Discord, Zoom, OBS, etc.).
- **Pantalla táctil interactiva (Retrocanal)**: Toca, arrastra, haz clic derecho (toque con 2 dedos) o desplázate verticalmente (deslizar 2 dedos) directamente desde la tablet para controlar tu PC.
- **Orientación adaptada a tu cable**: Elige en ajustes o mantén la orientación **Horizontal normal**, **Horizontal invertida (180°)** —ideal si el puerto USB queda a la izquierda— o **Automática por sensor**.

---

## 📊 Tabla de Versiones y Compatibilidad

### Historial de Versiones

| Versión | Estado | Fecha | Android Mínimo | Novedades Principales | Descarga |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **v1.0** | 🟢 Estable | Diciembre 2026 | Android 4.1 (API 16) | Lanzamiento inicial bajo marca **Screendroid**: Video Turbo Multi-Hilo (MJPEG / H.264), audio bidireccional WASAPI + micrófono, cursor en pantalla secundaria, control táctil y giro 180° (`Reverse Landscape`). | [⬇️ Release v1.0](https://github.com/KoreCoreSym/Screendroid/releases/latest) |

### Matriz de Modos de Conexión y Códecs

| Método de Transporte | Velocidad / Latencia | Requisitos en Tablet | Ideal para... |
| :--- | :--- | :--- | :--- |
| **ADB Forward (`--mode adb`)** | ⚡ Muy alta / Ultra baja | Activar *Depuración USB* | **Uso diario en Windows / Linux / macOS** (especialmente tablets Android 4.1/4.2). |
| **USB Tethering / RNDIS (`--mode tcp` / `udp`)** | 🚀 Muy alta | Activar *Anclaje USB* en Ajustes | Evitar drivers ADB o aprovechar red directa por cable. |
| **USB AOA (`--mode aoa`)** | 🔌 Directo por bus USB | Ninguno en tablet (auto-apertura) | Conexión plug-and-play si tu equipo tiene `libusb` / `pyusb`. |

| Códec de Video | Ventaja Principal | Cuándo elegirlo |
| :--- | :--- | :--- |
| **MJPEG Turbo (`PyTurboJPEG`)** | Mínima latencia de entrada y máxima fluidez por USB | Tablets Android 4.1/4.2 o CPU/GPU modestas (recomendado con `PyTurboJPEG`). |
| **H.264 (`MediaCodec` + `ffmpeg`)** | Menor ancho de banda USB en resoluciones altas | Equipos modernos o cables USB con ancho de banda limitado. |

---

## 📥 Descargas

Obtén todo lo necesario directamente desde el repositorio oficial:

| Recurso | Descripción | Enlace Directo |
| :--- | :--- | :--- |
| 📱 **Aplicación Android (.APK)** | Instalador universal compatible desde Android 4.1 hasta Android 16. | **[Descargar Último APK](https://github.com/KoreCoreSym/Screendroid/releases/latest)** |
| 💻 **Script Host PC (`.py`)** | Servidor transmisor de video, cursor, audio y tacto en Python. | **[Descargar `usb_display_host.py`](https://github.com/KoreCoreSym/Screendroid/blob/main/app/src/main/assets/pc_host/usb_display_host.py)** |
| 📂 **Código Fuente Completo** | Proyecto Android (Gradle + Kotlin) y script Python bajo licencia GPLv3. | **[Ver Repositorio](https://github.com/KoreCoreSym/Screendroid)** |

> 💡 **Tip**: La app incluye el script `usb_display_host.py` integrado en su interior. Si no quieres descargarlo aparte, abre **Screendroid ➔ Guía y Script PC ➔ Exportar / Compartir `.py`**.

---

## 📘 Tutorial Guiado Paso a Paso

Sigue esta guía en orden para dejar **Screendroid** funcionando en menos de 5 minutos.

### Paso 1: Prepara tu Computador (Host)

1. Asegúrate de tener **Python 3.8 o superior** instalado (en Windows, marca *"Add Python to PATH"* durante la instalación).
2. Instala las dependencias necesarias ejecutando esta línea en tu terminal o PowerShell:
   ```bash
   pip install mss pillow pynput pyaudiowpatch PyTurboJPEG
   ```
   > **¿Para qué sirve cada paquete?**
   > - `mss`: Captura la pantalla de Windows/Linux/macOS a altísima velocidad.
   > - `pillow` y `PyTurboJPEG`: Comprimen cada fotograma usando instrucciones SIMD Turbo para lograr los máximos FPS posibles.
   > - `pynput`: Recibe tus toques desde la tablet y mueve/hace clic con el cursor en el PC.
   > - `pyaudiowpatch`: Captura el sonido de Windows (WASAPI Loopback) para enviarlo por USB a la tablet.

3. *(Solo si aún no tienes un segundo monitor físico conectado)* Crea un **Monitor 2 Virtual**:
   - **Windows 10 / 11**: Instala el driver gratuito **Virtual Display Driver (VDD / IddSampleDriver)**, luego pulsa `Win + P` y selecciona **Extender**.
   - **Linux (X11)**: Añade una salida virtual con `xrandr` (`--right-of`).
   - **macOS**: Usa **BetterDisplay** o **DeskPad** para crear una pantalla virtual extendida.

4. *(Opcional — Usar la tablet como micrófono en Discord/Zoom/OBS)*:
   Instala **[VB-Audio Virtual Cable](https://vb-audio.com/Cable/)**. El script detectará automáticamente `CABLE Input` y enviará la voz capturada desde la tablet directo hacia ese micrófono virtual. *(Si prefieres escucharlo en tus altavoces, añade `--mic-out speaker`)*.

---

### Paso 2: Prepara e Instala Screendroid en tu Tablet

1. Descarga e instala el **APK de Screendroid** en tu tablet (habilita *"Orígenes desconocidos"* si es la primera vez).
2. En tu tablet, ve a **Ajustes ➔ Acerca de la tablet** y pulsa 7 veces sobre **Número de compilación** para activar las **Opciones de desarrollador**.
3. Entra a **Opciones de desarrollador** y activa **Depuración USB**.
4. Abre **Screendroid** en la tablet y revisa tus preferencias iniciales:
   - **Orientación de pantalla**: Si el cable USB queda hacia la **izquierda**, selecciona **Horizontal invertida** para ver la imagen derecha; si queda a la derecha, usa **Horizontal normal**.
   - **Modo de ajuste**: **Ajustar** conserva todo el escritorio visible sin recortes; **Llenar** ocupa el 100% de la pantalla.
   - **Audio / Micrófono / Control táctil**: Activa o desactiva cada función según lo que necesites.

---

### Paso 3: Conecta el Cable USB e Inicia la Transmisión

1. Conecta la tablet al PC con un buen cable USB de datos.
2. Verifica que tengas **ADB** disponible en tu PC (incluido en *Android Platform Tools*) y ejecuta:
   ```bash
   python usb_display_host.py --mode adb
   ```
   *(El propio script configurará el túnel `adb forward tcp:27183 tcp:27183` automáticamente)*.
3. Si tu tablet muestra un aviso *"¿Permitir depuración USB?"*, marca **"Permitir siempre desde este equipo"** y pulsa **Aceptar**.
4. ¡Listo! La app abrirá automáticamente el modo monitor a pantalla completa y verás el **Monitor 2** en tu tablet con el puntero visible.

#### Comandos útiles adicionales
```bash
# Transmitir el Monitor 1 (pantalla principal) en lugar del Monitor 2
python usb_display_host.py --mode adb --monitor 1

# Ajustar calidad y límite de FPS (menor calidad = más fluidez en tablets muy antiguas)
python usb_display_host.py --mode adb --fps 60 --quality 45

# Usar códec H.264 (requiere ffmpeg en el PATH del sistema)
python usb_display_host.py --mode adb --codec h264 --bitrate 3000k

# Ver todos los dispositivos de audio/micrófono detectados en Windows
python usb_display_host.py --list-audio

# Conectar por USB Tethering / RNDIS sin usar ADB
python usb_display_host.py --mode tcp --host 192.168.42.129
```

---

### Paso 4: Controles en Vivo (PC y Tablet)

Mientras estás transmitiendo, puedes controlar todo sin reiniciar el programa:

#### Atajos de teclado en la consola del PC
| Tecla | Acción en vivo |
| :---: | :--- |
| **`1` .. `9`** | Cambia instantáneamente qué monitor del PC estás viendo en la tablet. |
| **`A`** | Enciende o apaga la transmisión de audio del PC hacia la tablet en tiempo real. |
| **`R`** | Reescanea monitores (útil si acabas de activar `Win + P ➔ Extender`). |
| **`Q`** | Detiene la transmisión y restaura la resolución original de Windows. |

#### Gestos táctiles y menú OSD en la Tablet
- **1 dedo (tocar / arrastrar)**: Clic izquierdo y arrastre del ratón en el PC.
- **2 dedos (tocar)**: Clic derecho en la posición actual.
- **2 dedos (deslizar arriba/abajo)**: Rueda del ratón (*scroll* vertical).
- **Botón flotante `OSD` (esquina superior derecha)**: Muestra telemetría en vivo (**FPS, latencia en ms, bitrate en kbps, resolución**) y permite alternar Audio, Micrófono, Control Táctil, Escala o volver a Ajustes al instante.

---

## ❓ Solución de Problemas Frecuentes

<details>
<summary><b>Solo veo mi pantalla principal o aparecen bandas negras arriba/abajo</b></summary>

- Pulsa `Win + P` en Windows y asegúrate de haber elegido **Extender** (no *Duplicar*). Si no tienes un segundo monitor conectado, instala el *Virtual Display Driver (VDD)* descrito en el Paso 1.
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

## 👤 Autor y Licencia

- **Autor**: Desarrollado por **KoreCore Sym**
- **Licencia**: Distribuido bajo la licencia libre **GNU General Public License v3.0 (GPLv3)**. Consulta el archivo [`LICENSE`](LICENSE) para conocer todos los detalles: eres libre de usar, estudiar, compartir y mejorar este software, siempre manteniendo las mismas libertades en cualquier obra derivada.
