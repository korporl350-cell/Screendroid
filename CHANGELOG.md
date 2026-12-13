# Changelog

Todos los cambios relevantes de **Screendroid** (KorCore Sym) se documentan en este archivo siguiendo [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y [Versionado Semántico](https://semver.org/lang/es/).

## [1.2] - 2026-12-13

### Añadido
- **Servidor ADB privado y aislado (`5039–5049`)**: Screendroid ya nunca usa ni cierra el servidor ADB global (`5037`) de Android Studio, VS Code o PlatformIO. Usa puerto local efímero para `adb forward`, desactiva el escaneo de emuladores (`ADB_LOCAL_TRANSPORT_MAX_PORT=0`) y al cerrar elimina solo su regla y su propio servidor.
- **Protección de periféricos USB en modo Directo (AOA)**: lista de bloqueo automática de VID/clases para ESP32 (`0x303A`), CP210x (`0x10C4`), CH340/CH9102 (`0x1A86`), FTDI (`0x0403`), Prolific, Arduino, STM32, Teensy, RP2040, HID, audio y hubs USB, evitando desconexiones o reinicios al compilar/conectar placas.
- **Serial fijado persistente y reconexión rápida estricta**: la GUI recuerda la tablet favorita en `host_config.json`, nunca cambia silenciosamente a otro teléfono conectado si la tablet cae, y reconecta en ráfagas (`0.25s → 0.5s → 1.0s → 1.5s`) únicamente al mismo serial fijado.
- **Controles de aislamiento en Windows GUI**: indicador `ADB :<puerto>`, botón **Olvidar** dispositivo fijado, resumen de aislamiento y botón **Reiniciar ADB privado** en *Opciones avanzadas*.
- **Ventana de gracia de 8 segundos en Android**: ante microcortes USB, `StreamSessionManager` silencia audio/micrófono y conserva el último cuadro en el `SurfaceView` con un aviso sutil **Reconectando señal USB…**, reanudando al instante cuando regresa el enlace.
- **Bandeja del sistema en Windows (`pystray`)**: al minimizar `ScreendroidHost.exe`, la ventana se oculta de la barra de tareas y queda en segundo plano junto al reloj con menú rápido (*Abrir, Conectar/Detener, Reiniciar búfer, Audio PC, Salir*) y tooltip de estado/FPS en vivo.
- **Menor lag y mayor estabilidad en Windows**: nueva clase `WindowsStreamPriority` (`ABOVE_NORMAL_PRIORITY_CLASS`, desactivación de ahorro/throttling EcoQoS y cambio de hilo GIL a `1 ms` durante la transmisión), caché de etiquetas KPI, pausa de animaciones/gráfico FPS al estar minimizado y bloqueo de instancia única.
- **Fijado por puerto USB físico (`usb:...`) y `transport_id` (`-t`)**: al conectar, Screendroid guarda y muestra el puerto físico de la tablet (ADB y AOA), desactiva el escaneo mDNS (`ADB_MDNS=0`), evita consultar otros puertos/dispositivos en AOA, y tolera bloqueos temporales de envío (~6 s) y espera `PONG` de 8 s para no perder señal cuando Windows instala o enumera un ESP32.
- **Cierre forzado limpio de ADB privado y procesos hijos**: al salir de la GUI o CLI se bloquean nuevos escaneos en segundo plano (sin carreras de reinicio), se cierran procesos hijos (`ffmpeg`), se ejecuta `adb -P <puerto> kill-server` y, si sigue abierto en Windows, se termina el PID del puerto privado y el `adb.exe` propio de Screendroid sin tocar el ADB global (`5037`) de los IDEs.
- **Desactivación de inicio automático accidental**: la GUI de Windows solo arranca la transmisión automáticamente si se pasa `--autostart`, y mejora la detección de dispositivos (`unauthorized` / `no permissions`).

---

## [1.1.3] - 2026-12-09

### Añadido
- **Medidor de latencia en tiempo real (ms)**: nueva 4.ª tarjeta KPI junto a *FPS*, *Resolución* y *Mbps* en `ScreendroidHost.exe`, calculada con precisión sub-milisegundo vía `TYPE_PING` / `TYPE_PONG` y clasificada por estado (*Óptima*, *Fluida*, *Media*, *Alta*).
- **Reinicio rápido del búfer de video (`[B]`)**: nuevo botón junto a *Conectar / Detener* (y tecla **`[B]`**) que limpia al instante los búferes pendientes en PC y envía `FLAG_FLUSH_DECODER` a la tablet para reiniciar `H264HardwareDecoder` (`MediaCodec.flush()` + nuevo *keyframe*) o `MjpegSurfaceDecoder` sin cortar la sesión.
- **Motor ADB aislado por dispositivo seleccionado (`-s serial`)**: selector **Dispositivo Android** siempre visible en Windows y soporte `--serial` en CLI para operar exclusivamente sobre el equipo elegido sin activar ni chocar con la depuración USB de otros Android conectados.
- **Cierre limpio sin procesos residuales**: al detener se elimina únicamente el `adb forward --remove` del serial activo y al cerrar la app Windows se ejecuta **`adb kill-server`** automáticamente.
- **Modo de escala Estirar, 120 FPS experimental e interfaz Windows renovada**: modo **Estirar** sin recortes ni distorsión táctil en **Llenar**, diagnóstico VSync + selector `60/90/120 FPS` (`[F]`), y ventana Windows autoajustable/redimensionable (**Beta · estable**) con atajos `1–9, A, B, W, C, F, R`.

---

## [1.1.2] - 2026-12-06 (Hotfix)

### Corregido
- **Pantalla negra al activarse H.264 automáticamente con `ffmpeg`**: tras reiniciar Windows con `ffmpeg` en el `PATH`, `--codec auto` cambiaba de MJPEG a H.264 (`libx264` con `-tune zerolatency` y `4` hilos), dividiendo cada cuadro en 4 *slices* (~240 FPS reportados) y haciendo que la cola descartara los primeros *slices* de cada fotograma clave IDR.
  - Configurado `libx264` en modo **single-slice** (`slices=1:sliced-threads=0:repeat-headers=1`) y lectura de pipe sin acumulación (`read1`).
  - Añadido ensamblador de *Access Units* Annex-B (`H264AccessUnitAssembler`) que agrupa `SPS+PPS` y reconstruye fotogramas completos descartando NALs SEI/filler.
  - Alineación automática de resolución H.264 a múltiplos de 16 px (ej. `800x450` ➔ `800x448`) para compatibilidad con `MediaCodec` en Android 4.1–4.4 (API 16–19).
- **Decodificador H.264 en Android (`H264HardwareDecoder`)**: inyección de `csd-0`/`csd-1` directamente en `MediaFormat`, sincronización segura de `cachedSpsPps`, espera obligatoria de *keyframe* IDR tras iniciar o perder paquetes y verificación de tamaño antes de copiar al buffer.
- **Bucle de reconfiguración y tiempo de espera inicial**: `adb forward` ampliado de 5 s a 12 s para arranques en frío, pausa breve tras cambiar la resolución del monitor virtual (`\\.\DISPLAY8`) y respaldo automático a MJPEG si falla la captura en H.264.
- **Consola host PC**: eliminada la etiqueta redundante `| Vol Windows: Sync` en el banner de audio.

### Cambiado
- **`--codec auto`** prioriza nuevamente **MJPEG Turbo** por defecto para máxima estabilidad y compatibilidad universal (API 16+); H.264 sigue disponible con `--codec h264`.

### Añadido
- Atajo de teclado **`[C]`** en la consola del PC para alternar en vivo entre **MJPEG Turbo** y **H.264 (`ffmpeg`)** sin reiniciar la sesión.

---

## [1.1.1] - 2026-12-06

### Añadido
- Pestaña **OSD** casi transparente acoplada al borde medio derecho de la pantalla con auto-repliegue (4 s) para aprovechar el 100% del área útil.
- Sincronización activable de volumen maestro y silencio nativo de Windows (tecla **`[W]`**, Ajustes y menú OSD).
- Opción de **Contador de FPS** en vivo en la esquina superior izquierda (Ajustes y OSD).
- Nuevas capturas de pantalla actualizadas en `docs/`.

### Corregido
- Error `ValueError: badly formed help string` en Python 3.14 con `--no-win-volume` (`100%%`).
- Doble ganancia en la conversión WASAPI `Float32` 48 kHz ➔ `PCM16` 44.1 kHz.
- Parpadeo del cursor en la pantalla principal de Windows (captura GDI con `SRCCOPY` sin `CAPTUREBLT`) y escala exagerada del puntero en la tablet.
- Limpieza de código muerto y pruebas unitarias.

---

## [1.1.0] - 2026-12

### Añadido
- Banner ASCII **KorCore Sym**, versión y licencia **GNU GPLv3** visibles en host PC y pantalla de ajustes.

### Corregido
- Auditoría completa y estabilidad de reconexión TCP, audio y `SurfaceSyncGroup`.
- Eliminado aviso `DeprecationWarning` de `mss` y fugas de recursos.

---

## [1.0.0] - 2026-12

### Añadido
- Lanzamiento inicial de **Screendroid** por **KorCore Sym**: transmisión USB multi-hilo (`MJPEG` / `H.264`), audio bidireccional WASAPI + micrófono, puntero real en monitor secundario, control táctil y giro 180° para Android 4.1+ (API 16+).
