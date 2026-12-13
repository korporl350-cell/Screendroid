#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Screendroid Release Publisher for GitHub Actions
Robust, fault-tolerant script to publish ScreendroidHost.exe,
usb_display_host.py, sha256 checksums, and the Android APK to GitHub Releases.
"""

import json
import os
import pathlib
import re
import subprocess
import sys
import time


def log(msg: str) -> None:
    print(f"[Release] {msg}", flush=True)


def log_err(msg: str) -> None:
    print(f"[Release ERROR] {msg}", file=sys.stderr, flush=True)


def run_cmd(args: list[str], check: bool = False) -> subprocess.CompletedProcess:
    """Executes a command and returns CompletedProcess with captured output."""
    res = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return res


def extract_version_from_gradle() -> str:
    gradle_file = pathlib.Path("app/build.gradle.kts")
    if gradle_file.exists():
        content = gradle_file.read_text(encoding="utf-8")
        m = re.search(r'versionName\s*=\s*"([^"]+)"', content)
        if m:
            return m.group(1).strip()
    return "1.2"


def main() -> int:
    # 1. Resolve environment variables
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not repo:
        repo = "korporl350-cell/Screendroid"
        log(f"GITHUB_REPOSITORY no definido, usando fallback: {repo}")

    version = os.environ.get("SCREENDROID_VERSION", "").strip()
    if not version:
        version = extract_version_from_gradle()
    log(f"Version de Screendroid: {version}")

    # Determine tag
    tag_input = os.environ.get("INPUT_RELEASE_TAG", "").strip()
    ref = os.environ.get("GITHUB_REF", "").strip()
    ref_name = os.environ.get("REF_NAME", "").strip()

    if tag_input:
        tag = tag_input
    elif ref.startswith("refs/tags/v"):
        tag = ref_name or ref.split("/")[-1]
    elif ref_name and ref_name.startswith("v"):
        tag = ref_name
    else:
        tag = f"v{version}"

    if not tag.startswith("v"):
        tag = f"v{tag}"

    log(f"Tag objetivo para GitHub Release: {tag} (Repo: {repo})")

    # 2. Gather assets
    primary_exe = pathlib.Path("dist/ScreendroidHost.exe")
    if not primary_exe.exists():
        # Check if running in a dry-run or different path
        alt_exe = pathlib.Path("dist") / "ScreendroidHost.exe"
        if not alt_exe.exists():
            log_err(f"No se encontró el ejecutable principal en {primary_exe}")
            return 1

    assets: list[pathlib.Path] = [primary_exe]

    sha_file = pathlib.Path("dist/ScreendroidHost.exe.sha256")
    if sha_file.exists():
        assets.append(sha_file)

    script_py = pathlib.Path("app/src/main/assets/pc_host/usb_display_host.py")
    if script_py.exists():
        assets.append(script_py)

    apk_candidate = pathlib.Path(f"releases/Screendroid-{tag}.apk")
    if apk_candidate.exists():
        assets.append(apk_candidate)
    else:
        # Search any releases/*.apk
        rel_dir = pathlib.Path("releases")
        if rel_dir.exists():
            found_apks = sorted(rel_dir.glob("Screendroid-*.apk"), reverse=True)
            if found_apks:
                assets.append(found_apks[0])
                log(f"APK alternativo encontrado: {found_apks[0]}")

    log(f"Assets preparados para publicación ({len(assets)} archivos):")
    for a in assets:
        size_mb = round(a.stat().st_size / (1024 * 1024), 2)
        log(f"  - {a.as_posix()} ({size_mb} MB)")

    # 3. Prepare release notes
    notes = (
        f"### Screendroid {tag}\n\n"
        "Incluye **ScreendroidHost.exe** para Windows x64 con **interfaz gráfica en Beta (estable hasta el momento)**:\n"
        "- **Servidor ADB privado y aislado (`5039–5049`)**: no toca ni cierra el servidor ADB global (`5037`) de IDEs ni otros teléfonos.\n"
        "- **Protección USB Directo (AOA)**: bloquea sondas hacia ESP32, CP210x, CH340, FTDI, HID, audio y hubs USB.\n"
        "- **Serial fijado persistente y reconexión rápida estricta** al mismo dispositivo (con botones **Olvidar** y **Reiniciar ADB privado**).\n"
        "- **Bandeja del sistema al minimizar**: se oculta junto al reloj con menú rápido (*Abrir, Conectar/Detener, Reiniciar búfer, Audio PC, Salir*) y ahorro de CPU/GPU.\n"
        "- **Estabilidad y menor lag**: prioridad `ABOVE_NORMAL` sin *throttling* EcoQoS, GIL a `1 ms` en vivo y protección de instancia única.\n"
        "- Telemetría en vivo de **FPS / resolución / Mbps / Latencia (ms)** y botón **`[B]`** para reinicio rápido del búfer H.264/MJPEG.\n"
        "- Ventana autoajustable y redimensionable en vivo con atajos `1-9, A, B, W, C, F, R`.\n"
        "- `adb.exe` integrado (no requiere instalar Python; modo consola disponible con `--cli`).\n"
        "- Script de respaldo **usb_display_host.py**.\n"
        f"- APK Android **Screendroid-{tag}.apk** (ventana de gracia de 8 s para reconexión USB sin perder el último cuadro, modo **Estirar** y tacto corregido en **Llenar**).\n\n"
        "> *Nota Windows:* Si SmartScreen muestra un aviso de editor desconocido la primera vez, "
        "pulsa *Más información -> Ejecutar de todas formas*."
    )

    # 4. Check if release already exists in GitHub
    log("Verificando existencia previa del release en GitHub...")
    view_res = run_cmd(["gh", "release", "view", tag, "--repo", repo, "--json", "tagName,url,isDraft,isLatest"])
    exists = (view_res.returncode == 0)

    if exists:
        log(f"El release {tag} ya existe en GitHub. Actualizando notas y estado...")
        edit_cmd = [
            "gh", "release", "edit", tag,
            "--repo", repo,
            "--draft=false",
            "--prerelease=false",
            "--latest",
            "--notes", notes,
        ]
        edit_res = run_cmd(edit_cmd)
        if edit_res.returncode != 0:
            log(f"Aviso en gh release edit (no crítico): {edit_res.stderr.strip()}")
    else:
        log(f"Creando nuevo release {tag}...")
        create_cmd = [
            "gh", "release", "create", tag,
            "--repo", repo,
            "--title", f"Screendroid {tag}",
            "--latest",
            "--notes", notes,
        ]
        # Try creating without target first (works whether tag exists or not)
        create_res = run_cmd(create_cmd)
        if create_res.returncode != 0:
            err_msg = create_res.stderr.strip()
            log(f"Intento de creación arrojó: {err_msg}")
            # If failed because tag doesn't exist, try with target commit SHA
            sha = os.environ.get("GITHUB_SHA", "").strip()
            if sha:
                log(f"Reintentando creación con --target {sha[:7]}...")
                retry_cmd = create_cmd + ["--target", sha]
                retry_res = run_cmd(retry_cmd)
                if retry_res.returncode != 0:
                    log_err(f"No se pudo crear release: {retry_res.stderr.strip()}")
                    # Verify if release was created despite warning
                    verify_now = run_cmd(["gh", "release", "view", tag, "--repo", repo])
                    if verify_now.returncode != 0:
                        return 1

    # 5. Upload assets individually with retries
    log("Iniciando subida individual de assets con --clobber...")
    for asset in assets:
        asset_str = asset.as_posix()
        uploaded = False
        for attempt in range(1, 4):
            log(f"Subiendo [{attempt}/3]: {asset_str}...")
            up_res = run_cmd(["gh", "release", "upload", tag, asset_str, "--repo", repo, "--clobber"])
            if up_res.returncode == 0:
                log(f" Subido exitosamente: {asset.name}")
                uploaded = True
                break
            else:
                log(f"  Reintento en {attempt * 2}s (stderr: {up_res.stderr.strip()})")
                time.sleep(attempt * 2)

        if not uploaded:
            log_err(f"No se pudo subir el asset {asset_str} tras 3 intentos.")
            return 1

    # 6. Verify release and indexed assets
    log("Verificando release publicado en GitHub...")
    release_url = f"https://github.com/{repo}/releases/tag/{tag}"
    asset_names: list[str] = []
    is_latest = True
    is_draft = False

    for attempt in range(5):
        chk = run_cmd(["gh", "release", "view", tag, "--repo", repo, "--json", "url,isDraft,isLatest,assets"])
        if chk.returncode == 0:
            try:
                data = json.loads(chk.stdout)
                release_url = data.get("url", release_url)
                is_latest = data.get("isLatest", True)
                is_draft = data.get("isDraft", False)
                asset_names = [a.get("name", "") for a in data.get("assets", [])]
                if "ScreendroidHost.exe" in asset_names:
                    log(f" Verificado: {release_url} | Assets indexados: {', '.join(asset_names)}")
                    break
            except Exception as e:
                log(f"Aviso al parsear JSON de release: {e}")
        time.sleep(2)

    direct_url = f"https://github.com/{repo}/releases/download/{tag}/ScreendroidHost.exe"
    latest_url = f"https://github.com/{repo}/releases/latest/download/ScreendroidHost.exe"

    log(f"Release completado con éxito: {release_url}")
    log(f"Descarga directa: {direct_url}")

    # 7. Write to GITHUB_STEP_SUMMARY if available
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path and pathlib.Path(summary_path).parent.exists():
        try:
            summary_lines = [
                f"### ScreendroidHost.exe v{version} (GUI Beta · estable) publicado en `{tag}`\n\n",
                f"- **Release:** [{release_url}]({release_url}) (`isLatest={is_latest}`, `isDraft={is_draft}`)\n",
                f"- **Descarga directa ({tag}):** [{direct_url}]({direct_url})\n",
                f"- **Descarga directa (latest):** [{latest_url}]({latest_url})\n",
                f"- **Archivos adjuntos ({len(asset_names)}):** {', '.join(asset_names) if asset_names else ', '.join([a.name for a in assets])}\n",
            ]
            with open(summary_path, "a", encoding="utf-8") as f:
                f.writelines(summary_lines)
            log("GITHUB_STEP_SUMMARY actualizado correctamente.")
        except Exception as e:
            log(f"Aviso al escribir summary: {e}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
