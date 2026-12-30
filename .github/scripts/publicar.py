"""Compara www/ con el servidor y, si MODO=publicar, sube lo que ha cambiado.

Nunca borra nada en el servidor. El repositorio es público y sus registros
también, así que de los archivos que solo están en el servidor se muestra
cuántos hay, pero no sus nombres.
"""

import base64
import os
import posixpath
import stat
import subprocess
import sys
from pathlib import Path

import paramiko

LOCAL = Path("www")
CLAVE = Path(".github/clave_servidor")


def salir(mensaje):
    print(f"::error::{mensaje}")
    sys.exit(1)


class MostrarClave(paramiko.MissingHostKeyPolicy):
    """Solo para simular: acepta el servidor y muestra su clave para fijarla."""

    def missing_host_key(self, client, hostname, key):
        print(f"Clave del servidor: {key.get_name()} {key.get_base64()}")


def leer_remoto(sftp, ruta):
    try:
        with sftp.open(ruta, "rb") as f:
            f.prefetch()
            return f.read()
    except FileNotFoundError:
        return None


def listar_remoto(sftp, carpeta, prefijo=""):
    for entrada in sftp.listdir_attr(carpeta):
        relativa = prefijo + entrada.filename
        if stat.S_ISDIR(entrada.st_mode):
            yield from listar_remoto(
                sftp, posixpath.join(carpeta, entrada.filename), relativa + "/"
            )
        else:
            yield relativa


def crear_carpetas(sftp, carpeta):
    try:
        sftp.stat(carpeta)
    except FileNotFoundError:
        crear_carpetas(sftp, posixpath.dirname(carpeta))
        sftp.mkdir(carpeta)


def main():
    modo = os.environ["MODO"]
    if modo not in ("simular", "publicar"):
        salir(f"MODO no válido: {modo}")
    faltan = [
        n for n in ("SFTP_SERVIDOR", "SFTP_USUARIO", "SFTP_PASSWORD")
        if not os.environ.get(n)
    ]
    if faltan:
        salir("Faltan secretos en el repositorio: " + ", ".join(faltan))
    remota = os.environ["CARPETA_REMOTA"]

    salida = subprocess.check_output(["git", "ls-files", "-z", str(LOCAL)], text=True)
    # Las páginas van al final, para que sus imágenes y estilos ya estén subidos.
    archivos = sorted(
        (str(Path(p).relative_to(LOCAL)) for p in salida.split("\0") if p),
        key=lambda p: (p.endswith(".html"), p),
    )
    if not archivos:
        salir("No hay archivos en www/")

    cliente = paramiko.SSHClient()
    servidor = os.environ["SFTP_SERVIDOR"].strip()
    if CLAVE.exists():
        tipo, clave = CLAVE.read_text().split()
        cliente.get_host_keys().add(
            servidor, tipo, paramiko.Ed25519Key(data=base64.b64decode(clave))
        )
        cliente.set_missing_host_key_policy(paramiko.RejectPolicy())
    elif modo == "simular":
        cliente.set_missing_host_key_policy(MostrarClave())
    else:
        salir(f"Para publicar hace falta la clave del servidor en {CLAVE}")

    try:
        cliente.connect(
            servidor,
            username=os.environ["SFTP_USUARIO"].strip(),
            password=os.environ["SFTP_PASSWORD"],
            timeout=30,
            allow_agent=False,
            look_for_keys=False,
        )
    except paramiko.AuthenticationException:
        salir("El servidor rechaza el usuario o la contraseña, o SFTP no está activado")
    except (OSError, paramiko.SSHException) as e:
        salir(f"No se pudo conectar por SFTP: {e}")

    with cliente, cliente.open_sftp() as sftp:
        try:
            en_servidor = set(listar_remoto(sftp, remota))
        except FileNotFoundError:
            salir(f"No existe la carpeta «{remota}» en el servidor")

        cambios = []
        for archivo in archivos:
            destino = posixpath.join(remota, archivo)
            contenido = (LOCAL / archivo).read_bytes()
            anterior = leer_remoto(sftp, destino)
            if anterior == contenido:
                continue
            cambios.append(archivo)
            print(("NUEVO    " if anterior is None else "CAMBIA   ") + archivo, flush=True)
            if modo == "publicar":
                crear_carpetas(sftp, posixpath.dirname(destino))
                sftp.put(str(LOCAL / archivo), destino)

    verbo = "Subidos" if modo == "publicar" else "Simulación, no se ha subido nada. Se subirían"
    print(f"::notice::{verbo} {len(cambios)} de {len(archivos)} archivos. "
          f"Solo en el servidor (no se tocan): {len(en_servidor - set(archivos))}.")


if __name__ == "__main__":
    main()
