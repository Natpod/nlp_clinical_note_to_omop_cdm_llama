"""Guarda air-gap: bloquea en el propio proceso cualquier conexión no-loopback.

Defensa en profundidad: el aislamiento real lo da la red (sin ruta / --network none);
esto garantiza además que ningún módulo intente salir (telemetría, descargas de modelos...).
"""
import ipaddress
import socket


class OfflineViolation(PermissionError):   # OSError: los clientes cierran el socket y lo tratan como fallo de red
    pass


_LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost"}


def _is_local(host) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode()
    host = str(host)
    if host in _LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def enforce_offline():
    if getattr(socket, "_omop_offline", False):
        return
    orig_connect, orig_gai = socket.socket.connect, socket.getaddrinfo

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _is_local(address[0]):
            raise OfflineViolation(f"Conexión saliente bloqueada (air-gap): {address[0]}")
        return orig_connect(self, address)

    def getaddrinfo(host, *a, **k):
        if not _is_local(host):
            raise OfflineViolation(f"Resolución DNS bloqueada (air-gap): {host}")
        return orig_gai(host, *a, **k)

    socket.socket.connect = connect
    socket.getaddrinfo = getaddrinfo
    socket._omop_offline = True
