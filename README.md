# Screendroid

<p align="center">
  <b>Convierte tu vieja tablet Android en un monitor secundario USB de ultra baja latencia</b>
</p>

<p align="center">
  <a href="#descarga"><b>📥 Descargar APK</b></a> &nbsp;&bull;&nbsp;
  <a href="#características"><b>✨ Características</b></a> &nbsp;&bull;&nbsp;
  <a href="#instalación"><b>🚀 Guía de Instalación</b></a> &nbsp;&bull;&nbsp;
  <a href="#autor"><b>👤 Autor</b></a>
</p>

---

## 📱 Vista Previa
*(Aquí puedes agregar capturas de pantalla de la app en funcionamiento)*
<p align="center">
  <img src="docs/screenshot_main.png" width="45%" alt="Screendroid Principal" />
  <img src="docs/screenshot_display.png" width="45%" alt="Screendroid Monitor" />
</p>

---

## 🚀 Descarga y Versiones

Puedes obtener la última versión estable de **Screendroid** directamente desde los siguientes enlaces:

- 📥 **[Descargar APK (Última Versión Estable)](https://github.com/KoreCoreSym/Screendroid/releases/latest)**
- 💻 **[Descargar Script Host para PC (usb_display_host.py)](https://github.com/KoreCoreSym/Screendroid/blob/main/app/src/main/assets/pc_host/usb_display_host.py)**
- 📂 **[Repositorio Oficial en GitHub](https://github.com/KoreCoreSym/Screendroid)**

---

## ✨ Características Principales

- **Compatibilidad Extrema (API 16+)**: Diseñado para funcionar desde **Android 4.1 / Jelly Bean** en adelante, dando una segunda vida útil a tablets olvidadas.
- **Rendimiento Óptimo**: Transmisión de video fluida mediante USB (AOA, ADB Forward o Red RNDIS/Ethernet) con soporte multihilo y compresión optimizada.
- **Audio Bidireccional**:
  - **PC -> Tablet**: Transmisión de audio del sistema (WASAPI Loopback con remuestreo automático a 44.1 kHz).
  - **Tablet -> PC**: Captura de micrófono de la tablet hacia el PC.
- **Retrocanal Táctil**: Controla tu PC directamente desde la pantalla táctil de la tablet (toques, arrastres, clic derecho con dos dedos y scroll).
- **Orientación Personalizada**: Soporte nativo para modo horizontal invertido (*Reverse Landscape*), perfecto para tablets con el puerto USB en el lateral izquierdo.

---

## 🛠️ Guía Rápida de Configuración

### 1. En tu Computador (Host)
Requiere Python 3 instalado. Instala las librerías necesarias con:
```bash
pip install mss pillow pynput pyaudiowpatch PyTurboJPEG
```

Conecta tu tablet por USB (con Depuración USB habilitada si usas ADB) y ejecuta:
```bash
python usb_display_host.py --mode adb
```

### 2. En tu Tablet (Android)
1. Instala el APK de **Screendroid**.
2. Conecta el cable USB al computador.
3. ¡Listo! La app detectará la conexión y comenzará a actuar como segundo monitor.

---

## 👤 Autor

Creado y desarrollado con ❤️ por **KoreCore Sym**.

---

## 📄 Licencia
Este proyecto se distribuye bajo la licencia MIT. Consulta el archivo `LICENSE` para más detalles.
