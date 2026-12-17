"""Configuración de red para entornos con proxy/mirror interno (sólo stdlib).

Variables de entorno reconocidas (las minúsculas tienen prioridad, como en curl/wget):
  HTTP_PROXY / http_proxy      proxy para http://
  HTTPS_PROXY / https_proxy    proxy para https:// (si NO existe, se usa el de HTTP: caso típico de
                               proxy corporativo único; desactivable con OMOP_HTTPS_VIA_HTTP_PROXY=0)
  NO_PROXY / no_proxy          lista separada por comas: dominio, .sufijo, *, IP, CIDR (10.0.0.0/8), host:puerto
  OMOP_MIRRORS                 reescrituras de URL a un mirror interno, en orden de preferencia:
                               "https://raw.githubusercontent.com/=https://nexus.hosp.local/repository/gh-raw/;..."
  OMOP_MIRROR_ONLY=1           no intentar el origen público tras los mirrors
  OMOP_CA_BUNDLE | SSL_CERT_FILE | REQUESTS_CA_BUNDLE | CURL_CA_BUNDLE
                               CA corporativa (proxies con inspección TLS)

El loopback (127.0.0.0/8, ::1, localhost) NUNCA pasa por proxy.
"""
import ipaddress
import os
import re
import ssl
import urllib.parse
import urllib.request

_LOOPBACK = {"localhost", "localhost.localdomain", "ip6-localhost"}


def _env(*names, env=None):
    env = os.environ if env is None else env
    for n in names:
        v = env.get(n)
        if v is not None and v.strip() != "":
            return v.strip()
    return None


def mask(url):
    """Oculta credenciales user:pass@ para poder registrar/mostrar la URL."""
    return re.sub(r"(://)[^/@]+@", r"\1***@", url) if url else url


class NetConfig:
    def __init__(self, env=None):
        e = os.environ if env is None else env
        self.http_proxy = _env("http_proxy", "HTTP_PROXY", env=e)
        self.https_proxy = _env("https_proxy", "HTTPS_PROXY", env=e)
        self.https_from_http = False
        if not self.https_proxy and self.http_proxy and _env("OMOP_HTTPS_VIA_HTTP_PROXY", env=e) != "0":
            self.https_proxy, self.https_from_http = self.http_proxy, True
        raw = _env("no_proxy", "NO_PROXY", env=e) or ""
        self.no_proxy = [x.strip().lower() for x in raw.split(",") if x.strip()]
        self.mirrors = []
        for pair in re.split(r"[;\n]", _env("OMOP_MIRRORS", env=e) or ""):
            if "=" in pair:
                src, dst = pair.split("=", 1)
                if src.strip() and dst.strip():
                    self.mirrors.append((src.strip(), dst.strip()))
        self.mirror_only = _env("OMOP_MIRROR_ONLY", env=e) == "1"
        self.ca_bundle = _env("OMOP_CA_BUNDLE", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", env=e)

    # --- decisión de proxy ---------------------------------------------------
    @staticmethod
    def is_loopback(host):
        if not host:
            return False
        h = host.strip("[]").lower()
        if h in _LOOPBACK:
            return True
        try:
            return ipaddress.ip_address(h.split("%")[0]).is_loopback
        except ValueError:
            return False

    def bypass(self, host, port=None):
        """True si `host` NO debe pasar por el proxy."""
        if self.is_loopback(host):
            return True
        h = (host or "").strip("[]").lower()
        try:
            ip = ipaddress.ip_address(h)
        except ValueError:
            ip = None
        for entry in self.no_proxy:
            if entry == "*":
                return True
            e_host, e_port = entry, None
            m = re.fullmatch(r"(.+):(\d+)", entry)
            if m and not entry.count(":") > 1:          # host:puerto (no IPv6 sin corchetes)
                e_host, e_port = m.group(1), int(m.group(2))
            if e_port is not None and port is not None and e_port != port:
                continue
            e_host = e_host.strip("[]")
            if ip is not None:
                try:
                    if ip in ipaddress.ip_network(e_host, strict=False):
                        return True
                except ValueError:
                    pass
                continue
            e_host = e_host.lstrip("*")
            if e_host.startswith("."):
                if h.endswith(e_host) or h == e_host[1:]:
                    return True
            elif h == e_host or h.endswith("." + e_host):
                return True
        return False

    def proxy_for(self, url):
        u = urllib.parse.urlsplit(url)
        if self.bypass(u.hostname, u.port):
            return None
        return self.https_proxy if u.scheme == "https" else self.http_proxy if u.scheme == "http" else None

    # --- clientes ------------------------------------------------------------
    def ssl_context(self):
        ctx = ssl.create_default_context()
        if self.ca_bundle and os.path.exists(self.ca_bundle):
            ctx.load_verify_locations(cafile=self.ca_bundle)
        return ctx

    def opener(self, url, use_proxy=True):
        """Opener urllib para `url` con el proxy que le corresponda (o ninguno)."""
        p = self.proxy_for(url) if use_proxy else None
        scheme = urllib.parse.urlsplit(url).scheme
        handlers = [urllib.request.ProxyHandler({scheme: p} if p else {}),
                    urllib.request.HTTPSHandler(context=self.ssl_context())]
        return urllib.request.build_opener(*handlers)

    def candidates(self, url):
        """URLs a intentar en orden: mirrors que reescriben `url`, y luego el origen."""
        out = [dst + url[len(src):] for src, dst in self.mirrors if url.startswith(src)]
        if not self.mirror_only or not out:
            out.append(url)
        seen, res = set(), []
        for c in out:
            if c not in seen:
                seen.add(c)
                res.append(c)
        return res

    def subprocess_env(self, base=None):
        """Entorno para git/pip/curl: ambas grafías y el proxy HTTPS derivado si sólo hay HTTP_PROXY
        (curl ignora HTTP_PROXY en mayúsculas y ninguno usa el proxy HTTP para https)."""
        env = dict(os.environ if base is None else base)
        for name, val in (("http_proxy", self.http_proxy), ("https_proxy", self.https_proxy),
                          ("no_proxy", ",".join(self.no_proxy) if self.no_proxy else None)):
            if val:
                env[name] = env[name.upper()] = val
        if self.ca_bundle:
            for k in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "PIP_CERT", "GIT_SSL_CAINFO"):
                env.setdefault(k, self.ca_bundle)
        return env

    def describe(self):
        return {"http_proxy": mask(self.http_proxy), "https_proxy": mask(self.https_proxy),
                "https_proxy_derived_from_http": self.https_from_http, "no_proxy": self.no_proxy,
                "mirrors": [(s, mask(d)) for s, d in self.mirrors], "mirror_only": self.mirror_only,
                "ca_bundle": self.ca_bundle}
